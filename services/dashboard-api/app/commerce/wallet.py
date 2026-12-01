"""Demo wallets. Each buyer token opens a wallet seeded with the store's demo
balance; checkouts paid with the 'wallet' token debit it and refunds credit it.
This stands in for a card processor at the demo and never touches real money."""

from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from .. import db
from .common import Model, buyer, rate_limit, wire

router = APIRouter(tags=["development-commerce"], dependencies=[Depends(rate_limit)])


class TopUp(Model):
    amount_minor: int = Field(ge=100, le=100000, strict=True)


async def open_wallet(conn, owner):
    """The wallet row for this buyer, locked; opened with the demo balance on first use."""
    row = await conn.fetchrow("SELECT * FROM buyer_wallets WHERE owner_hash=$1 FOR UPDATE", owner)
    if row:
        return row
    opening = await conn.fetchval("SELECT demo_wallet_minor FROM store_settings WHERE id")
    row = await conn.fetchrow(
        "INSERT INTO buyer_wallets(owner_hash,balance_minor) VALUES($1,$2) RETURNING *",
        owner,
        opening,
    )
    await entry(conn, owner, "opening", opening, None, "Demo wallet opened")
    return row


async def entry(conn, owner, kind, amount, order_id, memo):
    await conn.execute(
        "INSERT INTO wallet_entries(entry_id,owner_hash,kind,amount_minor,order_id,memo) VALUES($1,$2,$3,$4,$5,$6)",
        uuid4(),
        owner,
        kind,
        amount,
        order_id,
        memo,
    )


async def charge(conn, owner, amount, order_id: UUID, memo):
    row = await open_wallet(conn, owner)
    if row["balance_minor"] < amount:
        short = amount - row["balance_minor"]
        raise HTTPException(
            402,
            f"Insufficient wallet balance: ${row['balance_minor'] / 100:.2f} available, "
            f"${amount / 100:.2f} required, short by ${short / 100:.2f}. No money was charged.",
        )
    await conn.execute(
        "UPDATE buyer_wallets SET balance_minor=balance_minor-$2, updated_at=now() WHERE owner_hash=$1",
        owner,
        amount,
    )
    await entry(conn, owner, "charge", -amount, order_id, memo)
    return row["balance_minor"] - amount


async def credit(conn, owner, kind, amount, order_id, memo):
    await open_wallet(conn, owner)
    await conn.execute(
        "UPDATE buyer_wallets SET balance_minor=balance_minor+$2, updated_at=now() WHERE owner_hash=$1",
        owner,
        amount,
    )
    await entry(conn, owner, kind, amount, order_id, memo)


async def statement(conn, owner):
    row = await open_wallet(conn, owner)
    entries = await conn.fetch(
        "SELECT kind,amount_minor,order_id,memo,created_at FROM wallet_entries WHERE owner_hash=$1 ORDER BY created_at DESC LIMIT 20",
        owner,
    )
    return wire(
        {
            "balance_minor": row["balance_minor"],
            "currency": "USD",
            "opened_at": row["opened_at"],
            "demo": True,
            "entries": [dict(e) for e in entries],
        }
    )


@router.get("/api/storefront/wallet")
async def get_wallet(request: Request):
    owner = buyer(request)
    async with db.pool().acquire() as conn, conn.transaction():
        return await statement(conn, owner)


@router.post("/api/storefront/wallet/topup")
async def top_up(body: TopUp, request: Request):
    """Add demo funds, so a booth visitor can recover from a declined checkout."""
    owner = buyer(request)
    async with db.pool().acquire() as conn, conn.transaction():
        await credit(conn, owner, "topup", body.amount_minor, None, "Demo top-up")
        return await statement(conn, owner)
