# Multi-Agent System for Dynamic Retail Pricing with Edge-IoT Integration

SJSU CMPE 295A/295B master's project. Advisor: Prof. Vidyacharan Bhaskar.

**ShelfIQ** is a store platform run by an agent and governed by its owner. A rule-based
pricing agent **recommends** retail prices, each recommendation carrying an additive
explanation that is exact by construction (season, competitor prices, demand, stock,
owner limits, rounding). A store manager approves, overrides or rejects it — or delegates
the small ones to a standing policy. The approved price lands in three places: the
manager's console, the shelf label at the edge (16x2 LCD or e-ink), and the online store,
where outside shopping agents can search, haggle for bulk prices and check out.

**The agent never sets a price.** Nothing reaches a shelf that a human did not approve or
explicitly delegate, and every one of those decisions is logged with a name against it. That
is what makes the explanation load-bearing rather than decorative: the manager reads it
*before* deciding, not after the price has already moved.

**Team:** Het Bhalala · Rodrigo Chen · Parth Gala · Aruna Samhitha Mutyala

## What the demo shows

One command brings up the whole store on a laptop (`python tools/dev.py up`, or `make software`):

- **A storefront and a nightly store agent.** The agent researches the market (two mock
  competitor stores, MegaMart and QuickShop, price our catalogue every day), syncs forecasts,
  proposes prices with an explanation per factor, suggests reorders and listings, and closes
  the books. Everything lands in one decisions inbox for the owner to approve, amend or reject.
- **Outside agents can shop.** `agents/shopper` is a Claude agent that discovers the store,
  compares prices with the competitors, haggles for a bulk price, pays from a demo wallet and
  asks the store why a price is what it is. Any visitor can run it from a terminal.
- **Impact, live.** Margin gained, procurement protected and value passed to customers from
  the agent's approved decisions; a sales counter and inbox alerts in the header.
- **Production tenets on a laptop.** A durable outbox for prices, a shared read cache, a keyed
  worker pool for shelf messages, Prometheus metrics with a Grafana dashboard, and a load-test
  button. `POST /api/demo/reset` puts the store back to its baseline between visitors.

The booth runbook is [docs/DEMO.md](docs/DEMO.md), the hosted deployment is
[docs/CLOUD.md](docs/CLOUD.md). The software guide
([docs/SOFTWARE.md](docs/SOFTWARE.md)) covers the pipeline, TLS, recovery and limitations;
[docs/COMMERCE.md](docs/COMMERCE.md) covers the store, the agent and the UCP binding.

The pipeline lives in `retail/`: simulator → seasonal forecast → rule-based pricing with an
exact additive explanation → owner approval → durable MQTT delivery → confirmed display.
Forecast experiments compare mean, seasonal, Prophet and LSTM on chronological held-out data
(`make forecast`). Software tests use a separate PostgreSQL database and a real Mosquitto
broker. Physical firmware and real-store validation remain separate work.

## Architecture

```
L5  Manager Dashboard    React + FastAPI + Postgres        Rodrigo
L4  AI Backend           rule-based pricing agent · exact explanations · forecaster   Parth, Aruna
L3  Message Bus          Mosquitto (MQTT v5)               shared
L2  Edge Gateway         MSP432 LaunchPad · ESP32          Het
L1  Physical Display     16x2 LCD · Heltec E213 e-ink      Het
```

The layers never call each other's functions — they exchange JSON over MQTT. Those payload
shapes live in [`contracts/`](contracts/) and are the real interface between the four of us.
**Read that directory before writing any code.**

## Quick start

Host prerequisites: Docker Desktop and Python 3.11+ (for the helper scripts and the shopper
agent). `make` is optional: `python tools/dev.py` runs the same commands on Windows.

