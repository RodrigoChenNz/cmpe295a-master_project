# --env-file is explicit because compose otherwise looks for .env beside the
# compose file (infra/compose/.env), not at the repo root where .env.example tells you
# to put it. Without this the API comes up with no bootstrap password and
# nobody can sign in — a confusing failure for a five-character fix.
#
# `make up` runs the real system on an empty database: no sample rows, nothing
# emulated. `make demo` (or `make up DEMO=1`) layers on docker-compose.demo.yml:
# the sample catalogue, in its own database volume, plus the fake publisher
# standing in for Layers 1-4.
BASE := docker compose --env-file .env -f infra/compose/docker-compose.yml
DEMO_FILE := -f infra/compose/docker-compose.demo.yml
ifeq ($(DEMO),1)
COMPOSE := $(BASE) $(DEMO_FILE)
else
COMPOSE := $(BASE)
endif
# Targets that stop or inspect the stack see both, so they work whichever mode
# it was started in.
COMPOSE_ALL := $(BASE) $(DEMO_FILE)

.DEFAULT_GOAL := help
.PHONY: help up demo fresh fresh-demo down restart logs ps nuke psql tap smoke fake validate seed env lora reset-labels demo-reset software-lan software-observe shopper shopper-docker

help: ## Show this help
	@grep -hE '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

env: ## Create .env from .env.example if it does not exist yet
	@test -f .env || { cp .env.example .env; echo "created .env from .env.example"; }

up: env ## Start the real stack on an empty database (DEMO=1 sample data, LORA=1 e-ink bridge)
	@# --remove-orphans stops the fake publisher when switching back from demo.
	$(COMPOSE) up -d --build --remove-orphans
	@$(COMPOSE) ps
	@# LORA=1 passes through demo, fresh and fresh-demo too, since they all end here.
	@# The stack stays up in the background; Ctrl-C stops only the bridge.
ifeq ($(LORA),1)
	@echo "Stack is up. Starting the LoRa bridge (Ctrl-C stops the bridge only; 'make down' stops the stack)."
	@$(MAKE) --no-print-directory lora
endif

demo: ## Start the stack with sample data and the fake publisher (Layers 1-4)
	@$(MAKE) --no-print-directory up DEMO=1

# Compose prefixes volume names with the project name (`name:` in the compose file).
PG_VOLUME := retail-pricing_postgres-data
PG_DEMO_VOLUME := retail-pricing_postgres-demo-data
ifeq ($(DEMO),1)
FRESH_VOLUME := $(PG_DEMO_VOLUME)
else
FRESH_VOLUME := $(PG_VOLUME)
endif

fresh: ## Wipe the real database and start again from first-run setup (DEMO=1: the demo one)
	@# Everything you add persists across down/up/restart; this is the only
	@# target besides nuke that deletes it. Only the one database volume goes —
	@# the other mode's database and the broker's data are left alone.
	$(COMPOSE_ALL) down --remove-orphans
	docker volume rm -f $(FRESH_VOLUME)
	@$(MAKE) --no-print-directory up DEMO=$(DEMO)

fresh-demo: ## Wipe the demo database and start the demo again from the seed
	@$(MAKE) --no-print-directory fresh DEMO=1

seed: ## Regenerate infra/postgres/03-seed.sql from the design's sample catalogue
	python3 tools/gen_seed.py
	@echo "run 'make nuke demo' to apply it — the seed only runs on an empty volume"

down: ## Stop the stack, keep data (it persists until `make fresh`)
	$(COMPOSE_ALL) down --remove-orphans

restart: down up ## Stop then start

logs: ## Follow logs from every container
	$(COMPOSE_ALL) logs -f

ps: ## Show container status
	$(COMPOSE_ALL) ps

nuke: ## Stop and DELETE all volumes (wipes both the real and demo databases)
	$(COMPOSE_ALL) down -v --remove-orphans

psql: ## Open a psql shell on the dev database
	$(COMPOSE_ALL) exec postgres psql -U retail -d retail_pricing

tap: ## Print every message on the retail/ topic tree
	$(COMPOSE_ALL) exec mosquitto mosquitto_sub -h localhost -t 'retail/#' -v

fake: ## Follow the fake publisher's output (it runs by itself under `make demo`)
	$(COMPOSE_ALL) logs -f fake-publisher

# On the host, not in compose: Docker Desktop on macOS cannot pass a USB serial
# device into a container. See edge/lora-gateway/README.md.
lora: ## Link the LoRa gateway (USB) to the broker, for the e-ink labels
	uv run --with aiomqtt --with pyserial tools/lora_bridge.py

# Unlinks every tag in the database and deletes every retained assignment on the
# broker. Labels, products and prices stay. With `make lora` running, each tag
# shows "Not set up" within seconds; otherwise at its next check-in after the
# bridge starts. Then set them up again with Shelf labels > Add labels.
reset-labels: ## Send every e-ink tag back to "Not set up" (labels and prices stay)
	@$(COMPOSE_ALL) exec -T postgres psql -U retail -d retail_pricing -qc \
		"UPDATE shelf_labels SET device_id = NULL WHERE device_id IS NOT NULL"
	@for t in $$($(COMPOSE_ALL) exec -T mosquitto mosquitto_sub -t 'retail/label/+/config' -W 1 -F '%t' 2>/dev/null); do \
		$(COMPOSE_ALL) exec -T mosquitto mosquitto_pub -r -n -t "$$t" && echo "cleared $$t"; \
	done
	@echo "Every tag goes back to \"Not set up\" at its next check-in while make lora runs."

