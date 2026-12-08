#!/usr/bin/env python3
"""Put the demo store back to its baseline from the command line.

Signs in with the bootstrap manager from .env and calls POST /api/demo/reset,
which needs DEMO_MODE=true on the API. Optionally kicks off a nightly run right
after, so the decisions inbox has fresh suggestions for the next visitor.

    python tools/demo_reset.py            # reset only
    python tools/demo_reset.py --run      # reset, then run the nightly agent and wait
"""

import argparse
import sys
import time

import httpx
from dotenv import dotenv_values


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", help="API base URL (default: VITE_API_URL from .env or http://localhost:8000)")
    parser.add_argument("--run", action="store_true", help="start a nightly run after the reset and wait for it")
    args = parser.parse_args()
    env = dotenv_values(".env")
    api = args.api or env.get("VITE_API_URL", "http://localhost:8000")

    with httpx.Client(base_url=api, timeout=60) as client:
        signin = client.post(
            "/api/auth/signin",
            json={
                "login": env.get("SHELFIQ_BOOTSTRAP_EMAIL", "admin@admin.com"),
                "password": env.get("SHELFIQ_BOOTSTRAP_PASSWORD", ""),
                "remember": False,
            },
        )
        if not signin.is_success:
            sys.exit(f"sign-in failed: {signin.status_code} {signin.text[:200]}")
        response = client.post("/api/demo/reset")
        if not response.is_success:
            sys.exit(f"reset failed: {response.status_code} {response.text[:300]}")
        result = response.json()
        print(f"reset at {result['reset_at']}: {result['products']} products restored, "
              f"{len(result['cleared'])} tables cleared, wallets open at ${result['wallet_minor'] / 100:.2f}")
        if not args.run:
            return
        run = client.post("/api/agent/runs").json()
        print("nightly run", run["run_id"], "started")
        while True:
            time.sleep(2)
            detail = client.get(f"/api/agent/runs/{run['run_id']}").json()
            if detail["status"] not in ("queued", "running"):
                break
        print("nightly run", detail["status"])
        for step in detail.get("steps", []):
            print(f"  {step['name']:<17} {step['status']:<9} {step.get('summary', '')}")


if __name__ == "__main__":
    main()
