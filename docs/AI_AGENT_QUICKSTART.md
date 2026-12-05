# AI agent quick-start for the recording

One page for the person operating the console on camera. This assumes the
stack is already running (laptop or hosted) and you can sign in. For
installation, the hardware and troubleshooting, use the
[full operator guide](AI_AGENT_VIDEO_GUIDE.md).

Two agents exist, and they are different things:

- **Store agent**: the nightly review inside the console. It proposes prices,
  purchase orders and listings for the owner to approve. No chat box, no API key.
- **Shopper agent** (`agents/shopper`): a Claude buying agent run from a
  terminal that shops at the store on a visitor's behalf. It is the only part
  that calls an LLM and needs `ANTHROPIC_API_KEY`.

## Before pressing Record

1. Start the stack: `python tools/dev.py up` (any OS) or `make software`. Or use
   the hosted store, <https://shelfiq-sjsu.northcentralus.cloudapp.azure.com>,
   which runs the same workers and needs nothing installed. Do not use
   `make demo` as proof of the agent: that mode runs a fake publisher.
2. Put the store at its baseline: `python tools/dev.py reset --run` (hosted:
   `python tools/demo_reset.py --api https://<host> --run`). This restores the
   26 products, publishes their prices to the labels and runs one review, so
   the inbox already holds fresh price proposals.
3. Sign in at **http://localhost:5173** (hosted: the site root) with the bootstrap
   account in `.env`. On **Software status** (`/system`) the broker is connected
   and **Latest pricing policy** reads `rules-1.0`: the pricing on this branch is
   rule based, with an explanation that adds up to the price. There is no DQN
   checkpoint to load.
4. Pick one product and its shelf label. In the product settings clear
   **Auto-approve up to %** (empty means always ask), leave **Exclude from the
   agent entirely** unchecked, and save.
5. In **Commerce → Commerce settings**, set **Price delivery** to **Immediately
   after approval**, keep **Nightly review** off for the manual recording, and save.

## What to click and show

| Step | Action | What to explain |
| --- | --- | --- |
| 1 | **Commerce → Store agent → Run store review now** | The agent starts a store review. |
| 2 | Wait for the new run to say **succeeded**; open its step results. | It reviews outcomes, imports the mock competitors' prices, checks forecasts, prices, proposes purchases and listings, and closes the books. |
| 3 | Open **Decisions inbox**; set **Kind = price**, **Status = pending**. | Find the fresh proposal for the chosen product. The bell in the header counts these too. |
| 4 | Show **Current → Proposed**, the explanation and its factors. | Each factor is a dollar amount; they add up to the proposed price. A hold is a valid result. |
| 5 | Add a **Feedback reason** and **tag**, then **Approve**. | The owner decides. Reject and Override are the alternatives; recent verdicts damp the next review. |
| 6 | Open the label page and film the physical display. | Match product and approved price to what the shelf shows. |

**Price Suggestions** is another view of the same pricing queue, not a second agent.

## If filming physical hardware

- The Wi-Fi LCD node (`edge/esp32-lcd`) needs no bridge. Point it at the hosted
  broker (`MQTT_BROKER` = the hosted host, port 1883, user `shelf`); any 2.4 GHz
  Wi-Fi or phone hotspot with internet works. The laptop stack keeps its broker
  on loopback, so a Wi-Fi board cannot reach a laptop.
- E-ink labels need the USB LoRa gateway and `make lora` on the laptop stack.
- Stop the emulator so it cannot be mistaken for the physical receiver:

  ```sh
  docker compose --env-file .env -f infra/compose/docker-compose.yml -f infra/compose/docker-compose.software.yml stop device-emulator
  ```

- A web preview or a green status is not proof that a display changed. The LCD
  sends no acknowledgement, and an e-ink label that re-shows the same price and
  reason cannot be told apart from its earlier report. Film the display.

## Suggested closing sentence

> The agent proposes prices with an explanation that adds up, the owner reviews
> them, and approved prices reach the shelf within seconds. Store inputs are
> synthetic; feedback is recorded and damps later proposals.

Say the physical update succeeded only after seeing it. Keep passwords, `.env`
and Wi-Fi details off camera.
