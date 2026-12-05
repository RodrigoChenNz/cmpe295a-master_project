# ShelfIQ AI agent: operator and video guide

For whoever records the final demonstration. First written by Samhitha against
`dev` revision `5bd1293` (December 3, 2026), then updated for the demo platform
branch: one-command runner, rule-based pricing, mock competitor stores, the
hosted stack on Azure, the Claude shopper agent and the LCD label on the
hosted broker. These are instructions checked against the code, not a claim
that the physical hardware has passed acceptance.

**For the one-page recording checklist, use [AI_AGENT_QUICKSTART.md](AI_AGENT_QUICKSTART.md).**

**Already running? Start at section 2.** The store agent is operated through
the console; there is no chat prompt or API key to enter. For the video, show:
**run review → inspect a proposal → approve it → watch the shelf label update**.

## 1. Choose the demonstration environment

| Recording | Environment | What it establishes |
| --- | --- | --- |
| Agent and approvals only | Laptop stack (`python tools/dev.py up`) with the emulator, or the hosted stack | Software integration; identify the receiver as an emulator. |
| Agent to the Wi-Fi LCD | Hosted stack; the ESP32 joins any Wi-Fi with internet | A physical result when the LCD is observed. |
| Agent to an e-ink label | Laptop stack, emulator stopped, USB LoRa bridge running | A physical result when the label is observed. |
| Buyers' agents | Hosted stack; the shopper runs on any laptop | Outside agents discover, compare, negotiate and buy. |

The laptop stack and the hosted stack run the same containers: PostgreSQL,
Mosquitto, Redis, the API, the simulator, forecaster, pricing worker, device
emulator, the mock competitor stores and the console. The hosted one sits
behind Caddy with TLS at <https://shelfiq-sjsu.northcentralus.cloudapp.azure.com>
(runbook: [CLOUD.md](CLOUD.md)). `make demo` is an older mode with a fake
publisher; it is not evidence that the workers produced a proposal.

### First-time setup only

Needs Git, Docker Desktop and Python 3.12. Windows works: every command below
runs through `python tools/dev.py`, and `make` is optional.

```sh
git clone --branch dev https://github.com/RodrigoChenNz/cmpe295a-master_project.git
cd cmpe295a-master_project
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # macOS/Linux: .venv/bin/python
python tools/dev.py up          # creates .env from .env.example on first use, builds, starts
python tools/dev.py reset --run # baseline data + one review
```

Edit the ignored `.env` privately: `SHELFIQ_BOOTSTRAP_EMAIL`,
`SHELFIQ_BOOTSTRAP_NAME` and a private `SHELFIQ_BOOTSTRAP_PASSWORD` for the demo
account. Never show the file on camera.

**Pricing policy.** This branch prices with `retail/pricing.py` (`rules-1.0`):
five named rules (seasonality, competitor price, demand, inventory, owner
limits) each add or subtract a capped dollar amount, and the contributions plus
the current price equal the proposal to the cent. The earlier DQN/DDPG training
path and `PRICING_POLICY` setting were removed with it, so there is no
checkpoint to load, and **Software status** reports `rules-1.0`. Say "rule-based
pricing with an exact explanation", not "trained DQN".

Open **http://localhost:5173** and sign in. The API uses port 8000; if that port
is taken, set `API_PORT` in `.env` before starting. The Docker build serves the
console; no separate `npm run dev` is needed. `python tools/dev.py down` stops
everything and keeps data; `fresh` starts over from the seed.

## 2. Prepare one product before recording

1. Open **Software status** (`/system`). The broker is connected, observations,
   forecasting and pricing are recent, and **Latest pricing policy** is `rules-1.0`.
2. Choose one product, for example `SKU-001` (milk, label `SHLF-0142`). Note its
   current price and the label that displays it.
3. In **Products → that product**, leave **Exclude from the agent entirely**
   unchecked and check it has a unit cost and sensible floor and ceiling.
4. To show human approval, clear **Auto-approve up to %** (the hint says
   **Empty means always ask**) and **Save changes**. Otherwise a small proposal
   may be approved before it can be shown.
5. In **Commerce → Commerce settings** (`/commerce/overview`), set **Price
   delivery** to **Immediately after approval** and **Save commerce settings**.
   Keep **Nightly review** off during the manual recording. **Daily shelf
   cutover** deliberately delays publication, so it is wrong for an immediate shot.
6. If the video includes the shop, enable **Open test store** and save.
   Purchases and payments are simulated (demo wallets).

A changed approval setting affects future proposals only; run a fresh review after it.

## 3. Run the agent and approve its proposal

1. Open **Commerce → Store agent** (`/commerce/agent`).
2. Click **Run store review now** once. It queues a persisted run; the button is
   disabled while a run is queued or running.
3. Wait until the run says **succeeded** and read its step results. Do not call
   a failed run a success.
