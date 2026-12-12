#!/usr/bin/env python3
"""The ShelfIQ stack from one script, on any laptop with Docker Desktop and Python.

`make` is not installed on Windows by default, and the compose command lines
are long. This script is the same set of commands with nothing else to install:

    python tools/dev.py up            # the complete software stack (API, console, workers, mock competitors)
    python tools/dev.py up --lan      # the same, reachable from other laptops on the Wi-Fi (needs LAN_HOST in .env)
    python tools/dev.py up --observe  # the same, plus Prometheus and Grafana
    python tools/dev.py reset [--run] # put the demo store back to its baseline (then run the nightly agent)
    python tools/dev.py down          # stop everything, keep data
    python tools/dev.py fresh         # stop, delete the software database, start again from the seed
    python tools/dev.py ps | logs [service] | psql
    python tools/dev.py check         # readiness checks: pipeline round trip and the commerce flow
    python tools/dev.py shopper [question]   # the Claude shopper agent in its own container
    python tools/dev.py label --hosted|--local   # flash the ESP32 label to follow the Azure store or this laptop

Flags combine: `up --lan --observe`. Every command runs from the repo root and
reads .env there; `up` creates .env from .env.example on first use.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_DIR = ROOT / "infra" / "compose"
BASE = ["docker", "compose", "--env-file", ".env", "-f", "infra/compose/docker-compose.yml", "-f", "infra/compose/docker-compose.software.yml"]
OVERLAYS = {
    "lan": "infra/compose/docker-compose.lan.yml",
    "observe": "infra/compose/docker-compose.observability.yml",
}
PYTHON = sys.executable


def compose(args, *extra, check=True):
    cmd = list(BASE)
    for name, path in OVERLAYS.items():
        if getattr(args, name, False):
            cmd += ["-f", path]
    cmd += list(extra)
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    print("$", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT, env=env, check=check)


def ensure_env():
    env = ROOT / ".env"
    if not env.exists():
        shutil.copy(ROOT / ".env.example", env)
        print("created .env from .env.example; set ANTHROPIC_API_KEY there to use the shopper agent")


def up(args):
    ensure_env()
    if args.lan:
        from dotenv import dotenv_values

        if not dotenv_values(ROOT / ".env").get("LAN_HOST"):
            sys.exit("--lan needs LAN_HOST in .env: this laptop's address on the booth Wi-Fi (ipconfig / ifconfig).")
    compose(args, "up", "-d", "--build", "--remove-orphans")
    compose(args, "ps")
    print("\nConsole: http://localhost:5173  API: http://localhost:8000  Competitors: http://localhost:8100")
    if args.observe:
        print("Grafana: http://localhost:3000 (admin / admin)  Prometheus: http://localhost:9090")
    if args.lan:
        from dotenv import dotenv_values

        host = dotenv_values(ROOT / ".env")["LAN_HOST"]
        print(f"On the booth Wi-Fi: console http://{host}:5173, store http://{host}:8000, competitors http://{host}:8100")
        if os.name == "nt":
            # Docker Desktop binds published ports on every interface through its
            # backend process; visitors get "site unreachable" when it is not there
            # (stack stopped with Docker Desktop, or the firewall prompt was declined).
            if windows_listens_on(8000):
                print("Windows is listening on 0.0.0.0:8000 for Docker; other devices on the Wi-Fi can reach the store.")
                if windows_listens_on(1883):
                    host = next((line.split("=", 1)[1].strip() for line in open(".env", encoding="utf-8")
                                 if line.startswith("LAN_HOST=")), os.environ.get("LAN_HOST", "<LAN_HOST>"))
                    print(f"The broker listens on 1883 too: a Wi-Fi shelf label can use MQTT_BROKER = \"{host}\" (no login).")
            else:
                print("WARNING: nothing on Windows listens on 0.0.0.0:8000, so other devices cannot reach the store.")
                print("Check `python tools/dev.py ps`, that Docker Desktop is running, and allow com.docker.backend in the firewall.")


def windows_listens_on(port):
    """True when a Windows process has the port open on all interfaces, which is how
    Docker Desktop publishes container ports to the network (netstat shows its
    backend on 0.0.0.0:port; the 127.0.0.1 entry next to it is WSL's own relay)."""
    out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True).stdout
    return any(f"0.0.0.0:{port} " in line and "LISTENING" in line for line in out.splitlines())


def down(args):
    compose(args, "down", "--remove-orphans")


def fresh(args):
    compose(args, "down", "--remove-orphans")
    subprocess.run(["docker", "volume", "rm", "-f", "retail-pricing_postgres-software-data"], cwd=ROOT)
    up(args)


def ps(args):
    compose(args, "ps")


def logs(args):
    compose(args, "logs", "-f", *([args.service] if args.service else []), check=False)


def psql(args):
    compose(args, "exec", "postgres", "psql", "-U", "retail", "-d", "retail_pricing", check=False)


def reset(args):
    cmd = [PYTHON, "tools/demo_reset.py"] + (["--run"] if args.run else [])
    subprocess.run(cmd, cwd=ROOT, check=True)


def shopper(args):
    """The shopper agent in a container on the stack's network. With a question it
    answers once and exits; without one it opens the chat."""
    compose(args, "run", "--rm", "--build", "shopper", *args.question, check=False)


