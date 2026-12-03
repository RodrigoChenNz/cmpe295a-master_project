# ShelfIQ AI agent: operator and video guide

For Rodrigo and the CMPE 295 team. Prepared December 3, 2026 against `dev`
revision `5bd1293`. These are instructions checked against the code, not a claim
that the team's physical hardware has passed acceptance.

**For the one-page recording checklist, use [AI_AGENT_QUICKSTART.md](AI_AGENT_QUICKSTART.md).**

**Already have the project running? Start at section 2.** The agent is operated
through the dashboard; there is no chat prompt or external AI API key to enter.
For the video, show: **run review → inspect a recommendation → approve it →
watch the real shelf label update**.

## 1. Choose the demonstration environment

Use the **complete software stack**, which runs the observation simulator,
forecaster and pricing worker. `make demo` uses an older fake publisher and is
not evidence that the actual AI worker generated a recommendation. Do not run
that fake publisher alongside the software workers.

| Recording | Environment | What it establishes |
| --- | --- | --- |
| Agent and approvals only | `make software`, with emulator | Software integration; identify the receiver as an emulator. |
| Agent to e-ink label | Same stack, emulator stopped, USB LoRa bridge running | A physical result only when the actual label is observed. |
| Public storefront | Separate public-demo stack | Test shopping/UCP flows; it does not start the full forecasting/pricing pipeline. |

Use the local console for the AI/hardware recording. The old temporary public
URL may have expired and is not required for this demonstration.

### First-time setup only

Commands below use macOS/Linux shell syntax. Start Docker Desktop first.
Requirements are Git, Docker Compose, Make and Python 3.11 or 3.12. The LoRa
bridge also needs `uv`; the boards should already have the matching firmware.

For a new checkout:

```sh
git clone --branch dev https://github.com/RodrigoChenNz/cmpe295a-master_project.git
cd cmpe295a-master_project
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
make env
```

For an existing checkout, inspect `git status` first. Preserve any local changes
before switching branches; update `dev` with `git pull --ff-only origin dev` only
when that checkout is ready to update. Do not reset or overwrite a teammate's work.

Edit the ignored `.env` privately. Set `SHELFIQ_BOOTSTRAP_EMAIL`,
`SHELFIQ_BOOTSTRAP_NAME` and a private `SHELFIQ_BOOTSTRAP_PASSWORD` for the demo
account. Use these credentials to sign in; do not display the file in the video.

For a **trained DQN** demonstration, get the intended checkpoint from Parth and
place it at `artifacts/dqn.zip`, then set:

```dotenv
PRICING_POLICY=dqn
PRICING_MODEL=/srv/artifacts/dqn.zip
```

The `/srv/` path is inside the container; the host file is `artifacts/dqn.zip`.
Checkpoints are gitignored and are not included in a fresh clone. If the team
needs to produce a demo checkpoint, run this before recording:

```sh
.venv/bin/python -m retail train --algorithm dqn --steps 10000 --output artifacts/dqn.zip
```

A short training run verifies operation, not convergence or business benefit.
Leaving the default `PRICING_POLICY=rule` runs the deterministic rule policy;
do not describe that as trained DQN. A missing configured checkpoint stops the
pricing worker rather than falling back silently.

Start the complete stack:

```sh
make software
```

If another mode of this same local stack is already running, stop it first with
`make down`, then start `make software`. Data is preserved. Do not use `make fresh`,
`make fresh-demo`, `make nuke`, or `make reset-labels` just to prepare a recording.

Open **http://localhost:5173** and sign in with the local demo account. The API
normally uses port 8000. If that port is occupied, set `API_PORT=18000` and
`VITE_API_URL=http://localhost:18000` in `.env` before starting; update
`VITE_WS_URL=ws://localhost:18000/ws/stream` as well for host-side tools.

The Docker build starts the frontend; a separate `npm run dev` is unnecessary.
Wait for the first observations and forecasts before running the review.

## 2. Prepare one product before recording

1. Open **Software status** (`/system`). The broker should be connected and
   observations, forecasting and pricing should become recent. Check the latest
   pricing model: show DQN only when that is what the page actually reports.
   The receiver may be absent until the chosen emulator/device reports in.
2. Choose one demonstration product, such as `SKU-001`. Record its current price
   and the ID of the label that will display it.
3. In **Products → that product**, leave **Exclude from the agent entirely**
   unchecked. Ensure it has a unit cost and sensible minimum/maximum prices.
4. To show human approval, clear **Auto-approve up to %** so the field is empty
   (the hint says **Empty means always ask**). Click **Save changes**. Otherwise
   a small recommendation may be auto-approved before it can be shown on camera.
5. Open **Commerce → Commerce settings** (`/commerce/overview`). Set **Price
   delivery** to **Immediately after approval** and click **Save commerce settings**.
   Keep **Nightly review** off during the manual demonstration. Daily cutover
   deliberately delays publication, so it is unsuitable for an immediate update shot.
6. If the video includes the shop or other commerce actions, enable **Open test
   store** and save. Purchases and payments in this environment are simulated.

