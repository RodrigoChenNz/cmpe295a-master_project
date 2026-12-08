"""A keyed worker pool for inbound MQTT messages.

The broker hands the bridge one message at a time; handling them in that same
coroutine means a slow database write for one product holds up every other
product's proposal behind it. The pool keeps N workers, each with its own queue,
and routes every message by its topic's trailing identifier (the product or
label id). Messages for one product therefore still run in the order they
arrived, which the proposal -> explanation pairing relies on, while different
products proceed in parallel. A full queue applies back-pressure to the broker
loop instead of growing without bound.
"""

from __future__ import annotations

import asyncio
import logging
import time
import zlib
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)

Handler = Callable[[str, bytes], Awaitable[object]]


class KeyedPool:
    def __init__(self, handler: Handler, workers: int = 8, depth: int = 500):
        self.handler = handler
        self.size = max(1, workers)
        self.maxsize = depth
        self.queues: list[asyncio.Queue] = []
        self.tasks: list[asyncio.Task] = []
        self.handled = 0
        self.failed = 0
        self.busy_seconds = 0.0

    @staticmethod
    def key(topic: str) -> str:
        # retail/proposal/SKU-001 -> SKU-001; retail/label/SHLF-0142/config -> SHLF-0142
        parts = topic.split("/")
        if len(parts) >= 3 and parts[1] == "label":
            return parts[2]
        return parts[-1]

    def start(self) -> None:
        """Create the workers on the running event loop.

        Safe to call again after stop(), and after the loop that ran the previous
        workers has closed (each test, for one): queues bind to the loop that
        first uses them, so a fresh start makes fresh queues as well as tasks.
        """
        if self.tasks and not all(task.done() for task in self.tasks):
            return
        self.queues = [asyncio.Queue(maxsize=self.maxsize) for _ in range(self.size)]
        self.tasks = [asyncio.create_task(self._worker(i), name=f"ingest-{i}") for i in range(self.size)]

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        for task in self.tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.tasks = []

    async def submit(self, topic: str, payload: bytes) -> None:
        if not self.queues:
            raise RuntimeError("KeyedPool.submit() before start()")
        index = zlib.crc32(self.key(topic).encode()) % self.size
        await self.queues[index].put((topic, payload, time.monotonic()))

    @property
    def depth(self) -> int:
        return sum(q.qsize() for q in self.queues)

    async def _worker(self, index: int) -> None:
        queue = self.queues[index]
        while True:
            topic, payload, queued_at = await queue.get()
            started = time.monotonic()
            try:
                await self.handler(topic, payload)
                self.handled += 1
            except Exception:  # noqa: BLE001 - one bad message must not kill the worker
                self.failed += 1
                log.exception("Ingest worker %d failed on %s", index, topic)
            finally:
                self.busy_seconds += time.monotonic() - started
                try:
                    from . import metrics

                    metrics.ingest_wait.observe(started - queued_at)
                    metrics.ingest_handle.observe(time.monotonic() - started)
                except Exception:  # noqa: BLE001 - metrics are best effort
                    pass
                queue.task_done()