4. Open **Decisions inbox** (`/commerce/decisions`), set **Kind = price** and
   **Status = pending**, and find the chosen product. The header bell counts
   pending proposals, decisions, offers and open orders, and the `$` ticker
   shows prices as they are approved.
5. Show **Current → Proposed**, the explanation and the factors. Read the values
   shown; the rules can propose holding the price.
6. Enter a **Feedback reason**, choose a **Feedback tag** (for example `agree`),
   then **Approve**. Alternatives: **Reject**, or enter **Override price ($)** and
   **Override**. An override is the manager's price, not the agent's.
7. Confirm the new status and open the label page. With immediate delivery the
   approval publishes the retained price to the broker, and every paired label
   receives it. Only the physical shot establishes that a display changed.

**Price Suggestions** (`/suggestions`) is another view of the same queue; do not
approve the same decision in both places. A suggestion never lapses: it leaves
the queue only when you decide on it, or when the agent proposes a different
price for that product (the card then refreshes with the new one).

### What the seven review steps mean

| Step | Simple explanation for the recording |
| --- | --- |
| Review outcomes | Looks at recorded results of earlier decisions and derives how much to damp the rules from the owner's past verdicts. |
| Market research | Imports the current prices of the two mock competitor stores (MegaMart, QuickShop, `services/competitors`) with their source recorded; if the stores cannot be reached it falls back to the simulator's observations. |
| Forecast sync | Checks that demand and inventory forecasts are available. |
| Pricing | Sends pricing jobs to the worker and waits up to 90 seconds for proposals and explanations. |
| Procurement | Proposes replenishment where a supplier and a stock quote are configured. |
| Listings | Proposes listing available products or delisting unavailable ones. |
| Accounting close | Checks stock movements and accounting consistency. |

A successful step can produce zero proposals. Simulator observations and
competitor prices are synthetic, not a live search or real sales.

### Feedback and scheduled operation

Approval and rejection feedback is stored with the decision; **Export feedback**
on the Store agent page downloads it. Recent feedback damps the next review's
price proposals. Nothing is retrained live.

For scheduled operation, enable **Nightly review**, choose **Nightly time** in
the store's timezone and save. Scheduling a review and scheduling a shelf-price
cutover are separate settings.

## 4. The buyer's side: the shopper agent

`agents/shopper` is a Claude agent that shops at the store the way an outside
agent would: discovers the catalogue, compares prices with the mock competitors,
makes a bulk offer when the quantity warrants it, pays from the visitor's demo
wallet and asks the store why a price is what it is. It has no privileged
access; everything goes through the public storefront API.

```sh
set ANTHROPIC_API_KEY=...                                                   # export on macOS/Linux
set SHELFIQ_STORE_URL=https://shelfiq-sjsu.northcentralus.cloudapp.azure.com # or http://localhost:8000
set COMPETITORS_URL=https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/competitors
python -m agents.shopper
```

Or in a container: `python tools/dev.py shopper`. Try "compare milk across
stores and buy two litres" and "why is the TV priced like that?". The order
then appears in **Commerce → Orders**, and the header counts it. Prices quoted
come from the tools, never from the model's memory.

## 5. Add the physical hardware shot

Do not present the emulator as physical hardware. Stop it while keeping the
workers (laptop stack):

```sh
docker compose --env-file .env -f infra/compose/docker-compose.yml -f infra/compose/docker-compose.software.yml stop device-emulator
```

`python tools/dev.py up` starts it again; stop it again before another physical test.

### ESP32 with LCDs (Wi-Fi, no bridge)

