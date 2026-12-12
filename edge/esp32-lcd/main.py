"""Shelf-edge node: ESP32 + 16x2 I2C LCD.

Subscribes to retail/price/{product_id} (contracts/price.schema.json), shows
the live price on the LCD, and keeps the last known price in flash (NVS) so the
shelf is never blank after a power cut or a network outage.

LCD line 1: SKU + price, right aligned     e.g.  SKU-001   $12.99
LCD line 2: reason_tag, verbatim (<= 16)   e.g.  Competitor up
Line 2 reads [cached] until the first live message after a reboot.

One node can drive several LCDs. config.DISPLAYS lists them, one entry per LCD:
    DISPLAYS = [
        {"sku": "SKU-001", "sda": 21, "scl": 22},            # LCD 1 on GPIO 21/22
        {"sku": "SKU-003", "sda": 16, "scl": 17},            # LCD 2 on its own bus
    ]
or, with both on the same two wires (second backpack's A0 pad closed):
    DISPLAYS = [
        {"sku": "SKU-001", "addr": 0x27},
        {"sku": "SKU-003", "addr": 0x26},
    ]
Keys: sku (required), addr (optional, default: first address found on that
bus that is not already used), sda (default 21), scl (default 22),
name (optional, see below), label (optional, see the display map below).
If config has no DISPLAYS the node behaves as before: SKU-001 on the first
display it finds.

Shelf-label layout (optional). Add a "name" to a display and that LCD shows
the product name instead of the SKU:
    {"sku": "SKU-001", "sda": 21, "scl": 22, "name": "MILK ORGANIC 1L"}
    LCD line 1: the name, cut at 16 characters    e.g.  MILK ORGANIC 1L
    LCD line 2: the price only                    e.g.  $3.49
                (price + [cached] until the first live message after a reboot)
Set SHOW_REASON = True in config.py to add the reason after the price
(e.g. "$3.49 Manager s"), as the console preview does.
The price message does not carry the product name (contracts/price.schema.json),
so the name comes from config.py, or from the display map below.

Dynamic display map (optional). Set DYNAMIC_MAP = True in config.py and the
board also subscribes to retail/config/display_map. A retained message there
    {"displays": [{"sku": "SKU-001", "name": "MILK ORGANIC 1L"},
                  {"sku": "SKU-003", "name": "EGGS FREERANGE"}]}
decides which product each LCD shows and the name on its line 1, with no
re-flashing. An entry that has a "label" (the console's label id, e.g.
"SHLF-0142") goes to the display whose config.DISPLAYS entry has the same
"label"; the console (dashboard-api gate.publish_display_map) publishes the
map in this form whenever an LCD label is linked, unlinked or its product is
renamed, and each time it connects to the broker. "sku": null means the label
is linked to nothing: that display shows "Not linked" and its label id until
it is linked again. An entry without a "label" goes to the display at the
same position (entry 0 = first display in config.DISPLAYS). Entries for labels
this board does not have are ignored. An entry replaces that display's sku and
name (no name = SKU layout); displays with no entry keep what config.py says.
The pins stay in config.py, because they are wires. The latest valid map is
saved in flash and used after a power cut. A product's sku can be at most 15
characters (flash key limit). Without DYNAMIC_MAP the board ignores the map
and subscribes to prices only.
"""
import network, time, json, machine, ubinascii, esp32
from machine import I2C, Pin
from umqtt.simple import MQTTClient
from lcd import I2cLcd
import config

MAP_TOPIC = "retail/config/display_map"
DYNAMIC_MAP = getattr(config, "DYNAMIC_MAP", False)
SHOW_REASON = getattr(config, "SHOW_REASON", False)
SEEN_MAX = 100   # latest live price kept in RAM for this many products (DYNAMIC_MAP only)
FIRMWARE = "esp32-lcd/2.1"   # named in every shelf report, so the console knows what it talks to
PING_MS = 15000       # half the MQTT keepalive: without pings the broker (and a phone
                      # hotspot's NAT) drops the session after 45 s and the board is
                      # deaf for the next minute
HEARTBEAT_MS = 60000  # "still here" for each labelled display; the console marks an
                      # LCD offline after three missed beats

# ---- LCDs ----
DISPLAYS = getattr(config, "DISPLAYS", None) or [{"sku": "SKU-001"}]

buses = {}    # (sda, scl) -> I2C object; the ESP32 has two hardware buses, 0 and 1
used = set()  # (sda, scl, addr) already given to a display
SLOTS = {}    # index in DISPLAYS -> {"lcd": display, "sku": product_id, "label": console label id or None, "name": line 1 text or None}
first_error = None

