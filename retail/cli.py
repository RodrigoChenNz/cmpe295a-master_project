import argparse
import asyncio
import json


def main():
    p = argparse.ArgumentParser(description="ShelfIQ software workers and forecast experiments")
    sub = p.add_subparsers(dest="command", required=True)
    w = sub.add_parser("worker", help="run one long-lived MQTT worker")
    w.add_argument("role", choices=["simulator", "forecaster", "pricing", "device"])
    f = sub.add_parser("forecast", help="compare forecasting methods on a chronological holdout")
    f.add_argument("--methods", default="mean,seasonal")
    f.add_argument("--seed", type=int, default=42)
    f.add_argument("--output", default="artifacts/evaluation")
    args = p.parse_args()
    if args.command == "worker":
        from .workers import run

        asyncio.run(run(args.role))
        return
    from .forecasting import compare_forecasts

    print(json.dumps(compare_forecasts(args.methods.split(","), args.seed, args.output), indent=2))


if __name__ == "__main__":
    main()