**The complete store on a teammate's laptop**, from a clean clone:

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements-api.txt -r agents/shopper/requirements.txt   # Windows
python3 -m venv .venv && .venv/bin/pip install -r requirements-api.txt -r agents/shopper/requirements.txt      # macOS / Linux
python tools/dev.py up              # creates .env from .env.example, builds and starts everything
python tools/dev.py reset --run     # baseline catalogue, then one nightly run so the inbox has suggestions
python tools/dev.py shopper         # the Claude shopper agent in its own container, once ANTHROPIC_API_KEY is in .env
```

Everything runs in Docker: PostgreSQL, Mosquitto, Redis, the API, the console, the four
pipeline workers, the mock competitors, the shopper, and (with `--observe`) Prometheus and
Grafana. The `tools/*.py` scripts are thin wrappers that call the API from the host.

Then open <http://localhost:5173> and sign in with the account in `.env` (default
`admin@admin.com` / `admin`). `python tools/dev.py up --observe` adds Grafana at
<http://localhost:3000>; `--lan` exposes the store on the booth Wi-Fi (set `LAN_HOST`).

**Hosted on Azure**, for buyers' agents anywhere: `tools/cloud/azure.sh create` then
`deploy` puts the same stack on one VM behind Caddy with HTTPS; see [docs/CLOUD.md](docs/CLOUD.md).

**The pricing pipeline alone**, with `make`:

```bash
make up          # the real system, on an empty database — nothing fake
make demo        # sample catalogue + fake publisher standing in for Layers 1-4
make fresh       # wipe the real database and start over from first-run setup
make help        # everything else
```

Then open <http://localhost:5173>.

**`make up` has no sample or emulated data.** On the very first run the
database is empty and the console asks you to **create the first account**.
That account is the **Super admin**: it can do everything a manager can, and it
is the only role that can grant or remove the manager role. Everyone else joins
through an invite link from the Users screen.

**Then set up the store, in this order:**
1. Name the layout's levels on Locations (Zone › Aisle › Bay by default, or add Floor on top).
2. Add locations.
3. Add products. This isn't possible until step 1 is done.
4. Link the products to locations.

The Dashboard keeps a checklist until every step is done. [COMMANDS.md](COMMANDS.md) has the details.

**What you add is kept.** `make down`, `make up` and `make restart` never touch
the database volume. Only `make fresh` (just the real database) and `make nuke`
(everything) delete data.

**`make demo`** (same as `make up DEMO=1`) loads the design prototype's sample
catalogue and runs `tools/fake_publisher.py` as a container. The publisher sends
proposals and explanations on the real contract topics and reports label
sightings, which keeps the console *live*. The demo database has its own volume,
so you can switch between the two modes without `make nuke`, and sample rows
never get into the real database. `make fake` follows the publisher's output.
Sign in to the demo with the account named in `.env` (`make up` creates `.env`
from `.env.example`). `make fresh-demo` resets the demo to its seed.

`make tap` watches the MQTT bus; `make psql` opens a shell on the database.

**One command, no manual setup step.** If bringing the system up ever needs a human to explain
something, fix the compose file rather than writing it down.

## Layout

```
contracts/     ★ MQTT payload schemas — changing these needs all four approvals
services/
  dashboard-api/ ✔ FastAPI · the decision gate · MQTT↔WS         Rodrigo
  dashboard-web/ ✔ React 19 · Vite · TypeScript · the console    Rodrigo
  competitors/     mock competitor stores (MegaMart, QuickShop) for the agent and the market step
retail/          the pipeline workers: simulator, seasonal forecaster, rule-based pricing, device emulator
agents/
  shopper/         Claude shopping agent that buys from the store over the public API (Dockerfile included)
infra/
  compose/         docker-compose.yml + software / lan / observability overlays
  demo/            baseline.json (the catalogue the reset restores) and images/ (a picture per SKU)
  postgres/        numbered migrations and the seed
  observability/   Prometheus scrape config and the Grafana dashboard
edge/
  msp432/          firmware · 16x2 LCD driver                    Het
  gateway/         MQTT ↔ serial link (design not settled)       Het
                   note: the e-ink label is a Heltec Vision Master
                   E213 on ESP32, a different part and toolchain
tools/           dev.py runner, demo reset, fake publisher, validators, smoke and readiness checks, bench
notebooks/       EDA, training runs, model comparison
docs/            DEMO.md runbook, software and commerce guides, design spec, meeting notes, evidence
design_handoff_shelfiq/  ★ the console's visual source of truth
```

The console includes review and explanation detail, catalogue, activity, labels and pairing, pricing rules, settings, users, locations, and software status. Approved prices and their durable delivery records commit together. A label becomes confirmed only after a matching render acknowledgement.

## How we work

Use `make integration` to exercise the full software path with isolated infrastructure, and `make smoke` against a running software stack. Keep contract changes under group review before merging.

**Branches and PRs:**
- Work branches are named `<type>/<initials>/<short-name>`, e.g. `feature/rc/layout-levels`.
  They are cut from `dev` and merged back into it through small PRs, reviewed by one teammate.
- Each week `dev` is promoted to `stage` for integration testing, and a verified `stage` is
  promoted to `main`, which is what we demo and submit.
- A PR touching `contracts/` needs all four of us.

The full workflow is in [CONTRIBUTING.md](CONTRIBUTING.md): naming, commits, reviews,
promotions and hotfixes.

**Weekly integration:** everyone merged, `make up`, `make smoke`. If it's red, that's the agenda.

**Meeting notes** go in [`docs/meetings/`](docs/meetings/) — they're workbook material, so don't
let them lapse.

## Open decisions

| Question | Owner | Why it blocks |
|---|---|---|
| **Sign off the approval gate** — the agent now proposes rather than prices | all four | Breaking change across `proposal`, `price` and `guardrail`. See [`contracts/README.md`](contracts/README.md#status). Firmware is unaffected. |
| **Does approval gating weaken the "agentic" claim in Ch.2?** | all four + advisor | It strengthens the XAI contribution and matches the cited 54%→89% acceptance figure, but it is Chapter 2 surgery. Raise it before building. |
| MSP432P401R or MSP430? "MSP32" is not a TI part number | Het | Determines the LCD node's toolchain |
| **Two label families now, not one** — 16x2 LCD and a Heltec Vision Master E213 (ESP32) e-ink | Het | Two toolchains and two Wi-Fi stories. The ESP32 has on-die Wi-Fi; neither MSP part does. The console already models both (`shelf_labels.kind`). |
| Review optional proposal fields | all four | Software branch adds schema support for confidence and rationale. |
| Review correlated shelf acknowledgement | all four + Het | Software branch implements and tests the contract with an explicit emulator; physical firmware must implement it. |
| How MQTT reaches the board — CC3120, ESP8266 modem, or Pi bridge | Het | Neither MSP part has on-die Wi-Fi; see [`edge/gateway/`](edge/gateway/) |
| Hardware order placed? | Het | Lead time; simulation only carries so far |

## Docs

- [Workbook (295A)](docs/workbook_assignment_1.md) — literature review, architecture, schedule
- [Meeting notes](docs/meetings/)
- [Agent prompts](docs/prompts/) — self-contained briefs for building each layer


## Local commerce demonstration

The feature branch includes a test storefront, unified approvals, nightly model jobs, orders and negotiation, simulated supplier procurement, inventory and accounting ledgers, and signed order notifications. See [the commerce runbook](docs/COMMERCE.md) for startup, acceptance commands and [HTTPS/UCP deployment setup](docs/DEPLOYMENT.md). Main and the shared report remain unchanged.

For a free temporary public storefront and a separate signed test-platform receiver, see [PUBLIC_DEMO.md](docs/PUBLIC_DEMO.md). Exact public-network and upstream SDK results, including limitations, are in [EXTERNAL_ACCEPTANCE.md](docs/EXTERNAL_ACCEPTANCE.md).

Visitors can point their own agent (Grok, ChatGPT, Claude) at the store: [CONNECT_YOUR_AGENT.md](docs/CONNECT_YOUR_AGENT.md) has the connector address, the public pages and what the owner sees.

For operating the store agent and the shopper agent on camera, start with the [one-page quick-start](docs/AI_AGENT_QUICKSTART.md), then the [full operator guide](docs/AI_AGENT_VIDEO_GUIDE.md) for setup, hardware and troubleshooting.