for i, d in enumerate(DISPLAYS):
    sku = d["sku"]
    try:
        pins = (d.get("sda", 21), d.get("scl", 22))
        if pins not in buses:
            buses[pins] = I2C(len(buses), scl=Pin(pins[1]), sda=Pin(pins[0]), freq=100000)
        bus = buses[pins]
        addr = d.get("addr")
        if addr is None:
            addr = [a for a in bus.scan() if pins + (a,) not in used][0]
        used.add(pins + (addr,))
        SLOTS[i] = {"lcd": I2cLcd(bus, addr), "sku": sku, "label": d.get("label"),
                    "name": str(d["name"])[:16] if d.get("name") else None}
        print("display for", sku, "at", hex(addr), "on SDA", pins[0], "SCL", pins[1])
    except Exception as e:
        print("display for", sku, "not started:", e)
        if first_error is None:
            first_error = e

if not SLOTS:
    raise first_error   # nothing to show prices on: stop, as before

# ---- last-known price, kept in flash (NVS) ----
nvs = esp32.NVS("shelf")
last = {}   # sku -> (price, reason) most recently shown
seen = {}   # sku -> (price, reason) latest live price of any product (DYNAMIC_MAP only, RAM)

def save_last(sku, price, reason):
    try:
        nvs.set_blob(sku, json.dumps({"p": price, "r": reason}).encode())
        nvs.commit()
    except Exception as e:
        print("save failed:", e)

def load_last(sku):
    try:
        buf = bytearray(96)
        n = nvs.get_blob(sku, buf)
        d = json.loads(bytes(buf[:n]))
        return float(d["p"]), str(d["r"])
    except Exception:
        return None

def save_map(entries):
    try:
        nvs.set_blob("map", json.dumps(entries).encode())
        nvs.commit()
    except Exception as e:
        print("save failed:", e)

def load_map():
    try:
        buf = bytearray(512)
        n = nvs.get_blob("map", buf)
        return json.loads(bytes(buf[:n]))
    except Exception:
        return None

# ---- drawing ----
def line1(sku, price):
    p = "$%.2f" % price
    gap = max(1, 16 - len(sku) - len(p))
    return (sku + " " * gap + p)[:16]

def price_line(price, reason, cached):
    p = "$%.2f" % price
    if cached:
        return (p + " [cached]")[:16]
    room = 16 - len(p) - 1
    if SHOW_REASON and reason and room >= 4:
        return (p + " " + reason[:room])[:16]
    return p

def draw(s, price, reason, cached=False, lines=None):
    if lines:
        # The console's own layout for this price (see render_lines): drawing
        # exactly these two lines is what lets this label confirm the price.
        s["lcd"].write_line(0, lines[0])
        s["lcd"].write_line(1, lines[1])
    elif s["name"]:
        s["lcd"].write_line(0, s["name"])
        s["lcd"].write_line(1, price_line(price, reason, cached))
    else:
        s["lcd"].write_line(0, line1(s["sku"], price))
        s["lcd"].write_line(1, reason[:16])

def show(sku, price, reason, cached=False, lines=None):
    """Draws the price on every display showing that product; returns those displays."""
    drawn = [s for s in SLOTS.values() if s["sku"] == sku]
    for s in drawn:
        draw(s, price, reason, cached, lines)
    if not drawn:
        print("no display for", sku)
    return drawn

def remember(sku, price, reason):
    if last.get(sku) != (price, reason):
        save_last(sku, price, reason)
        last[sku] = (price, reason)

# ---- telling the console what the glass shows ----
def render_lines(display_name, price, reason):
    """The console's layout for a shelf label (retail/device.py render_lines):
    the display name on line 1, price and reason on line 2. The console compares
    a confirmation against exactly these lines, so this must stay in step."""
    money = "$%.2f" % price
    room = 16 - len(money) - 1
    line2 = money + " " + reason[:room] if room >= 4 and reason else money
    return display_name.upper()[:16], line2[:16]

time_synced = False

def sync_time():
    """Shelf reports carry timestamps; the ESP32 has no clock until NTP sets one."""
    global time_synced
    if time_synced:
        return
    try:
        import ntptime
        ntptime.settime()
        time_synced = True
    except Exception as e:
        print("time sync failed:", e)

def iso_now():
    t = time.gmtime()
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % t[:6]

def wifi_rssi():
    try:
        return network.WLAN(network.STA_IF).status("rssi")
    except Exception:
        return None

outbox = []   # (topic, payload) reports waiting for the main loop to send them

