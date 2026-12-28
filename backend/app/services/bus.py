"""In-process event bus for server-sent events: the clock and the pipeline worker publish, /sim/stream subscribers read.

Publishers run in worker threads, subscribers in the event loop, so the bus is a versioned ring buffer behind a lock
that subscribers read by version; nothing blocks either side. It is per process: /sim/stream also re-reads the clock
from the database every few seconds, so a move made through another API process still reaches every screen.
"""
from __future__ import annotations

import threading
from collections import deque

KEEP = 200


class Bus:
    def __init__(self):
        self._lock = threading.Lock()
        self._events: deque[tuple[int, str, dict]] = deque(maxlen=KEEP)
        self.version = 0

    def publish(self, kind: str, data: dict) -> int:
        with self._lock:
            self.version += 1
            self._events.append((self.version, kind, data))
            return self.version

    def since(self, version: int) -> list[tuple[int, str, dict]]:
        with self._lock:
            return [e for e in self._events if e[0] > version]


bus = Bus()
