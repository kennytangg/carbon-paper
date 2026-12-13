"""
One event stream for the browser: events from the coordinator, from each ledger replica and from the
controller itself (actions, auto-heal), merged, numbered and fanned out to bounded subscriber queues.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from typing import Any, AsyncIterator, Dict, List, Optional


NOISY = frozenset({"lease", "done", "commit", "leader", "term"})


class Subscriber:
    __slots__ = ("queue", "ip", "drops", "filter")

    def __init__(self, ip: str, flt: Optional[set], size: int) -> None:
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=size)
        self.ip = ip
        self.drops = 0
        self.filter = flt


class EventHub:
    def __init__(self, keep: int = 800, max_subscribers: int = 150, per_ip: int = 4, queue_size: int = 400) -> None:
        self.seq = 0
        self.buffer: deque = deque(maxlen=keep)
        self.subs: List[Subscriber] = []
        self.max_subscribers = max_subscribers
        self.per_ip = per_ip
        self.queue_size = queue_size
        self.dropped = 0

    # ------------------------------------------------------------------ publish
    def publish(self, src: str, typ: str, keep: bool = True, **data: Any) -> Dict[str, Any]:
        """src: cluster | ledger | lab. Events with keep=False (snapshots) are streamed but not replayed."""
        self.seq += 1
        ev = {**data, "id": self.seq, "t": round(time.time(), 3), "src": src, "type": typ}   # reserved keys win
        if keep:
            self.buffer.append(ev)
        for s in list(self.subs):
            if s.filter is not None and src not in s.filter and typ != "snapshot":
                continue
            try:
                s.queue.put_nowait(ev)
            except asyncio.QueueFull:
                s.drops += 1
                self.dropped += 1
        return ev

    def recent(self, since: int = 0, flt: Optional[set] = None, limit: int = 800) -> List[Dict[str, Any]]:
        out = [e for e in self.buffer if e["id"] > since and (flt is None or e["src"] in flt)]
        return out[-limit:]

    def history(self, flt: Optional[set] = None, notable: int = 150, latest: int = 40) -> List[Dict[str, Any]]:
        """Backlog for a fresh page: the last `notable` events that are not per-task chatter, plus the last `latest`
        events of any kind, in id order. (Leases, results and commits would otherwise push out every kill.)"""
        evs = [e for e in self.buffer if flt is None or e["src"] in flt]
        keep = {e["id"]: e for e in [x for x in evs if x["type"] not in NOISY][-notable:] + evs[-latest:]}
        return [keep[k] for k in sorted(keep)]

    # ------------------------------------------------------------------ subscribe
    def subscribe(self, ip: str, flt: Optional[set] = None) -> Optional[Subscriber]:
        if len(self.subs) >= self.max_subscribers:
            return None
        if sum(1 for s in self.subs if s.ip == ip) >= self.per_ip:
            return None
        s = Subscriber(ip, flt, self.queue_size)
        self.subs.append(s)
        return s

    def unsubscribe(self, s: Subscriber) -> None:
        if s in self.subs:
            self.subs.remove(s)

    def stats(self) -> Dict[str, Any]:
        return {"seq": self.seq, "subscribers": len(self.subs), "buffered": len(self.buffer), "dropped": self.dropped}


def sse_frame(ev: Dict[str, Any]) -> bytes:
    return f"id: {ev['id']}\nevent: {ev['type']}\ndata: {json.dumps(ev, separators=(',', ':'), default=str)}\n\n".encode()


async def read_sse(content) -> AsyncIterator[Dict[str, Any]]:
    """Parse a text/event-stream body (an aiohttp StreamReader) into {event, data, id} dicts."""
    event, data, eid = None, [], None
    while True:
        raw = await content.readline()
        if not raw:
            return
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if data:
                yield {"event": event or "message", "data": "\n".join(data), "id": eid}
            event, data, eid = None, [], None
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
        elif field == "id":
            eid = value
