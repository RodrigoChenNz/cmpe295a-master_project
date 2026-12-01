-- Demo wallets: every buyer token gets a seeded balance; checkouts paid with the
-- 'wallet' token debit it and refunds credit it. No real money is involved.
CREATE TABLE buyer_wallets (
  owner_hash TEXT PRIMARY KEY,
  balance_minor BIGINT NOT NULL CHECK (balance_minor >= 0),
  opened_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE wallet_entries (
  entry_id UUID PRIMARY KEY,
  owner_hash TEXT NOT NULL REFERENCES buyer_wallets(owner_hash) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('opening','topup','charge','refund')),
  amount_minor BIGINT NOT NULL,
  order_id UUID,
  memo TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX wallet_entries_owner ON wallet_entries(owner_hash, created_at DESC);
ALTER TABLE store_settings ADD COLUMN demo_wallet_minor INT NOT NULL DEFAULT 50000 CHECK (demo_wallet_minor >= 0);
