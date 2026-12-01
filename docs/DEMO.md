# Booth demo runbook

Everything below runs on one laptop with Docker Desktop. A second laptop on the
same Wi-Fi plays the visitor with the shopper agent. Nothing is real: payments
come from a demo wallet, the competitors sell nothing, the supplier is simulated.

## 1. Before the booth

```bash
python tools/dev.py up --observe        # or: make software-observe
python tools/dev.py reset --run         # baseline catalogue + one nightly run
```

Sign in at <http://localhost:5173> with the account in `.env` (default
`admin@admin.com` / `admin`). Check:

- **Commerce → Commerce settings → Platform**: read cache `redis`, ingest
  workers 8, outbox 0, broker connected.
- **Commerce → Decisions inbox**: 26 price proposals, 3 or 4 reorder
  suggestions (sourdough, eggs, salmon), each with an explanation.
- **Header**: the `$` counter shows 24-hour sales, the bell lists the inbox.
- Grafana at <http://localhost:3000> (admin / admin) shows the ShelfIQ
  platform dashboard.

To let visitors' laptops reach the store, put this laptop's Wi-Fi address in
`.env` as `LAN_HOST=192.168.x.y` and start with `python tools/dev.py up --lan`
(add `--observe` if you want Grafana too). Visitors then use
`SHELFIQ_STORE_URL=http://192.168.x.y:8000` and `COMPETITORS_URL=http://192.168.x.y:8100`.

The calendar follows today's date. To replay a season, set
`SHELFIQ_DEMO_DATE=2026-11-28` (Black Friday) in `.env` and restart; the
simulator, the competitors and the nightly agent all read it.

## 2. The story, in order

1. **The store runs itself overnight.** Commerce → Store agent → *Run now*.
   Watch the seven steps: market research imports MegaMart and QuickShop
   quotes, pricing proposes 26 prices, procurement flags the items about to run
   out. (A run takes about 20 seconds.)
2. **The owner stays in charge.** Decisions inbox. Open the TV: the explanation
   adds up exactly (season +$44.90, stock position −$35.92, demand +$19.79,
   competitors +$4.30, rounding). Approve it. Amend the milk to a round price.
   Reject something with a reason: the agent damps that product next time.
   Approve the sourdough reorder; it becomes a purchase order.
3. **An outside agent shops.** On the visitor's laptop:

   ```bash
   pip install -r agents/shopper/requirements.txt
   set ANTHROPIC_API_KEY=...       # export on macOS
   set SHELFIQ_STORE_URL=http://192.168.x.y:8000
   python -m agents.shopper
   ```

   Ask: *compare the earbuds with other stores* → it lists ShelfIQ, MegaMart and
   QuickShop side by side. *Buy ten Oxford shirts, get me a bulk price* → the
   offer lands in the owner's inbox (bell + toast on the booth screen); counter
   it from the console; the agent reports the counter and accepts when the
   visitor says yes. *Pay from my wallet* → the order appears, the `$` counter
   pulses. *Why is the TV priced like that?* → the agent reads the store's own
   explanation. Ask for a 55-inch TV ×2 to see the wallet decline ($500 limit).
4. **What it was worth.** Commerce → Impact: margin gained from approved
   increases, procurement protected by approved reorders, value passed to
   customers through markdowns and deals, net to the store, with the basis of
   every figure stated.
5. **The shelf follows.** Each approved price is written to price history and a
   durable outbox in the same transaction and published retained on
   `retail/price/{sku}`; a paired LCD or e-ink label redraws and confirms. The
   System page shows the broker and the display receiver.
6. **It holds up under load.** Platform card → *Run load test*: 300 storefront
   requests at 25 in flight plus 200 shelf messages through the keyed worker
   pool; p95 latency and messages per second are reported, and the Grafana
   panels move (requests/s, p95, ingest queue, cache hit rate). Pull the
   network cable from the broker (`docker stop rp-mosquitto`) and approve a
   price: it queues in the outbox and goes out when the broker is back.

## 3. Between visitors

```bash
python tools/dev.py reset --run        # or the Reset demo button on the Platform card
```

The reset clears orders, offers, decisions, runs, ledgers and wallets, restores
every product's price and stock from `infra/demo/baseline.json`, republishes the
prices so labels agree, and the nightly run refills the inbox. Simulator
history, users, labels and locations stay. Each shopper session gets a fresh
buyer token and a fresh $500 wallet, so visitors never see each other's carts.

## 4. If something is off

| Symptom | Do |
|---|---|
| Console blank after an edit | The dev server polls the bind mount once a second; wait, or `docker restart rp-web`. |
| Shopper says it cannot reach the store | Check `SHELFIQ_STORE_URL`, and that the laptop started with `--lan`. Firewalls on Windows prompt once for Docker; allow it. |
| Shopper reports a 429 | The storefront allows 180 requests a minute per address. Wait a minute. |
| No reorder suggestions after a run | Open purchase orders exclude a product. Reset the demo. |
| Nightly run fails at forecast_sync or pricing | The workers take a minute after start to publish. Run again. |
| Grafana shows no data | `--observe` was not passed, or Prometheus is still starting; check <http://localhost:9090/targets>. |

## 5. What is simulated

Payments (demo wallet), the supplier and its lead time, the competitors'
prices (cost plus a per-category markup and a daily jitter), store observations
(the simulator's demand per category with the retail calendar), and the
forecast's dead-stock risk. The explanation, the ledger, the outbox, the cache,
the worker pool and the metrics are the real code paths.
