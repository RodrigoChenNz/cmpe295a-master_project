#!/usr/bin/env bash
# The hosted demo on one Azure VM, from the Azure CLI on your laptop.
#
#   tools/cloud/azure.sh create     # resource group + Ubuntu VM + DNS name, ports 22/80/443/1883
#   tools/cloud/azure.sh deploy     # install Docker, ship this checkout, write .env once, build, start, reset + nightly run
#   tools/cloud/azure.sh reset [--run]   # hosted store back to its baseline (then one nightly run), from the laptop
#   tools/cloud/azure.sh status     # power state, address, container list
#   tools/cloud/azure.sh logs [svc] # follow compose logs on the VM
#   tools/cloud/azure.sh traffic [n] # who requested what: the last n (2000) lines of the Caddy access log, summarised
#   tools/cloud/azure.sh ssh        # a shell on the VM
#   tools/cloud/azure.sh stop       # deallocate: no compute charge while idle (data kept)
#   tools/cloud/azure.sh start      # power back on (the DNS name stays; the stack restarts itself)
#   tools/cloud/azure.sh destroy    # delete everything in the resource group
#
# Needs: az (signed in, subscription selected), ssh, git. Settings via env or defaults below.
# The admin password and the other secrets are generated on the VM into ~/shelfiq/.env and
# never leave it; `ssh` in and read that file when you need them.
set -euo pipefail

RG="${SHELFIQ_RG:-shelfiq-demo}"
VM="${SHELFIQ_VM:-shelfiq-vm}"
LOCATION="${SHELFIQ_LOCATION:-northcentralus}"
SIZE="${SHELFIQ_SIZE:-Standard_B2as_v2}"          # 2 vCPU, 8 GB; available to Azure for Students here
DNS_LABEL="${SHELFIQ_DNS_LABEL:-shelfiq-sjsu}"    # -> ${DNS_LABEL}.${LOCATION}.cloudapp.azure.com
ADMIN="${SHELFIQ_ADMIN:-shelfiq}"
KEY="${SHELFIQ_SSH_KEY:-$HOME/.ssh/shelfiq_azure}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
COMPOSE_FILES="-f infra/compose/docker-compose.yml -f infra/compose/docker-compose.software.yml -f infra/compose/docker-compose.observability.yml -f infra/compose/docker-compose.cloud.yml"

if ! command -v az >/dev/null 2>&1 && [ -x "/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin/az" ]; then
  export PATH="$PATH:/c/Program Files/Microsoft SDKs/Azure/CLI2/wbin"
fi

