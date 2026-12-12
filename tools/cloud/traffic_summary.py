#!/usr/bin/env python3
"""Summarise Caddy's JSON access log from stdin: requests by area and status, the
busiest paths, distinct visitors, and how many requests came from agents' connectors.
Used by `tools/cloud/azure.sh traffic`; works on any Caddy access log in JSON form."""

import json
import sys
from collections import Counter
from datetime import datetime, timezone


def area(path: str) -> str:
    for prefix, name in (
        ("/mcp", "agent connector"), ("/catalog", "pages for agents"), ("/llms.txt", "pages for agents"),
        ("/api/storefront", "storefront API"), ("/ucp", "UCP"), ("/competitors", "competitors"),
        ("/shop", "storefront app"), ("/grafana", "grafana"), ("/api", "console API"), ("/ws", "console live feed"),
        ("/static", "pictures"), ("/assets", "console assets"),
    ):
        if path == prefix or path.startswith(prefix + "/") or path.startswith(prefix + "?"):
            return name
    return "console app" if path in ("/", "/index.html") or "." not in path.rsplit("/", 1)[-1] else "other files"


def main() -> None:
    rows = []
    for line in sys.stdin:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        req = e.get("request", {})
        rows.append((e.get("ts", 0), req.get("method", "?"), req.get("uri", "?").split("?")[0], e.get("status", 0),
                     req.get("remote_ip") or req.get("client_ip", "?"), e.get("duration", 0.0)))
    if not rows:
        print("no requests in the access log yet"); return
    first, last = min(r[0] for r in rows), max(r[0] for r in rows)
    span = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    print(f"{len(rows)} requests, {span(first)} to {span(last)}, {len({r[4] for r in rows})} distinct visitor addresses")
    by_area = Counter(); errors = Counter(); slow = Counter(); n = Counter()
    for _, _, path, status, _, dur in rows:
        a = area(path); by_area[a] += 1; n[a] += 1; slow[a] += dur
        if status >= 400:
            errors[a] += 1
    print()
    print(f"{'area':22} {'requests':>9} {'4xx/5xx':>8} {'avg ms':>7}")
    for a, c in by_area.most_common():
        print(f"{a:22} {c:9} {errors[a]:8} {1000 * slow[a] / n[a]:7.0f}")
    print()
    print("busiest paths:")
    for (method, path), c in Counter((r[1], r[2]) for r in rows).most_common(12):
        print(f"  {c:6}  {method:4} {path}")
    codes = Counter(r[3] for r in rows)
    print()
    print("status codes:", ", ".join(f"{k}: {v}" for k, v in sorted(codes.items())))


if __name__ == "__main__":
    main()