def report(c, s, event, price=None, lines=None, publication_id=None):
    """Queue a ShelfObservation (contracts/shelf.schema.json) for one display:
    "rendered" right after a live price is drawn, "heartbeat" once a minute.
    Only displays with a console label id report; the console pairs that label
    with the product, marks it online and shows when it was last heard.

    Queued, never published here: this runs inside the MQTT callback, and
    umqtt.simple waits for a QoS 1 acknowledgement by reading the socket, so a
    publish nested in a callback swallows another publish's acknowledgement
    and blocks until the broker times the board out. The main loop sends."""
    if not s["label"] or s["sku"] is None or not time_synced:
        return   # an unlinked display has no product to report (the contract needs one)
    obs = {"label_id": s["label"], "product_id": s["sku"], "event": event,
           "ts": iso_now(), "firmware": FIRMWARE, "emulated": False}
    r = wifi_rssi()
    if isinstance(r, int) and -120 <= r <= 0:
        obs["rssi"] = r
    if event == "rendered":
        obs["publication_id"] = publication_id
        obs["price"] = price
        obs["line1"], obs["line2"] = lines
        obs["rendered_at"] = obs["ts"]
    outbox.append((b"retail/shelf/" + s["label"].encode(), json.dumps(obs).encode()))

def send_reports(c):
    """From the main loop only (see report): one QoS 1 publish per queued report."""
    while outbox:
        topic, payload = outbox[0]
        c.publish(topic, payload, qos=1)
        outbox.pop(0)

# ---- dynamic display map ----
def apply_map(entries):
    """Returns the displays that changed.

    An entry with a "label" goes to the display with that label in config.DISPLAYS;
    an entry without one goes to the display at the same position.
    """
    changed = []
    for pos, e in enumerate(entries):
        if not isinstance(e, dict):
            continue
        if "sku" not in e:
            continue
        sku, name = e["sku"], e.get("name")
        # None: the console has this label linked to nothing.
        if sku is not None and (not isinstance(sku, str) or not sku or len(sku) > 15):
            continue
        name = name[:16] if isinstance(name, str) and name else None
        label = e.get("label")
        if label is None:
            targets = [pos] if pos in SLOTS else []
        else:
            targets = [i for i, s in SLOTS.items() if s["label"] == label]
        for i in targets:
            s = SLOTS[i]
            if (s["sku"], s["name"]) != (sku, name):
                s["sku"], s["name"] = sku, name
                if i not in changed:
                    changed.append(i)
    return changed

def current_map():
    out = []
    for i in range(len(DISPLAYS)):
        s = SLOTS.get(i)
        out.append({"label": s["label"], "sku": s["sku"], "name": s["name"]} if s else {})
    return out

def unlinked(s):
    """The console has this label linked to no product: say so, like an e-ink
    label that isn't set up, rather than keep showing the last product."""
    s["lcd"].write_line(0, "Not linked")
    s["lcd"].write_line(1, s["label"] or "")

def refresh(s):
    """A display was pointed at another product: draw what we know about it."""
    sku = s["sku"]
    if sku is None:
        unlinked(s)
        return
    if sku in seen:
        price, reason = seen[sku]
        draw(s, price, reason)
        remember(sku, price, reason)
        return
    saved = last.get(sku) or load_last(sku)
    if saved:
        draw(s, saved[0], "[cached]", True)
        last[sku] = saved
    else:
        s["lcd"].write_line(0, "Waiting for")
        s["lcd"].write_line(1, "price...")

def on_map(payload):
    changed = apply_map(json.loads(payload.strip())["displays"])
    for i in changed:
        print("display", i, "now", SLOTS[i]["sku"], SLOTS[i]["name"])
        refresh(SLOTS[i])
    if changed:
        save_map(current_map())

if DYNAMIC_MAP:
    m = load_map()
    if m:
        apply_map(m)
        print("display map restored")

# ---- on boot: show the last known price straight away ----
for s in SLOTS.values():
    if s["sku"] is None:
        unlinked(s)
        continue
    saved = load_last(s["sku"])
    if saved:
        draw(s, saved[0], "[cached]", True)
        last[s["sku"]] = saved
        print("restored", s["sku"], saved)
    else:
        s["lcd"].write_line(0, "Connecting...")
        s["lcd"].write_line(1, "")

# ---- profiles ----
# config.py lists the networks the board may join and exactly one broker to
# follow (python tools/dev.py label --hosted | --local writes it from .env).
# The board never switches between stores on its own: the laptop stack and the
# hosted store are different databases in different states.
# An old config.py with WIFI_SSID / MQTT_BROKER still works.
def profiles():
    wifi = list(getattr(config, "WIFI", []))
    if getattr(config, "WIFI_SSID", None):
        wifi.append((config.WIFI_SSID, getattr(config, "WIFI_PASSWORD", "")))
    broker = getattr(config, "BROKER", None)
    if broker is None and getattr(config, "MQTT_BROKER", None):
        broker = {"name": config.MQTT_BROKER, "host": config.MQTT_BROKER,
                  "port": getattr(config, "MQTT_PORT", 1883),
                  "user": getattr(config, "MQTT_USER", None),
                  "password": getattr(config, "MQTT_PASSWORD", None)}
    return wifi, broker

WIFI_PROFILES, BROKER = profiles()
TOPIC = getattr(config, "TOPIC", "retail/price/+")

