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
- **Commerce → Decisions inbox**: around 20 price suggestions (only prices
  that would actually change; a proposal to hold the current price is filed
  without a decision), 3 or 4 reorder suggestions (sourdough, eggs, salmon).
  Each card is one line: product, current → proposed, the factor that moved it,
  Approve / Reject / Override; **Details** opens the full factor ladder and the
  agent's rationale. **Approve all prices** takes every card through the gate.
- **Shelf labels**: exactly the displays that exist, SHLF-0142 (milk) and
  SHLF-0121 (eggs) on the ESP32 board, offline until the board reports. Every
  other product reads "No label". Nothing is emulated unless `EMULATE_LABELS`
  is set in `.env` (`*` on a laptop without hardware).
- **Header**: the `$` counter shows 24-hour sales; the bell's number is
  everything waiting on the owner (price suggestions, reorders, bulk offers,
  orders to ship, shelf trouble) and moves as visitors shop.
- **Commerce → Market research**: MegaMart and QuickShop quotes sit around our
  prices, some below, some above, never identical.
- Grafana at <http://localhost:3000> (admin / admin) shows the ShelfIQ
  platform dashboard.

To let visitors' laptops reach the store, put this laptop's Wi-Fi address in
`.env` as `LAN_HOST=192.168.x.y` and start with `python tools/dev.py up --lan`
(add `--observe` if you want Grafana too). Visitors then use
`SHELFIQ_STORE_URL=http://192.168.x.y:8000` and `COMPETITORS_URL=http://192.168.x.y:8100`.
In this mode the console follows the browser's address: open it on
<http://localhost:5173> at the booth or on `http://192.168.x.y:5173` from any
device on the Wi-Fi; both keep the sign-in session.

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
   Approve the sourdough reorder; it becomes a purchase order. Decided
   suggestions move to the activity log and the inbox empties as you work; it
   refills only when someone runs the review (or the nightly schedule), never on
   its own. `LIVE_PROPOSALS=1` in `.env` restores a suggestion on every simulator
   tick for anyone who wants the old continuous behaviour.
3. **A visitor's own agent shops.** Anyone with Grok, ChatGPT, Claude or
   Perplexity adds the store's connector (no login, no key) and talks to it:

   ```
   https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/mcp
   ```

   "Compare organic whole milk across the three stores, then buy 40 cartons and
   offer $2.99 each." The bid lands in Commerce → Decisions with the bell; answer
   it on the big screen and watch the agent complete the order. Agents that only
   browse (Meta AI, Gemini) read `/catalog` and the competitors' `/catalog` pages.
   Details, menus and wording: [CONNECT_YOUR_AGENT.md](CONNECT_YOUR_AGENT.md).

   Without a visitor's agent, `python tools/mcp_shopper.py <address>/mcp` is a
   Claude agent that knows nothing but the connector, and `agents/shopper` is the
   original shopper over plain HTTP (`python tools/dev.py shopper` on the booth
   laptop; on a visitor's laptop set `SHELFIQ_STORE_URL` and `COMPETITORS_URL`
   and run `python -m agents.shopper`). A visitor may ask for "20 gallons of
   milk": the agent converts units, so expect 76 one-litre cartons.

   Ask: *compare the earbuds with other stores* → it lists ShelfIQ, MegaMart and
   QuickShop side by side. *Buy ten Oxford shirts, get me a bulk price* → the
   offer lands in the owner's inbox (bell + toast on the booth screen); counter
   it from the console; the agent reports the counter and accepts when the
   visitor says yes. *Pay from my wallet* → the order appears, the `$` counter
   pulses. *Why is the TV priced like that?* → the agent reads the store's own
   explanation. Ask for a 55-inch TV ×2 to see the wallet decline ($500 limit).
4. **Ship, cancel, refund.** Commerce → Orders. Each line shows ordered,
   shipped, delivered, canceled, returned and what is left to ship. There is no
   separate refund button: *Cancel and refund* takes back units that have not
   shipped, *Return and refund* takes back units that have; both credit the
   buyer's demo wallet in the same transaction, and the shopper sees the balance
   come back. The form only offers quantities the line can still take.
5. **What it was worth.** Commerce → Impact: margin gained from approved
   increases, procurement protected by approved reorders, value passed to
   customers through markdowns and deals, net to the store, with the basis of
   every figure stated.