fqdn() { az vm show -d -g "$RG" -n "$VM" --query fqdns -o tsv; }
ip()   { az vm show -d -g "$RG" -n "$VM" --query publicIps -o tsv; }
remote() { ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$ADMIN@$(fqdn)" "$@"; }

create() {
  [ -f "$KEY" ] || ssh-keygen -t ed25519 -N "" -f "$KEY" -C "shelfiq-azure" -q
  az group create -n "$RG" -l "$LOCATION" -o none
  az vm create -g "$RG" -n "$VM" -l "$LOCATION" --image Ubuntu2404 --size "$SIZE" \
    --admin-username "$ADMIN" --ssh-key-values "$KEY.pub" --public-ip-sku Standard \
    --public-ip-address-dns-name "$DNS_LABEL" --os-disk-size-gb 32 --storage-sku StandardSSD_LRS \
    --nsg-rule SSH -o none
  az vm open-port -g "$RG" -n "$VM" --port 80,443,1883 --priority 1010 -o none   # 1883: shelf labels (MQTT)
  echo "VM ready: https://$(fqdn)  ($(ip))"
}

deploy() {
  local host; host="$(fqdn)"
  echo "== installing Docker on $host (idempotent)"
  remote 'bash -s' <<'REMOTE'
set -e
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io docker-compose-v2 python3-httpx python3-dotenv >/dev/null
  sudo usermod -aG docker "$USER"
fi
mkdir -p ~/shelfiq
REMOTE
  echo "== shipping this checkout (committed files only)"
  # Compressed, and retried: a home connection drops a long ssh pipe now and then,
  # and a half-shipped tree must never be what gets built.
  for attempt in 1 2 3; do
    if (cd "$ROOT" && git archive --format=tar.gz HEAD) | remote 'rm -rf ~/shelfiq/app && mkdir -p ~/shelfiq/app && tar -xz -C ~/shelfiq/app && ln -sfn ~/shelfiq/.env ~/shelfiq/app/.env'; then
      break
    fi
    [ "$attempt" = 3 ] && { echo "shipping failed three times; check the connection and run deploy again" >&2; exit 1; }
    echo "   connection dropped while shipping; retrying ($attempt/3)"; sleep 5
  done
  echo "== writing ~/shelfiq/.env once, with generated secrets (later deploys only add missing keys)"
  remote "SITE_HOST='$host' python3 - <<'PY'
import os, pathlib, secrets
env = pathlib.Path.home() / 'shelfiq' / '.env'
example = (pathlib.Path.home() / 'shelfiq' / 'app' / '.env.example').read_text()
values = {
    'SITE_HOST': os.environ['SITE_HOST'],
    'VITE_API_URL': 'http://127.0.0.1:8000',
    'SESSION_COOKIE_SECURE': 'true',
    'DEMO_MODE': 'true',
    'SHELFIQ_BOOTSTRAP_PASSWORD': secrets.token_urlsafe(12),
    'COMMERCE_AGENT_KEY': secrets.token_urlsafe(24),
    'COMMERCE_WEBHOOK_KEY': secrets.token_urlsafe(24),
    'GRAFANA_PASSWORD': secrets.token_urlsafe(12),
    'MQTT_SHELF_PASSWORD': secrets.token_urlsafe(16),   # shelf labels' broker login (read-only)
}
if env.exists():
    have = {line.split('=', 1)[0] for line in env.read_text().splitlines() if '=' in line}
    missing = {k: v for k, v in values.items() if k not in have}
    if missing:
        with env.open('a') as f:
            f.write(''.join(f'{k}={v}\n' for k, v in missing.items()))
        print('.env exists; added', ', '.join(missing))
    else:
        print('.env exists, keeping it')
    raise SystemExit
lines = []
for line in example.splitlines():
    key = line.split('=', 1)[0]
    if key in values:
        lines.append(f'{key}={values.pop(key)}')
    else:
        lines.append(line)
lines += [f'{k}={v}' for k, v in values.items()]
env.write_text('\n'.join(lines) + '\n')
os.chmod(env, 0o600)
print('wrote .env (admin password and keys generated; read them with: tools/cloud/azure.sh ssh, then cat ~/shelfiq/.env)')
PY"
  echo "== building and starting the stack on the VM (first time: several minutes)"
  remote "cd ~/shelfiq/app && sudo docker compose --env-file .env $COMPOSE_FILES up -d --build --remove-orphans 2>&1 | tail -5"
  # The broker copies its ACL and password file at container start, and Compose
  # does not restart a container whose bind-mounted files merely changed, so a
  # changed ACL only takes effect when the broker is recreated. Clients reconnect
  # by themselves; prices queued meanwhile wait in the outbox.
  echo "== recreating the broker so a changed ACL or login takes effect"
  remote "cd ~/shelfiq/app && sudo docker compose --env-file .env $COMPOSE_FILES up -d --force-recreate --no-deps mosquitto 2>&1 | tail -1"
  echo "== waiting for the API"
  remote 'for i in $(seq 1 60); do curl -sf http://127.0.0.1:8000/health >/dev/null && break; sleep 5; done; curl -sf http://127.0.0.1:8000/health | head -c 120; echo'
  echo "== baseline reset + nightly run (over HTTPS: the session cookie is Secure-only)"
  remote "cd ~/shelfiq/app && sleep 20 && python3 tools/demo_reset.py --api https://$host --run 2>&1 | tail -4"
  echo
  echo "Store:   https://$host            (console sign-in: admin@admin.com, password in ~/shelfiq/.env on the VM)"
  echo "Buyers:  SHELFIQ_STORE_URL=https://$host  COMPETITORS_URL=https://$host/competitors"
  echo "Labels:  MQTT_BROKER=$host  MQTT_PORT=1883  MQTT_USER=shelf  MQTT_PASSWORD=<MQTT_SHELF_PASSWORD in ~/shelfiq/.env>"
  echo "Agents:  https://$host/mcp (connector)  https://$host/catalog (pages)"
  echo "Grafana: https://$host/grafana  (admin, GRAFANA_PASSWORD in ~/shelfiq/.env); traffic: tools/cloud/azure.sh traffic"
}

status() {
  az vm show -d -g "$RG" -n "$VM" --query "{power:powerState, fqdn:fqdns, ip:publicIps, size:hardwareProfile.vmSize}" -o table
  remote 'sudo docker ps --format "table {{.Names}}\t{{.Status}}"' 2>/dev/null || true
}

case "${1:-}" in
  create)  create ;;
  deploy)  deploy ;;
  status)  status ;;
  logs)    remote "cd ~/shelfiq/app && sudo docker compose --env-file .env $COMPOSE_FILES logs -f --tail=100 ${2:-}" ;;
  reset)   remote "cd ~/shelfiq/app && python3 tools/demo_reset.py --api https://$(fqdn) ${2:-}" ;;
  traffic) remote "sudo docker exec rp-edge tail -n ${2:-2000} /data/access.log 2>/dev/null | python3 ~/shelfiq/app/tools/cloud/traffic_summary.py" ;;
  ssh)     shift; remote "$@" ;;   # no arguments: a shell on the VM; with: run that command there
  stop)    az vm deallocate -g "$RG" -n "$VM" -o none && echo "deallocated: no compute charges until start" ;;
  start)   az vm start -g "$RG" -n "$VM" -o none && echo "running: https://$(fqdn)" ;;
  destroy) az group delete -n "$RG" --yes --no-wait && echo "deleting resource group $RG" ;;
  *) sed -n '2,17p' "$0"; exit 1 ;;
esac
