# The board's config.py is written for you: put the Wi-Fi and the hosted login in the
# repo's .env (see .env.example, LABEL_* and HOSTED_*) and run
#     python tools/dev.py label --hosted|--local
# (--hosted for the booth, --local for development) which writes config.py from
# .env and copies lcd.py, main.py and config.py to the board over USB. config.py is gitignored (it holds the Wi-Fi password).
#
# What it contains, if you ever write it by hand:

# Networks, tried in the order they are visible. 2.4 GHz only.
WIFI = [
    ("your-hotspot-name", "its-password"),
    ("your-home-wifi", "its-password"),
]

# Exactly one broker: the store this board follows. Chosen when the board is
# flashed (dev.py label --hosted or --local); the board never switches by itself.
BROKER = {"name": "hosted", "host": "shelfiq-sjsu.northcentralus.cloudapp.azure.com",   # docs/CLOUD.md
          "port": 1883, "user": "shelf", "password": "MQTT_SHELF_PASSWORD from the VM"}
# BROKER = {"name": "laptop", "host": "192.168.1.10", "port": 1883}                    # python tools/dev.py --lan up

TOPIC = "retail/price/+"

# One entry per LCD. Wiring B (no soldering): LCD 1 on GPIO 21/22, LCD 2 on GPIO 16/17.
# "label" is the console's label id, so the board can confirm what it shows.
DISPLAYS = [
    {"sku": "SKU-001", "sda": 21, "scl": 22, "name": "MILK ORGANIC 1L", "label": "SHLF-0142"},
    {"sku": "SKU-003", "sda": 16, "scl": 17, "name": "EGGS FREERANGE", "label": "SHLF-0121"},
]
SHOW_REASON = True   # "$3.49 Demand up" on line 2 instead of the price alone
DYNAMIC_MAP = True   # follow the console: it re-points a display over retail/config/display_map

# The older single-network form still works:
# WIFI_SSID = "..."; WIFI_PASSWORD = "..."; MQTT_BROKER = "192.168.1.10"; MQTT_PORT = 1883