def label(args):
    """Write the shelf label's config.py from .env and copy the firmware to the board."""
    import json

    sys.path.insert(0, str(ROOT / "tools"))
    from label_config import render

    env = read_env(ROOT / ".env")
    try:
        text = render(env, target=args.target)
    except ValueError as exc:
        sys.exit(f"label: {exc}")
    cfg = ROOT / "edge" / "esp32-lcd" / "config.py"
    cfg.write_text(text, encoding="utf-8", newline="\n")
    broker = json.loads(text.split("BROKER = ", 1)[1].splitlines()[0])
    print(f"wrote {cfg.relative_to(ROOT)}: the board will follow the {broker['name']} store at {broker['host']}")
    port = (env.get("LABEL_PORT") or "").strip() or find_board()
    if not port:
        sys.exit("label: no board found; plug the ESP32 in or set LABEL_PORT in .env")
    mp = [tool_python("mpremote"), "-m", "mpremote", "connect", port]
    try:
        for name in ("lcd.py", "main.py", "config.py"):
            subprocess.run(mp + ["fs", "cp", str(ROOT / "edge" / "esp32-lcd" / name), ":" + name], check=True,
                           capture_output=True, text=True)
        subprocess.run(mp + ["reset"], check=True, capture_output=True, text=True)
    except FileNotFoundError:
        sys.exit("label: mpremote is missing; pip install mpremote")
    except subprocess.CalledProcessError as exc:
        sys.exit(f"label: copying to the board on {port} failed: {(exc.stderr or exc.stdout).strip()[-300:]}")
    print(f"board on {port}: lcd.py, main.py and config.py copied; board reset")
    if args.watch:
        watch_board(port, args.watch)


def tool_python(module):
    """An interpreter that has `module`: this one, or the repo's .venv (where the
    project's tools are installed), so `python tools/dev.py` works from any shell."""
    import importlib.util

    if importlib.util.find_spec(module):
        return sys.executable
    for candidate in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if candidate.exists():
            probe = subprocess.run([str(candidate), "-c", f"import {module}"], capture_output=True)
            if probe.returncode == 0:
                return str(candidate)
    sys.exit(f"label: {module} is not installed; run: pip install {module} pyserial")


def read_env(path):
    """KEY=value lines of .env (python-dotenv when installed, a plain parser otherwise)."""
    try:
        from dotenv import dotenv_values

        return {k: v for k, v in dotenv_values(path).items() if v is not None}
    except ImportError:
        env = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
        return env


def find_board():
    """The serial port of a USB-UART bridge an ESP32 dev board uses, if one is plugged in."""
    try:
        from serial.tools import list_ports
    except ImportError:
        out = subprocess.run([tool_python("serial"), "-c",
                              "from serial.tools import list_ports; [print(p.device, p.description) for p in list_ports.comports()]"],
                             capture_output=True, text=True).stdout
        for line in out.splitlines():
            if any(k in line.lower() for k in ("cp210", "silicon labs", "ch340", "ch910", "ftdi", "usb serial", "uart")):
                return line.split()[0]
        return None
    for p in list_ports.comports():
        text = f"{p.description} {p.manufacturer or ''} {p.hwid}".lower()
        if any(k in text for k in ("cp210", "silicon labs", "ch340", "ch910", "ftdi", "usb serial", "uart")):
            return p.device
    return None


def watch_board(port, seconds):
    """Print the board's serial log for a while: which Wi-Fi and broker it chose."""
    try:
        import serial
    except ImportError:
        # The log is a convenience; the flash already happened through .venv's mpremote.
        subprocess.run([tool_python("serial"), str(ROOT / "tools" / "dev.py"), "--watch-only", port, str(seconds)])
        return

    print(f"--- serial log, {seconds} s ---")
    # A Windows console may not be UTF-8; the boot ROM's first line is binary noise.
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    end = time.time() + seconds
    with serial.Serial(port, 115200, timeout=0.5) as ser:
        ser.dtr = False
        ser.rts = False
        buf = b""
        while time.time() < end:
            buf += ser.read(2048)
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode("utf-8", "replace").rstrip()
                if text and not text.startswith(("ets ", "rst:", "configsip", "clk_drv", "mode:", "load:", "entry ")) \
                        and "no display for" not in text:
                    print("  " + text)


def check(args):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([".", "tools", "services/dashboard-api"])}
    for script in ("tools/ready.py", "tools/commerce_ready.py"):
        print(f"\n== {script}", flush=True)
        subprocess.run([PYTHON, script], cwd=ROOT, env=env, check=False)


def main():
    if len(sys.argv) > 3 and sys.argv[1] == "--watch-only":
        watch_board(sys.argv[2], int(sys.argv[3]))
        return

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lan", action="store_true", help="expose the stack on the Wi-Fi address in LAN_HOST")
    parser.add_argument("--observe", action="store_true", help="also run Prometheus and Grafana")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("up").set_defaults(fn=up)
    sub.add_parser("down").set_defaults(fn=down)
    sub.add_parser("fresh").set_defaults(fn=fresh)
    sub.add_parser("ps").set_defaults(fn=ps)
    p = sub.add_parser("logs")
    p.add_argument("service", nargs="?")
    p.set_defaults(fn=logs)
    sub.add_parser("psql").set_defaults(fn=psql)
    p = sub.add_parser("reset")
    p.add_argument("--run", action="store_true", help="start a nightly run after the reset")
    p.set_defaults(fn=reset)
    sub.add_parser("check").set_defaults(fn=check)
    p = sub.add_parser("label", help="write the shelf label's config from .env and copy the firmware to the board")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--hosted", dest="target", action="store_const", const="hosted",
                       help="the board follows the hosted store (the booth)")
    which.add_argument("--local", dest="target", action="store_const", const="local",
                       help="the board follows this laptop's broker (development)")
    p.add_argument("--watch", type=int, default=25, metavar="SECONDS", help="show the board's log afterwards (0 = no)")
    p.set_defaults(fn=label)
    p = sub.add_parser("shopper")
    p.add_argument("question", nargs="*", help="ask once and exit; omit for a conversation")
    p.set_defaults(fn=shopper)
    args = parser.parse_args()
    try:
        args.fn(args)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)


if __name__ == "__main__":
    main()
