# Recreating the ShelfIQ project

This guide rebuilds the project from a clean copy: the software first, then the two kinds of shelf label. **The software runs without any hardware.** The labels are optional.

- Repository: <https://github.com/RodrigoChenNz/cmpe295a-master_project>
- Hosted demo (may be switched off after the semester): <https://shelfiq-sjsu.northcentralus.cloudapp.azure.com/shop>

## 1. What you need

### Software

| Tool | Needed for |
|---|---|
| Docker Desktop (Compose v2) | Everything |
| Python 3.11 or newer | The helper scripts and tests |
| `uv` | The LoRa bridge (e-ink label only) |
| PlatformIO | Flashing the e-ink label and the LoRa gateway |
| Thonny | Installing MicroPython on the ESP32 (LCD label only) |

`make` is optional. `python tools/dev.py` runs the main commands on any system, including Windows.

### Hardware

**E-ink label, over LoRa**

| Part | Notes |
|---|---|
| Heltec Vision Master E213 | One per label. ESP32-S3, SX1262 LoRa radio, 2.13-inch 250×122 e-ink panel. |
| Heltec WiFi LoRa 32, V3 or V4 | One gateway serves all the labels. V2 and older do not work. |
| 915 MHz LoRa antennas | One per board. **Attach them before powering a board.** |
| USB-C data cables | For flashing. The gateway also stays plugged into the computer. |
| LiPo battery for the Heltec board | Optional. The label also runs on USB power. |

**LCD label, over Wi-Fi**

| Part | Notes |
|---|---|
| ESP32 DevKit | One board drives one or two LCDs. |
| 16x2 character LCD with a PCF8574 I2C backpack | One or two. |
| Jumper wires and a USB data cable | No soldering needed. |
| 2.4 GHz Wi-Fi network | The ESP32 does not join 5 GHz networks. |

## 2. Run the software

From the project folder, on macOS or Linux:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-api.txt -r agents/shopper/requirements.txt
.venv/bin/python tools/dev.py up
.venv/bin/python tools/dev.py reset --run
```

On Windows, use `python -m venv .venv`, and replace `.venv/bin/` with `.venv\Scripts\` in the other commands.

The first start builds the Docker images and takes several minutes. `up` creates `.env` from `.env.example`. `reset --run` loads the 26-product catalogue and runs the store agent once, so there are price suggestions to review.

| Address | What it is |
|---|---|
| <http://localhost:5173> | Manager console. Sign in with `admin@admin.com` / `admin`. |
| <http://localhost:5173/shop> | Storefront |
| <http://localhost:8000/docs> | API documentation |

**No hardware?** Set `EMULATE_LABELS=*` in `.env` and run `tools/dev.py up` again. Then open a product in the console, click **Link a label** and add a new LCD label. A software emulator confirms prices for it.

**Optional AI shopper.** Put your own `ANTHROPIC_API_KEY` in `.env`, then run `.venv/bin/python tools/dev.py shopper`.

## 3. Check that it works

1. Sign in to the console and open **Commerce → Decisions inbox**. It should list price suggestions.
2. Open **Details** on one. The listed amounts should add up to the proposed price.
3. Approve it. The new price should appear in the storefront and in the product's price history.

To run the automated tests:

```bash
.venv/bin/pip install -e '.[dev]'
make validate       # message contracts
make integration    # all tests, with a separate test database and MQTT broker
```

## 4. Build the e-ink label (LoRa)

1. Attach the antennas to both boards.
2. Flash the gateway. Use `v4` instead of `v3` if the board says V4.
   ```bash
   cd edge/lora-gateway
   pio run -e v3 -t upload
   ```
3. Flash the label. `pio device list` shows its port.
   ```bash
   cd edge/eink-e213
   cp include/config.example.h include/config.h
   pio run -e e213 -t upload --upload-port <PORT>
   ```
4. Leave the gateway plugged into the computer. With the software running, start the bridge from the project folder:
   ```bash
   make lora
   ```
   Without `make`: `uv run --with aiomqtt --with pyserial tools/lora_bridge.py`
5. In the console, open **Shelf labels → Add labels → Start searching**. Press button **21** on the label, then choose a product.

The label redraws about 3 seconds after a price is approved. Details and troubleshooting: [e-ink label](../edge/eink-e213/README.md), [LoRa gateway](../edge/lora-gateway/README.md).

## 5. Build the LCD label (Wi-Fi)

1. Wire the LCDs. Both backpacks keep their default address, 0x27.

   | Backpack pin | LCD 1 | LCD 2 (optional) |
   |---|---|---|
   | GND | GND | GND |
   | VCC | VIN (5 V) | VIN (5 V) |
   | SDA | GPIO21 | GPIO16 (marked RX2) |
   | SCL | GPIO22 | GPIO17 (marked TX2) |

2. Install MicroPython on the ESP32 with Thonny (**Tools → Options → Interpreter → Install or update MicroPython**), then close Thonny.
3. In `.env`, set `LAN_HOST` to this computer's Wi-Fi address, and fill in `LABEL_WIFI_SSID` and `LABEL_WIFI_PASSWORD`.
4. Restart the software so the board can reach it, then copy the firmware to the board:
   ```bash
   .venv/bin/pip install mpremote pyserial
   .venv/bin/python tools/dev.py --lan up
   .venv/bin/python tools/dev.py label --local
   ```
5. In the console, link the LCD label to a product. The LCD shows that product's price.

Details and troubleshooting: [LCD label](../edge/esp32-lcd/README.md).

## 6. Stop or start over

| Command | What it does |
|---|---|
| `.venv/bin/python tools/dev.py down` | Stops everything and keeps the data |
| `.venv/bin/python tools/dev.py fresh` | Deletes this stack's database and starts again |

## 7. Where things are

| Folder | Contents |
|---|---|
| `services/dashboard-api`, `services/dashboard-web` | API (FastAPI) and manager console (React) |
| `retail/` | Simulator, forecaster, pricing rules and label emulator |
| `edge/` | Firmware for the two labels and the LoRa gateway |
| `contracts/` | JSON Schemas for the MQTT messages |
| `infra/` | Docker Compose files, database schema and demo data |
| `agents/shopper` | AI shopper |
| `tests/`, `tools/` | Automated tests and helper scripts |

More guides: [demo runbook](DEMO.md), [software guide](SOFTWARE.md), [commerce guide](COMMERCE.md), [cloud deployment](CLOUD.md).