6. **The shelf follows.** Each approved price is written to price history and a
   durable outbox in the same transaction (the outbox drains every quarter
   second) and published retained on `retail/price/{sku}`. The LCD redraws
   within a second and confirms what it drew on `retail/shelf/{label}`; the
   label turns **online** with "last seen" a moment ago, and the Products page
   shows the same state. Measured on the hotspot: approval to the LCD's own
   confirmation in 0.3 to 0.4 s. Every product starts at "always ask", so no
   price reaches a shelf without a person approving it. If the broker is down the price waits in the outbox;
   if the board is off, the retained price is waiting when it reconnects. The
   board also heartbeats every minute, so an unplugged LCD reads offline
   within three minutes.
7. **It holds up under load.** Platform card → *Run load test*: 300 storefront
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
every product's price and stock from `infra/demo/baseline.json`, pairs the
labels listed there (and removes placeholder labels no device ever claimed;
adopted e-ink tags stay), republishes the prices so labels agree, and the
nightly run refills the inbox. Simulator history, users and locations stay. Each shopper session gets a fresh
buyer token and a fresh $500 wallet, so visitors never see each other's carts.

## 4. If something is off

| Symptom | Do |
|---|---|
| Console blank after an edit | The dev server polls the bind mount once a second; wait, or `docker restart rp-web`. |
| Visitor's device says the site is unreachable | In this order: `python tools/dev.py ps` shows every container Up (Docker Desktop stops them all when it quits or the laptop reboots; run `up --lan` again); both devices are on the same Wi-Fi or hotspot; `LAN_HOST` in `.env` equals this laptop's current address (`ipconfig`, it changes per network); `up --lan` printed "Windows is listening on 0.0.0.0:8000". Test from the phone's browser first: `http://<LAN_HOST>:8000/health`. |
| Shopper says it cannot reach the store | Check `SHELFIQ_STORE_URL` and `COMPETITORS_URL`, and that the laptop started with `--lan`. Firewalls on Windows prompt once for Docker; allow it. |
| Shopper reports a 429 | The storefront allows 180 requests a minute per address. Wait a minute. |
| Record event says the quantity exceeds what is left | Read the line's shipped/canceled columns: cancel covers unshipped units, return covers shipped ones. The form caps the number for you. |
| Product pictures missing | `python tools/product_art.py` regenerates `infra/demo/images`; the reset re-links them. A real photo named `SKU-001.jpg` in that folder wins over the tile. |
| No reorder suggestions after a run | Open purchase orders exclude a product. Reset the demo. |
| Nightly run fails at forecast_sync or pricing | The workers take a minute after start to publish. Run again. |
| Grafana shows no data | `--observe` was not passed, or Prometheus is still starting; check <http://localhost:9090/targets>. |
| Approve answers "Already superseded" | The agent proposed a different price for that product a moment ago; the card refreshes with the new one. Approve that. Identical re-proposals no longer replace the card. |
| Fewer price cards than products | Intended: a proposal that keeps the current price is a hold and never becomes a card. Status filter **Held** lists them. |
| A suggestion disappeared while it was open | Suggestions never lapse. A card leaves the queue only by a decision or because the agent proposed a different price for that product; the queue shows the new one. |
| A price took 10 s or more to reach the LCD | The board is on firmware older than `esp32-lcd/2.0` with Wi-Fi power saving on, or the phone hotspot switched itself off (disable its idle time-out). Copy `main.py` to the board again. |
| The LCD label shows offline although the board is on | The board must reach this laptop's broker: start with `up --lan`, put this laptop's address in `config.py` as `MQTT_BROKER` (no login on the laptop broker), 2.4 GHz Wi-Fi, same network as the laptop. The serial console prints `MQTT connected`. Offline clears at the next heartbeat (within a minute). |
| A product shows "No label" | Correct unless a real display is paired with it. Pair one on the Labels page; emulated labels only with `EMULATE_LABELS` in `.env`. |

## 5. What is simulated

Payments (demo wallet), the supplier and its lead time, the competitors'
prices (cost plus a per-store, per-category markup and an 8% daily swing, never
equal to ours), store observations (the simulator's demand per category with
the retail calendar), the forecast's dead-stock risk, and the product pictures
(generated SVG tiles under `infra/demo/images`). The explanation, the ledger,
the outbox, the cache, the worker pool and the metrics are the real code paths.
