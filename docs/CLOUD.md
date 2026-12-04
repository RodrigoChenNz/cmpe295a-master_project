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
tools/cloud/azure.sh create     # once: resource group, VM, DNS name, ports 22/80/443
tools/cloud/azure.sh deploy     # ship the committed checkout, build, start, reset + nightly run
tools/cloud/azure.sh status     # power state, address, containers
tools/cloud/azure.sh logs api   # follow a service's logs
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
- Not routed, so not public: `/metrics`, `/docs`, PostgreSQL, Redis, MQTT,
  Grafana and Prometheus (reach them over `ssh -L` if needed).

## A buyer's agent against the hosted store

```bash
set ANTHROPIC_API_KEY=...                                     # export on macOS/Linux
set SHELFIQ_STORE_URL=https://shelfiq-sjsu.northcentralus.cloudapp.azure.com
set COMPETITORS_URL=https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/competitors
python -m agents.shopper
```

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
