# AI agent quick-start for Rodrigo's recording

Use the team's current `dev` checkout. This page assumes Docker, the software
workers and the selected model are already set up. For installation, checkpoints,
hardware connections and troubleshooting, use the
[full operator guide](AI_AGENT_VIDEO_GUIDE.md).

## Before pressing Record

1. Start the actual worker stack with `make software` from the repository root.
   Do not use `make demo` as proof of AI inference: that mode uses a fake publisher.
2. Open **http://localhost:5173** and sign in with the local account in `.env`.
3. In **Software status**, check the broker, observations, forecasting and pricing.
   Confirm the model shown is the one being demonstrated. DQN requires the team's
   checkpoint; the default rule policy is not trained DQN.
4. Pick one product and its shelf label. In the product settings, clear
   **Auto-approve up to %** (empty means always ask), leave **Exclude from the
   agent entirely** unchecked, and save.
5. In **Commerce → Commerce settings**, set **Price delivery → Immediately after
   approval**, keep **Nightly review** off for the manual recording, and save.

## What to click and show

| Step | Action | What to explain |
| --- | --- | --- |
| 1 | **Commerce → Store agent → Run store review now** | The agent starts a store review. |
| 2 | Wait for the new run to say **succeeded**; show its step results. | It checks outcomes, market observations, forecasts, pricing, procurement, listings and accounting. |
| 3 | Open **Decisions inbox**; set **Kind = price**, **Status = pending**. | Find a fresh recommendation for the chosen product. |
| 4 | Show **Current → Proposed**, explanation and factors. | Explain the actual values shown, including a hold-price recommendation if that is the result. |
| 5 | Add **Feedback reason/tag**, then click **Approve**. | The owner controls whether the recommendation is applied. Reject and Override are alternatives. |
| 6 | Show the product/label page and film the actual physical display. | Match the product and approved price to what is visibly on the shelf. |

The agent has no chat box or prompt to enter. **Price Suggestions** is another
view of the same pricing queue; it is not a separate agent.

## If filming physical hardware

- Have Het/Rodrigo verify the board, firmware, product mapping and broker connection
  first. E-ink needs the USB LoRa bridge; the Wi-Fi LCD node does not.
- Stop the emulator so it cannot be mistaken for the physical receiver:

  ```sh
  docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.software.yml stop device-emulator
  ```

- The current LoRa bridge uses local MQTT port 1883, not the secure 8883 overlay.
  Follow the full guide for its connection command and label pairing.
- A web preview or a green status alone is not proof that a real display changed.
  The e-ink repeated-price confirmation issue remains unresolved; LCD firmware
  has no render acknowledgement. Record the actual display and state the limits.

## Suggested closing sentence

> The agent generates recommendations and explanations, the owner reviews them,
> and approved prices are published to the shelf. This demonstration uses
> synthetic store inputs; feedback is recorded for later recommendations.

Only say the physical update succeeded after observing it. Feedback does not
retrain model weights live. Do not record passwords, private keys or Wi-Fi details.