validate: ## Validate schemas and example payloads
	$(PYTHON) tools/validate_contracts.py

smoke: ## End-to-end check: publish a price, assert it lands downstream
	$(PYTHON) tools/smoke.py

PYTHON ?= .venv/bin/python
SOFTWARE := $(BASE) -f infra/compose/docker-compose.software.yml

software: env ## Start simulator, forecasting, pricing, console and device emulator (LORA=1 e-ink bridge)
	@# Stop the demo stack first: its fake publisher must not run beside the software workers.
	@$(COMPOSE_ALL) down --remove-orphans
	$(SOFTWARE) up -d --build --remove-orphans
	@$(SOFTWARE) ps
ifeq ($(LORA),1)
	@echo "Stack is up. Starting the LoRa bridge (Ctrl-C stops the bridge only; 'make software-down' stops the stack)."
	@$(MAKE) --no-print-directory lora
endif

software-down: env ## Stop the complete software stack and preserve its data
	$(SOFTWARE) down

software-logs: env ## Follow complete software stack logs
	$(SOFTWARE) logs -f

test: ## Run unit tests (database tests run when TEST_DATABASE_URL is set)
	$(PYTHON) -m pytest -q

integration: ## Start isolated test infrastructure and run real database and MQTT tests
	docker compose -f infra/compose/docker-compose.verify.yml up -d --wait
	TEST_DATABASE_URL=postgresql://retail:retail_test_only@localhost:15432/retail_pricing_test $(PYTHON) -m pytest -q

forecast: ## Compare mean, seasonal and (if installed) Prophet/LSTM forecasts on a holdout
	$(PYTHON) -m retail forecast --methods mean,seasonal,prophet,lstm

secure-identities: ## Create a private local CA and role-specific MQTT certificates
	$(PYTHON) tools/setup_tls.py

software-secure: env ## Start complete software with MQTT mTLS and role ACLs
	$(SOFTWARE) -f infra/compose/docker-compose.secure.yml up -d --build --remove-orphans

smoke-secure: ## Verify authenticated approval and render over mutual TLS
	MQTT_PORT=8883 MQTT_TLS=true MQTT_CA_FILE=secrets/certs/ca.pem MQTT_CERT_FILE=secrets/certs/pricing.pem MQTT_KEY_FILE=secrets/certs/pricing.key $(PYTHON) tools/smoke.py

ready: ## Verify fresh pipeline activity and a complete approved render round trip
	$(PYTHON) tools/ready.py

commerce-ready: ## Run test checkout, negotiation, fulfillment, supplier receipts and nightly review
	$(PYTHON) tools/commerce_ready.py

# Booth and platform targets. `python tools/dev.py` offers the same commands on a
# machine without make.
demo-reset: ## Put the demo store back to its baseline (RUN=1 also runs the nightly agent)
	$(PYTHON) tools/demo_reset.py $(if $(RUN),--run,)

software-lan: env ## The software stack reachable from other laptops (set LAN_HOST in .env; LORA=1 e-ink bridge)
	$(SOFTWARE) -f infra/compose/docker-compose.lan.yml up -d --build --remove-orphans
ifeq ($(LORA),1)
	@echo "Stack is up. Starting the LoRa bridge (Ctrl-C stops the bridge only; 'make software-down' stops the stack)."
	@$(MAKE) --no-print-directory lora
endif

software-observe: env ## The software stack plus Prometheus and Grafana (http://localhost:3000)
	$(SOFTWARE) -f infra/compose/docker-compose.observability.yml up -d --build --remove-orphans

shopper: ## Talk to the store through the Claude shopper agent (needs ANTHROPIC_API_KEY in .env)
	$(PYTHON) -m agents.shopper

shopper-docker: ## The same shopper in its own container on the stack's network
	$(PYTHON) tools/dev.py shopper

commerce-keys: ## Configure a private signing key for the local order notification receiver
	$(PYTHON) tools/setup_commerce.py

.PHONY: commerce-keys commerce-ready ready

HTTPS_TEST := docker compose --env-file .env.deploy.local -f infra/compose/docker-compose.deploy.yml -f infra/compose/docker-compose.https-test.yml

https-keys: ## Generate private signing keys and isolated local HTTPS configuration
	$(PYTHON) tools/setup_ucp.py

https-test: ## Build the isolated HTTPS storefront and signed public API
	$(HTTPS_TEST) up -d --build --wait

ucp-ready: ## Verify signed UCP commerce through certificate-validated TLS 1.3
	$(PYTHON) tools/ucp_ready.py

https-down: ## Stop only the isolated HTTPS stack and preserve its data
	$(HTTPS_TEST) down

.PHONY: https-keys https-test ucp-ready https-down

public-demo: ## Publish the isolated synthetic demo through free temporary tunnels
	$(PYTHON) tools/public_demo.py start

public-demo-status: ## Print current public demo URLs and running state
	$(PYTHON) tools/public_demo.py status

public-demo-ready: ## Verify public buyer flows; staff credentials remain on localhost
	$(PYTHON) tools/public_demo_ready.py

public-demo-stop: ## Close both public tunnels and preserve local demo data
	$(PYTHON) tools/public_demo.py stop

.PHONY: public-demo public-demo-status public-demo-ready public-demo-stop
