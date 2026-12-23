"""Event bus: every state change is published as a sequenced message and fanned out to WebSocket clients."""
from __future__ import annotations

import asyncio
import json
from typing import Any


class Hub:
    def __init__(self, max_log: int = 50000):
        self.seq = 0
        self.log: list[dict] = []
        self.subs: set[asyncio.Queue] = set()
        self.max_log = max_log

    def publish(self, experiment_id: str, type_: str, data: Any) -> dict:
        self.seq += 1
        msg = {"seq": self.seq, "type": type_, "experiment_id": experiment_id, "data": data}
        self.log.append(msg)
        if len(self.log) > self.max_log:
            self.log = self.log[-self.max_log:]
        for q in list(self.subs):
            q.put_nowait(msg)
        return msg

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self.subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        self.subs.discard(q)

    def since(self, seq: int, experiment_id: str | None = None) -> list[dict]:
        return [m for m in self.log if m["seq"] > seq and (experiment_id is None or m["experiment_id"] == experiment_id)]