Changes to the product's approval setting affect future proposals; choose a fresh
recommendation after changing the setting.

## 3. Run the agent and approve its recommendation

1. Open **Commerce → Store agent** (`/commerce/agent`).
2. Click **Run store review now** once. It queues a persisted run; the button is
   disabled while a run is queued or running.
3. Wait until the new run says **succeeded**. If the list has not refreshed,
   reload this page. Expand/read its step results; do not call a failed run a success.
4. Open **Decisions inbox** (`/commerce/decisions`). Set **Kind = price** and
   **Status = pending**. Find the chosen product's fresh recommendation.
5. Show its **Current → Proposed** price, explanation and factors. Read the values
   actually shown; the model can recommend holding the current price.
6. Enter a **Feedback reason**, choose a **Feedback tag** (for example `agree`),
   then click **Approve**. For an alternative result, use **Reject**, or enter
   **Override price ($)** and click **Override**. An override is the manager's
   price, not a price chosen by the model.
7. Confirm the decision's new status and open the product/label page. With
   immediate delivery, approval queues a publication to the broker. The physical
   step below is needed to establish that the display actually changed.

**Price Suggestions** (`/suggestions`) is another view of the pricing queue;
it is not a second agent. Do not approve the same decision in both places.
A recommendation can expire or become stale after another price change. If it
is no longer actionable, refresh and choose a current one.

### What the seven review steps mean

| Step | Simple explanation for the recording |
| --- | --- |
| Review outcomes | Looks at recorded results of earlier decisions. |
| Market research | Imports available competitor observations with their source recorded. |
| Forecast sync | Checks that demand/inventory forecasts are available. |
| Pricing | Asks the configured pricing worker for prices and explanations. |
| Procurement | Proposes replenishment where a supplier and stock quote are configured. |
| Listings | Proposes listing available products or delisting unavailable ones. |
| Accounting close | Checks stock movements and accounting consistency. |

A successful step can legitimately produce zero recommendations. For example,
no purchase is proposed without the necessary supplier configuration.
Simulator observations are synthetic, not a live internet search or real sales.

### Feedback and scheduled operation

The approval/rejection feedback is stored with the decision. **Export feedback**
on the Store agent page downloads it. Recent feedback dampens future nightly
price recommendations; it does **not** retrain the checkpoint in real time.

For scheduled operation after the recording: enable **Nightly review**, choose
**Nightly time** in the displayed store timezone, and save commerce settings.
The API and workers must remain running. Scheduling a review and scheduling a
shelf-price cutover are separate settings.

## 4. Add the physical hardware shot

Choose the subsection for the actual board. Do not run an emulator as the
receiver while presenting that receiver as physical hardware.

### E-ink label with a USB LoRa gateway

1. Use the matching label and gateway firmware from `dev`. Rodrigo should confirm
   the actual board/build with Het before recording. Fit the correct LoRa antenna
   before powering a transmitting board; use data-capable USB cables.
2. Stop the software display emulator while retaining the AI workers:

   ```sh
   docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.software.yml stop device-emulator
   ```

   Starting `make software` again restarts the emulator; stop it again before
   another physical test. Also check that the label being filmed is the physical
   device and not an older emulator entry in the console.
3. Connect the **gateway** by USB to the same computer running Docker. Close any
   serial monitor holding its port. Keep the e-ink label powered and nearby.
4. In a separate terminal at the repository root, start the bridge:

   ```sh
   uv run --with aiomqtt --with pyserial tools/lora_bridge.py --mqtt-host localhost --mqtt-port 1883
   ```

   Leave this terminal running. If autodetection fails, add `--port` followed by
   the gateway's actual serial-port name. The gateway should show **Bridge:
   connected**, and the terminal should report an MQTT connection.
5. If the label is not yet assigned: **Shelf labels → Add labels → Start searching**.
   Press button **21** on a Vision Master E213, or **PRG** on a Wireless Paper,
   identify the tag marked **In your hand**, and assign it to the demo product.
   If it is already correctly assigned, preserve that setup instead of re-pairing.
6. Run/approve the agent recommendation using section 3. Record the real display
   and its product/SKU along with the approved price. For a visible change, choose
   a recommendation whose price differs from the current price. If necessary,
   press the label's check-in button and inspect the bridge output.
7. Record what happened. If the physical price does not update, keep the failure
   visible during troubleshooting; a web preview or broker publish is not proof
   of a redraw. See the current confirmation limitation below.

**Broker mode matters:** this bridge currently implements plaintext MQTT and
has no TLS/certificate option. The commands above use the local software stack
on port 1883, bound to loopback. Do not combine them with `make software-secure`
and expect the bridge to connect to port 8883. Do not expose this plaintext
broker publicly to work around connectivity.

For initial flashing, board variants and wiring, use the existing
[e-ink instructions](../edge/eink-e213/README.md) and
[gateway instructions](../edge/lora-gateway/README.md). This guide does not
replace the team's hardware setup session.

### ESP32 with LCDs

