"""The shelf label's config.py, written from .env.

The board (edge/esp32-lcd) follows exactly one store, chosen when it is
flashed: `python tools/dev.py label --hosted` for the booth (the Azure store)
or `--local` for development (this laptop's broker). It never switches on its
own: the two stores are different databases in different states. Nothing here
is committed; .env holds the Wi-Fi password and the hosted broker login.

.env keys:
    LABEL_WIFI_SSID / LABEL_WIFI_PASSWORD        the network the board joins (2.4 GHz)
    LABEL_WIFI_SSID_2 / LABEL_WIFI_PASSWORD_2    an optional second network
    LAN_HOST                                     this laptop on the booth Wi-Fi (local broker)
    HOSTED_HOST, HOSTED_MQTT_USER, HOSTED_MQTT_PASSWORD   the Azure store's broker and login
    LABEL_DISPLAYS                               optional JSON list overriding the two LCDs
    LABEL_PORT                                   serial port (COM7, /dev/ttyUSB0); empty = detect
"""

from __future__ import annotations

import json

DEFAULT_DISPLAYS = [
    {"sku": "SKU-001", "sda": 21, "scl": 22, "name": "MILK ORGANIC 1L", "label": "SHLF-0142"},
    {"sku": "SKU-003", "sda": 16, "scl": 17, "name": "EGGS FREERANGE", "label": "SHLF-0121"},
]


def render(env: dict, *, target: str) -> str:
    """config.py text for the board, following exactly one store: target is
    "local" (this laptop's broker at LAN_HOST) or "hosted" (HOSTED_HOST with
    its login). Raises ValueError when something needed is missing."""
    wifi = []
    for n in ("", "_2"):
        ssid = (env.get(f"LABEL_WIFI_SSID{n}") or "").strip()
        if ssid:
            wifi.append((ssid, env.get(f"LABEL_WIFI_PASSWORD{n}") or ""))
    if not wifi:
        raise ValueError("LABEL_WIFI_SSID is empty in .env: the board needs a Wi-Fi to join")
    if target == "local":
        host = (env.get("LAN_HOST") or "").strip()
        if not host:
            raise ValueError("LAN_HOST is empty in .env: the laptop's address on the booth Wi-Fi")
        broker = {"name": "laptop", "host": host, "port": 1883}
    elif target == "hosted":
        host = (env.get("HOSTED_HOST") or "").strip()
        if not host:
            raise ValueError("HOSTED_HOST is empty in .env: the hosted store's address")
        broker = {"name": "hosted", "host": host, "port": 1883}
        if (env.get("HOSTED_MQTT_USER") or "").strip():
            broker["user"] = env["HOSTED_MQTT_USER"].strip()
            broker["password"] = env.get("HOSTED_MQTT_PASSWORD") or ""
    else:
        raise ValueError("target must be 'local' or 'hosted'")
    displays = json.loads(env["LABEL_DISPLAYS"]) if (env.get("LABEL_DISPLAYS") or "").strip() else DEFAULT_DISPLAYS
    lines = [
        "# Written by `python tools/dev.py label --" + target + "` from .env. Do not edit or commit:",
        "# run the command again to change anything. The board joins the first network",
        "# it can see and follows this one broker; it never switches stores by itself.",
        "",
        "WIFI = [",
        *[f"    ({json.dumps(s)}, {json.dumps(p)})," for s, p in wifi],
        "]",
        "",
        f"BROKER = {json.dumps(broker)}",
        "",
        'TOPIC = "retail/price/+"',
        "",
        "# One entry per LCD on this board: pins are wires, label is the console's label id.",
        "DISPLAYS = [",
        *[f"    {json.dumps(d)}," for d in displays],
        "]",
        "SHOW_REASON = True",
        "# Follow the console: which product each label shows comes from the retained",
        "# retail/config/display_map; DISPLAYS above is only the start before the first map.",
        "DYNAMIC_MAP = True",
        "",
    ]
    return "\n".join(lines)
