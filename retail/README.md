# retail — the Layer 4 workers

One Python package, one container image (`services/Dockerfile.worker`), four roles:

| Role | Command | What it does |
|---|---|---|
| simulator | `python -m retail worker simulator` | Publishes seeded store observations (`retail/state/+`) for every product. |
| forecaster | `python -m retail worker forecaster` | Turns observations into demand and dead-stock risk (`retail/inventory/+`). |
| pricing | `python -m retail worker pricing` | Proposes prices with an exact additive explanation (`retail/proposal/+`, `retail/explain/+`) and runs the nightly price jobs. |
| device | `python -m retail worker device` | Display emulator that acknowledges rendered prices (`retail/shelf/+`). |

The workers never publish `retail/price/+`; only `dashboard-api` does, after approval.
Message shapes live in [`contracts/`](../contracts). Run everything with Docker Compose
(see the root README); run one worker locally with `MQTT_HOST=localhost DATABASE_URL=… python -m retail worker <role>`.
