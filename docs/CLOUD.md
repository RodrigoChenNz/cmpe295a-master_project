# Hosted demo on Azure

One Ubuntu VM runs the whole Compose stack (PostgreSQL, Mosquitto, Redis, the
API, the four workers, the mock competitors) behind Caddy, which terminates TLS
and serves the built console. Buyers' agents anywhere on the internet talk to
the store over HTTPS. The VM is in the Azure for Students subscription; it costs
about $0.08 an hour while running and nothing while deallocated.

Current instance: <https://shelfiq-sjsu.northcentralus.cloudapp.azure.com>.

## From a laptop

Needs the Azure CLI signed in (`az login`, subscription "Azure for Students"),
`ssh` and `git`. Everything is `tools/cloud/azure.sh`:

```bash
tools/cloud/azure.sh create     # once: resource group, VM, DNS name, ports 22/80/443/1883
tools/cloud/azure.sh deploy     # ship the committed checkout, build, start, reset + nightly run
tools/cloud/azure.sh status     # power state, address, containers
tools/cloud/azure.sh logs api   # follow a service's logs
tools/cloud/azure.sh reset --run   # store back to its baseline + one nightly run (no sign-in needed)
tools/cloud/azure.sh stop       # between demos: deallocate, keep data, stop paying
tools/cloud/azure.sh start      # power on again; the stack restarts by itself
tools/cloud/azure.sh destroy    # delete the resource group
```

`deploy` ships **committed** files only (`git archive HEAD`), so commit first.
Secrets (admin password, agent and webhook keys, Grafana password) are
generated on the VM into `~/shelfiq/.env` on the first deploy and never leave
it: `tools/cloud/azure.sh ssh`, then `cat ~/shelfiq/.env`.

## What is public

- `https://<host>/` the console (sign in with the admin account).
- `https://<host>/shop` the storefront for a human buyer.
- `https://<host>/api/storefront/...`, `/api/public/...`, `/static/products/...`,
  `/ucp/...`, `/.well-known/...`, `/health` for buyers' agents.
- `https://<host>/competitors/...` the mock competitor stores.
- `mqtt://<host>:1883` for shelf labels, with a login (`shelf`, password
  `MQTT_SHELF_PASSWORD` in `~/shelfiq/.env`) that can read `retail/price/+` and
  the display map and write only its own `retail/shelf/{label}` reports. The services use a separate anonymous listener that stays
  inside the Docker network.
- Not routed, so not public: `/metrics`, `/docs`, PostgreSQL, Redis and Prometheus
  (reach them over `ssh -L` if needed). Grafana is routed at `/grafana` behind its
  own login; see "Watching it run" below.

## A buyer's agent against the hosted store

```bash
set ANTHROPIC_API_KEY=...                                     # export on macOS/Linux
set SHELFIQ_STORE_URL=https://shelfiq-sjsu.northcentralus.cloudapp.azure.com
set COMPETITORS_URL=https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/competitors
python -m agents.shopper
```

## A shelf label against the hosted store

The ESP32 LCD label (`edge/esp32-lcd`) needs only internet access, from any
2.4 GHz Wi-Fi or a phone hotspot. In its `config.py`:

```python
WIFI_SSID = "..."; WIFI_PASSWORD = "..."
MQTT_BROKER = "shelfiq-sjsu.northcentralus.cloudapp.azure.com"
MQTT_PORT = 1883
MQTT_USER = "shelf"
MQTT_PASSWORD = "..."    # tools/cloud/azure.sh ssh 'grep MQTT_SHELF ~/shelfiq/.env'
```

A price approved in the hosted console, or **Resend current price** on a label,
reaches the LCD within a second. A VM created before 2026-12-03 needs the port
opened once: `az vm open-port -g shelfiq-demo -n shelfiq-vm --port 1883 --priority 1020`.

## Resetting the hosted store

Three ways, all the same `POST /api/demo/reset`: the **Reset demo** button on
the console's Commerce overview (signed in), `tools/cloud/azure.sh reset --run`
from the laptop (it runs the reset tool on the VM, so no password is needed
here), or `python tools/demo_reset.py --api https://<host> --run` with the VM's
admin password in the local `.env`. The reset restores the 26 products and
their baseline prices, clears orders, offers, decisions, runs and wallets, and
republishes every price to the labels, so a connected LCD shows the baseline
within a second. `--run` then starts one nightly review so the inbox holds
fresh proposals.

## Updating

Commit, then `tools/cloud/azure.sh deploy` again: it re-ships the code,
rebuilds only the images whose inputs changed, restarts the stack and runs the
baseline reset. Data volumes (database, broker, Caddy certificates) persist
across deploys and across stop/start.

## How it differs from the laptop stack

| | Laptop (`dev.py up`) | VM (`docker-compose.cloud.yml`) |
|---|---|---|
| Console | Vite dev server, hot reload | `vite build` served by Caddy |
| TLS | none | Caddy, automatic certificate for `SITE_HOST` |
| API address in the browser | `http://localhost:8000` or `auto` | `origin` (same host, Caddy routes `/api`) |
| Cookies | `SameSite=Lax`, not secure | `SameSite=Lax`, `Secure` |
| Competitors | `http://localhost:8100` | `https://<host>/competitors` |
| Public ports | 8000, 5173, 8100 on loopback or LAN | 80 and 443 only |

## Outside agents

The hosted store publishes an MCP connector at `/mcp` and no-login pages at
`/catalog`, `/catalog.json`, `/llms.txt` and the competitors' `/catalog`
pages next to the console's own storefront at `/shop`; Caddy routes them to
the API (`services/dashboard-web/Caddyfile`). See
[CONNECT_YOUR_AGENT.md](CONNECT_YOUR_AGENT.md).

## Watching it run

- **Grafana**: <https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/grafana>, user
  `admin`, password `GRAFANA_PASSWORD` in `~/shelfiq/.env` on the VM. The ShelfIQ board
  shows requests and p95 latency by route, status mix, the MQTT ingest queue, the
  outbox, cache hit rate, orders and owner decisions, database connections, and a
  row for visitors' agents (connector calls, pages, storefront API, errors).
  Prometheus scrapes the API every 5 seconds and keeps two days; it listens only on
  the VM's loopback (`ssh -L 9090:127.0.0.1:9090` to look at it).
- **Who requested what**: Caddy writes one JSON line per request to a rotated access
  log (20 MiB x 5 files, 30 days). `tools/cloud/azure.sh traffic [n]` summarises the
  last n lines: requests per area (connector, pages, storefront, console), error
  counts, average time, busiest paths, distinct visitor addresses.
- **Container logs**: `tools/cloud/azure.sh logs [service]` follows them. Docker keeps
  them as json-file logs capped at 20 MB x 5 per container, so the disk cannot fill.
- **Traffic limits**: TLS 1.3 and HSTS at Caddy, request bodies capped at 1 MB; the
  storefront, the public pages and every connector tool share a limit of 180 requests
  per minute per visitor address; the broker's public listener needs the shelf login.
