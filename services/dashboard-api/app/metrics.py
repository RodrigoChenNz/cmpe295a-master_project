"""Prometheus metrics for the API: request latency, the ingest pool, the outbox
and a few business counters. Scraped at GET /metrics; the observability compose
overlay runs Prometheus and Grafana against it."""

from __future__ import annotations

import time

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.requests import Request
from starlette.responses import Response

http_requests = Counter("shelfiq_http_requests_total", "HTTP requests", ["method", "route", "status"])
http_latency = Histogram(
    "shelfiq_http_request_seconds",
    "HTTP request latency",
    ["route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
ingest_wait = Histogram(
    "shelfiq_ingest_queue_wait_seconds", "Time an MQTT message waited for a worker", buckets=(0.001, 0.005, 0.02, 0.1, 0.5, 2, 10)
)
ingest_handle = Histogram(
    "shelfiq_ingest_handle_seconds", "Time a worker spent on one MQTT message", buckets=(0.001, 0.005, 0.02, 0.1, 0.5, 2, 10)
)
ingest_depth = Gauge("shelfiq_ingest_queue_depth", "MQTT messages waiting in the ingest pool")
ingest_workers = Gauge("shelfiq_ingest_workers", "Ingest pool size")
outbox_pending = Gauge("shelfiq_outbox_pending", "Durable MQTT messages not yet delivered")
broker_connected = Gauge("shelfiq_broker_connected", "1 when the MQTT bridge is connected")
cache_hits = Counter("shelfiq_cache_requests_total", "Read cache lookups", ["result"])
orders = Counter("shelfiq_orders_total", "Orders completed", ["channel"])
decisions = Counter("shelfiq_decisions_total", "Owner verdicts on agent decisions", ["kind", "action"])
db_pool_in_use = Gauge("shelfiq_db_pool_in_use", "Database connections checked out")
db_pool_size = Gauge("shelfiq_db_pool_size", "Database connections open")


def route_name(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path or "unmatched"


async def middleware(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)
    started = time.perf_counter()
    status = "500"
    try:
        response = await call_next(request)
        status = str(response.status_code)
        return response
    finally:
        route = route_name(request)
        http_requests.labels(request.method, route, status).inc()
        http_latency.labels(route).observe(time.perf_counter() - started)


async def refresh_gauges() -> None:
    """Called by the scrape endpoint so gauges reflect the moment of the scrape."""
    from . import bus, db

    try:
        broker_connected.set(1 if bus.broker_state().get("connected") else 0)
        pool = getattr(bus, "ingest_pool", None)
        if pool is not None:
            ingest_depth.set(pool.depth)
            ingest_workers.set(pool.size)
        outbox_pending.set(await db.fetchval("SELECT count(*) FROM message_outbox WHERE sent_at IS NULL"))
        pg = db.pool()
        db_pool_size.set(pg.get_size())
        db_pool_in_use.set(pg.get_size() - pg.get_idle_size())
    except Exception:  # noqa: BLE001 - a scrape must never fail because a gauge could not be read
        pass


async def scrape(request: Request) -> Response:
    await refresh_gauges()
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