The firmware is `edge/esp32-lcd` (MicroPython, one or two 16x2 LCDs, the
two-LCD work from PR #8 is included on this branch). It subscribes to
`retail/price/+` and keeps the last price in flash, so the shelf is never blank.

- Hosted store: in the board's `config.py` set `MQTT_BROKER` to the hosted
  host, `MQTT_PORT = 1883`, `MQTT_USER = "shelf"` and `MQTT_PASSWORD` (the value
  of `MQTT_SHELF_PASSWORD` in `~/shelfiq/.env` on the VM). That login can only
  read prices. The Wi-Fi can be any 2.4 GHz network with internet, a phone
  hotspot included. See [the LCD README](../edge/esp32-lcd/README.md).
- Laptop stack: the broker is bound to loopback, also in booth (`--lan`) mode,
  so a Wi-Fi board cannot reach it. Use the hosted broker for the LCD shot.
- Flashing needs the Silicon Labs CP210x driver on Windows and a data USB cable;
  the board needs `main.py`, `lcd.py` and `config.py`. The serial console prints
  `MQTT connected, subscribed to retail/price/+`.
- The optional dynamic display map is off by default and the console does not
  publish it yet. The LCD sends no acknowledgement: film the LCD changing.

### E-ink label with a USB LoRa gateway (laptop stack)

1. Use the label and gateway firmware from this branch (`edge/eink-e213`,
   `edge/lora-gateway`); confirm the board and build with Het. Fit the LoRa
   antenna before powering a transmitting board.
2. Connect the gateway by USB to the computer running Docker and close any
   serial monitor on its port.
3. In a second terminal at the repo root: `make lora` (or
   `uv run --with aiomqtt --with pyserial tools/lora_bridge.py`). Add `--port`
   if the gateway is not found. The gateway shows **Bridge: connected**.
4. If the label is not yet assigned: **Shelf labels → Add labels → Start
   searching**, press button **21** (Vision Master E213) or **PRG** (Wireless
   Paper), pick the tag marked **In your hand** and assign it. Keep an existing
   correct assignment rather than re-pairing.
5. Approve a proposal (section 3) whose price differs from the current one and
   film the label. If needed, press the label's button to check in now.

The bridge speaks plain MQTT to the laptop's loopback broker on port 1883; it
does not work with the TLS-only `software-secure` overlay.

### Current hardware confirmation limitation

The LoRa link identifies a shown price by a hash of price and reason, not by
an ordered publication id, so a new decision with the same price and reason
cannot be told apart from an earlier display report. There is also an
unresolved race when two operators adopt the same empty label at once. Have
one operator pair labels, and track the fix separately.

## 6. Suggested three-to-five-minute recording

| Shot | Show | Suggested narration |
| --- | --- | --- |
| 1 | Software status and the chosen product | "Store observations feed forecasting and a rule-based pricing policy whose explanation adds up to the price. The inputs are synthetic." |
| 2 | Run store review now, then the completed steps | "The agent reviews the store, reads the competitors, and proposes prices, purchases and listings for the owner." |
| 3 | One price proposal and its explanation | "Current price, proposed price and the dollar contribution of each factor." |
| 4 | Feedback and Approve | "The owner keeps control: approve, reject or override. Verdicts damp the next review." |
| 5 | The physical label | "The approved price reached the shelf." Say it only after seeing it. |
| 6 | The shopper buying from a laptop | "An outside agent compares our price with competitors, negotiates and pays; the order lands in the console." |

Record product id, decision id, original and approved price so the screen
recording and the hardware shot can be matched. Do not claim measured profit,
real payments or completed hardware reliability testing.

## 7. Troubleshooting during rehearsal

| Symptom | Check or action |
| --- | --- |
| Cannot sign in | Bootstrap account from `.env`; API healthy (`/health`); browser and API on matching hosts (`VITE_API_URL=auto` in booth mode). |
| Run button missing or disabled | Sign in as manager or superadmin; a viewer cannot run or approve. Disabled means a run is queued or running: open it instead. |
| Forecast step fails | `python tools/dev.py logs simulator` and `logs forecaster`; wait for fresh observations. |
| Pricing step fails | `python tools/dev.py logs pricing-agent`; the run fails if no proposals arrive within 90 seconds. |
| Latest pricing policy says "Waiting for a pricing worker" | The pricing worker has not reported yet; start the stack fully and run a review. |
| Approve answers "Already superseded" | The agent proposed a different price for that product a moment ago; the card refreshes with the new proposal, so approve that one. A "No change" proposal (current equals proposed) is approvable but changes nothing on the shelf: pick a product whose proposal differs. |
| No pending price for the product | Check the Kind and Status filters, agent exclusion, auto-approval; run `python tools/dev.py reset --run` for a fresh baseline. |
| Approval does not change the shelf | Price delivery is Immediate; the right product is paired; for the LCD, `config.py` points at the hosted broker and the hotspot is on; for e-ink, the bridge is connected. |
| LCD shows "Waiting for price..." | Connected, but no retained price for its product yet: press **Resend current price** on the label page. |
| Gateway not found | Data cable, close the serial monitor, pass `--port`. |
| Label looks right but the status is confusing | Decide whether the receiver is the emulator, an LCD or an e-ink label and apply the limitation above; status alone is not physical evidence. |

Inspection: `python tools/dev.py ps`, `python tools/dev.py logs <service>`,
`python tools/dev.py check` (readiness: pipeline round trip and commerce flow;
it approves a test publication, so not during the physical recording).

## 8. Handoff checklist before recording

- [ ] The operator can sign in and find Store agent and Decisions inbox unaided.
- [ ] A new review succeeds and **Software status** reads `rules-1.0`.
- [ ] One product asks for approval and price delivery is immediate.
- [ ] Het or Parth confirm the board, firmware, product mapping and broker login.
- [ ] Emulator stopped for the physical shot; the real display seen updating.
- [ ] Remaining confirmation and reliability limits stated honestly.

Architecture and experiments: [SOFTWARE.md](SOFTWARE.md). Booth runbook:
[DEMO.md](DEMO.md). Commerce flows: [COMMERCE.md](COMMERCE.md). Hosting: [CLOUD.md](CLOUD.md).