The LCD node uses Wi-Fi/MQTT directly; it does not use the USB LoRa bridge.
Confirm the firmware branch, product-to-display mapping, broker address and
2.4 GHz Wi-Fi settings with Het. A Wi-Fi board cannot reach the laptop through
its own `localhost`, and the default loopback-only broker is not a LAN endpoint.
Have the team establish the intended local network configuration before filming.

The two-LCD firmware is **PR #8**, still open when this guide was prepared.
Its own description lists unverified name-layout and two-display recovery tests.
Its optional dynamic display map is off by default and is not published by the
current dashboard. Do not enable it expecting automatic console pairing.

The LCD firmware does not send render acknowledgements. Show the actual LCD
changing on camera; do not claim the dashboard received an LCD acknowledgement.
See [LCD setup](../edge/esp32-lcd/README.md) and
[PR #8](https://github.com/RodrigoChenNz/cmpe295a-master_project/pull/8).

### Current hardware confirmation limitation

The merged LoRa bridge identifies a shown price using a hash of price and reason,
not an ordered publication ID. A new decision with the same price/reason can be
mistaken for an old display report. A pure-function reproduction of this issue
was repeated against `5bd1293`; the hardware path is not fully accepted yet.
There is also an unresolved concurrent-adoption race for an existing empty label.
Have one operator handle pairing during the recording, and track the underlying
fix separately. A successful single demonstration does not resolve either issue.

## 5. Suggested three-to-five-minute recording

| Shot | Show | Suggested narration |
| --- | --- | --- |
| 1 | Software status and selected product | "The demo feeds store observations into forecasting and our configured pricing policy. These inputs are synthetic." |
| 2 | Run store review now, then the completed steps | "The agent reviews the store and produces recommendations for owner review." |
| 3 | One price recommendation and its explanation | "Here are the current price, proposed price and contributing factors." |
| 4 | Feedback and Approve | "The owner keeps control by approving, rejecting or overriding the recommendation." |
| 5 | Product history and the actual label | "The approved price is published, and this is the physical label showing the result." Say this only after observing that result. |
| 6 | Stored decision/feedback | "The decision is recorded, and feedback informs later recommendations." |

Record the product ID, decision ID, original price and approved price so the
screen recording and hardware shot can be matched. Keep passwords, `.env`,
private keys and Wi-Fi configuration out of the recording. Do not claim measured
profit gains, customer retention, real payments or completed hardware reliability
testing from this demonstration.

## 6. Troubleshooting during rehearsal

| Symptom | Check/action |
| --- | --- |
| Cannot sign in | Use the bootstrap account from the local `.env`; confirm the API is healthy and the browser/API ports match. |
| Run button is missing | Sign in as a manager or superadmin. A viewer cannot run or approve agent work. |
| Run button is disabled | Inspect the queued/running review instead of clicking repeatedly. Inspect API logs if it stops progressing. |
| Forecast step fails | Check `simulator` and `forecaster`; wait for fresh observations and forecasts. |
| Pricing step fails | Check `pricing-agent`, MQTT connectivity and the configured checkpoint. The run reports failure if proposals/explanations do not arrive within 90 seconds. |
| No pending price for the product | Check Kind/Status filters, agent exclusion, recent observations and auto-approval. Use a fresh run after changing settings. |
| Approval does not change the shelf immediately | Check Price delivery is Immediate, the right product/label is paired, and the gateway/bridge is connected. |
| Gateway is not found | Use a data cable, close the serial monitor, identify the gateway port and pass `--port`. |
| LoRa bridge cannot connect | These bridge instructions require local port 1883, not the secure-only 8883 configuration. |
| Model shows rule rather than DQN | Check the `.env` policy/path and checkpoint, then recreate the software worker before recording. |
| Label looks correct but delivery status is confusing | Check whether the receiver is emulated, LCD or e-ink. Apply the confirmation limitations above; do not present status alone as physical evidence. |

Useful inspection commands from the repository root:

```sh
docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.software.yml ps
docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.software.yml logs --tail 80 pricing-agent forecaster dashboard-api
```

`make ready` is a mutating software/emulator acceptance test: it approves a test
publication. It is not a universal physical-hardware test, and its receiver
freshness checks may not fit a sleeping e-ink label. Do not run it during the
physical recording and describe the result as hardware acceptance.

To stop afterward: Ctrl-C stops the foreground LoRa bridge; `make software-down`
stops the software containers and preserves their data.

## 7. Handoff checklist before Rodrigo records

- [ ] Rodrigo can sign in and find Store agent and Decisions inbox without assistance.
- [ ] Parth confirms the intended model/checkpoint is loaded and a new review succeeds.
- [ ] One product is configured to ask for approval and immediate publication.
- [ ] Het/Rodrigo confirm the actual board, firmware, product mapping and broker mode.
- [ ] Emulator is stopped for the physical shot; the real display is observed updating.
- [ ] The team has recorded any remaining confirmation/reliability limitations honestly.

For architecture and experiment details, see [SOFTWARE.md](SOFTWARE.md).
For the broader commerce demo, see [COMMERCE.md](COMMERCE.md).