# ---- Wi-Fi ----
def wifi_connect():
    """True once the board is on a Wi-Fi (and its clock is set)."""
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    try:
        # No Wi-Fi power saving: with modem sleep on, a price published while the
        # radio dozes waits for the next time the board transmits (up to the
        # 15 s ping), so an approval took 10-15 s to reach the glass. The board
        # is mains powered; it can keep the radio awake.
        wlan.config(pm=network.WLAN.PM_NONE)
    except (AttributeError, ValueError, OSError):
        pass
    if wlan.isconnected():
        sync_time()
        return True
    if not WIFI_PROFILES:
        print("config.py lists no Wi-Fi")
        time.sleep(10)
        return False
    # Prefer a network that is actually in the air right now.
    try:
        visible = set(ap[0].decode() for ap in wlan.scan())
    except OSError:
        visible = set()
    ordered = [w for w in WIFI_PROFILES if w[0] in visible] + [w for w in WIFI_PROFILES if w[0] not in visible]
    ssid, password = ordered[0]
    try:
        if wlan.status() != network.STAT_CONNECTING:
            print("joining Wi-Fi", ssid)
            wlan.connect(ssid, password)
    except OSError as e:
        # "Wifi Internal State Error": the driver is still on its last attempt
        # (the network is gone or out of reach). Wait for it rather than nag.
        print("wifi busy:", e)
    t = 20
    while not wlan.isconnected() and t > 0:
        time.sleep(1)
        t -= 1
    if not wlan.isconnected():
        print("Wi-Fi", ssid, "not reachable yet")
        try:
            wlan.disconnect()   # reset a stuck attempt so the next one starts clean
        except OSError:
            pass
        return False
    sync_time()
    return True

# ---- MQTT ----
def on_message(topic, payload):
    try:
        t = topic.decode()
        if t == MAP_TOPIC:
            if DYNAMIC_MAP:
                on_map(payload)
            return
        sku = t.split("/")[-1]
        msg = json.loads(payload)
        if msg["product_id"] != sku:
            print("topic/payload mismatch, ignored")
            return
        price = float(msg["price"])
        reason = str(msg["reason_tag"])
        if DYNAMIC_MAP and (sku in seen or len(seen) < SEEN_MAX):
            seen[sku] = (price, reason)
        # A price from the console carries the display name and a publication id;
        # draw the console's layout so the confirmation below can match it exactly.
        name = msg.get("display_name")
        lines = render_lines(name, price, reason) if name else None
        drawn = show(sku, price, reason, lines=lines)
        if drawn:
            remember(sku, price, reason)
            print("shown:", sku, price, reason)
            publication = msg.get("publication_id")
            if lines and publication:
                for s in drawn:
                    report(client, s, "rendered", price, lines, publication)
    except Exception as e:
        print("bad message ignored:", e)

def mqtt_connect():
    cid = "hb-" + ubinascii.hexlify(machine.unique_id()).decode()
    # A login is optional: the laptop's broker has none, the hosted one does.
    c = MQTTClient(cid, BROKER["host"], port=BROKER.get("port", 1883), keepalive=30,
                   user=BROKER.get("user"), password=BROKER.get("password"))
    c.set_callback(on_message)
    c.connect()
    c.subscribe(TOPIC, qos=1)
    if DYNAMIC_MAP:
        c.subscribe(MAP_TOPIC, qos=1)
    return c

# ---- main ----
client = None
last_ping = last_beat = time.ticks_ms()
while True:
    try:
        if client is None:
            if not wifi_connect():
                time.sleep(5)
                continue
            if not BROKER:
                print("config.py names no broker; run: python tools/dev.py label --hosted (or --local)")
                time.sleep(10)
                continue
            client = mqtt_connect()
            print("MQTT connected, following", BROKER.get("name", BROKER["host"]), "at", BROKER["host"], "- subscribed to", TOPIC)
            last_ping = last_beat = time.ticks_ms()
            for s in SLOTS.values():
                if s["sku"] is None:
                    unlinked(s)
                elif s["sku"] not in last:
                    s["lcd"].write_line(0, "Waiting for")
                    s["lcd"].write_line(1, "price...")
                report(client, s, "heartbeat")
        client.check_msg()
        now = time.ticks_ms()
        if time.ticks_diff(now, last_beat) > HEARTBEAT_MS:
            for s in SLOTS.values():
                report(client, s, "heartbeat")
            last_beat = now
        if outbox:
            send_reports(client)
            last_ping = now        # a publish is traffic too
        elif time.ticks_diff(now, last_ping) > PING_MS:
            client.ping()
            last_ping = now
        time.sleep_ms(100)
    except OSError as e:
        print("connection problem:", e)
        client = None
        del outbox[:]              # stale reports; the next connection heartbeats afresh
        time.sleep(3)
