# Commands

Run every command from the repo root. The only thing you need installed is Docker Desktop. `make help` prints this list in short.

## Running the system

| Command | What it does |
|---|---|
| `make up` | Starts the real system: mosquitto, postgres, dashboard-api and dashboard-web. It uses the real database and has no sample or emulated data. |
| `make demo` | Starts the same system with sample data and the fake publisher standing in for Layers 1–4. It uses its own separate database. `make up DEMO=1` does the same thing. |
| `make demo LORA=1` | Starts the system and then the LoRa bridge for the e-ink labels, in one command. `LORA=1` works with `up`, `demo`, `fresh` and `fresh-demo`. The bridge runs in the foreground: Ctrl-C stops only the bridge, and `make down` stops the stack. Needs the gateway plugged in by USB and `uv` installed. |
| `make software LORA=1` | Stops the demo or real stack if it's running, starts the complete software stack (simulator, forecaster, pricing agent, device emulator), then starts the LoRa bridge in the foreground. Ctrl-C stops only the bridge; `make software-down` stops the stack. |
| `make software-lan LORA=1` | The same as `make software-lan` (the stack reachable from other laptops), then starts the LoRa bridge in the foreground. Ctrl-C stops only the bridge; `make software-down` stops the stack. |
| `make lora` | Starts only the LoRa bridge, for when the stack is already running. |
| `make down` | Stops everything and keeps your data. |
| `make restart` | Runs `down` then `up`. Use `make restart DEMO=1` for the demo. |

Then open **http://localhost:5173**.

- **Real system, first run:** the console asks you to create the first account. That account is the **Super admin**.
- **Demo:** sign in as **admin@admin.com** / **admin**. That account is the demo's Super admin. To change it, set `SHELFIQ_BOOTSTRAP_EMAIL` / `SHELFIQ_BOOTSTRAP_PASSWORD` in `.env`.

## Starting over

Your data persists across `down`, `up` and `restart`. Only these commands delete it:

| Command | Deletes | Then |
|---|---|---|
| `make fresh` | The real database only | Starts the system again, back at first-run setup |
| `make fresh-demo` | The demo database only | Starts the demo again with the original sample data |
| `make nuke` | Everything: both databases and the broker's data | Leaves the system stopped |

### If the setup or sign-in screen never loads

Run `make ps`. If `rp-api` shows **Restarting**, run `make logs`. A message saying the database predates the schema means the database volume was created by older code; the schema is only applied when a volume is first created. Run `make fresh` (or `make fresh-demo` if you were running the demo). This deletes that database.

## Looking inside

| Command | What it does |
|---|---|
| `make logs` | Follows the logs from every container |
| `make ps` | Shows container status |
| `make psql` | Opens a SQL shell on whichever database is running |
| `make tap` | Prints every MQTT message on the `retail/` topics |
| `make fake` | Follows the fake publisher's output (demo only) |

## Development

| Command | What it does |
|---|---|
| `make env` | Creates `.env` from `.env.example` if it doesn't exist. `make up` does this for you. |
| `make seed` | Regenerates `infra/postgres/03-seed.sql` from `tools/gen_seed.py`. Run `make fresh-demo` afterwards to apply it. |
| `make validate` | Checks that `contracts/*.schema.json` are well-formed JSON |
| `make smoke` | End-to-end check against the running software stack: publishes a recommendation, approves it and waits for a label to confirm it. It needs the `.venv` from [docs/RECREATE.md](docs/RECREATE.md) and a linked label (set `EMULATE_LABELS=*` in `.env` if you have no hardware). |

## Ports

| Port | Service |
|---|---|
| 5173 | The console (web) |
| 8000 | dashboard-api. API docs are at `/docs` and the health check is at `/health`. |
| 5432 | postgres |
| 1883 | mosquitto (MQTT). MQTT-over-WebSocket is on 9101. |

## Setting up a new store (in the console)

Do these in order. The Dashboard shows a **Getting started** checklist until every step is done.

1. **Create the Super admin.** This is the first screen on an empty database.
2. **Name the layout's levels** (Locations). The default is **Zone › Aisle › Bay**. Rename them, or add a level, e.g. **Floor** on top for a store with several floors (1–6 levels).
   - **Renaming:** allowed any time.
   - **Adding or removing a level:** only while there are no locations.
   - **Who:** a manager or Super admin.
3. **Add locations** (Locations). Build the tree from the top level down. Select a location to see what is inside it and the products in it.
4. **Add products** (Products). This isn't possible until step 2 is done. Adding one asks only for the product's own details.
5. **Put products in locations.** Locations → select a spot → **Add products here**. A product can be in several places; adding it to one doesn't take it out of another. **Remove** on a row takes it out of that place only. A product placed in an aisle (shown as "Here") gets a **Choose bay** menu: picking a bay moves it there in one step. **Products → Location → Not in a location** lists the products still waiting.
6. **Link shelf labels.** Open a product and click **Link a label**. A product can have several labels, e-ink or LCD. From that dialog you can:
   - pick a label that isn't linked yet, or move one from another product;
   - set up a new e-ink tag;
   - add a new LCD label (it shows the `LABEL_DISPLAYS` line for `.env`).

## Users and invites (in the console)

- The **first account** created on an empty database is the Super admin.
- **To add someone:** go to Users → Invite user and send them the link. They open `/join?token=…`, choose their own password, and are signed in. A link works once and expires after 7 days.
- **If a link is lost:** on that person's row, click **New invite link**. This cancels the old link.
- **Who can manage whom:**
  - A Super admin manages everyone.
  - A manager can invite and manage staff and read-only users only.
  - The last Super admin can't be demoted or deactivated.
