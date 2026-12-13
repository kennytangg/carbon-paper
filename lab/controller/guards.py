"""
Guards for the public demo: per-IP token buckets, global cooldowns, and helpers that bound input.

Everything here is pure (the clock is passed in), so the tests can drive it without sleeping.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple


class TokenBucket:
    """One bucket per key (a client address). `capacity` requests at once, refilled at `rate` per second.

    The key table is bounded: past `max_keys` the least recently used keys are dropped (a dropped key simply
    starts again with a full bucket, which is the worst an attacker who rotates addresses can get anyway).
    """

    def __init__(self, capacity: float, rate: float, max_keys: int = 20000) -> None:
        if capacity <= 0 or rate <= 0:
            raise ValueError("capacity and rate must be positive")
        self.capacity = float(capacity)
        self.rate = float(rate)
        self.max_keys = max_keys
        self._b: "OrderedDict[str, Tuple[float, float]]" = OrderedDict()

    def take(self, key: str, now: float, cost: float = 1.0) -> Tuple[bool, float]:
        """Spend `cost` tokens. Returns (allowed, seconds until it would be allowed)."""
        tokens, last = self._b.get(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + max(0.0, now - last) * self.rate)
        if tokens >= cost:
            self._b[key] = (tokens - cost, now)
            self._b.move_to_end(key)
            self._prune()
            return True, 0.0
        self._b[key] = (tokens, now)
        self._b.move_to_end(key)
        self._prune()
        return False, (cost - tokens) / self.rate

    def _prune(self) -> None:
        while len(self._b) > self.max_keys:
            self._b.popitem(last=False)

    def __len__(self) -> int:
        return len(self._b)


class Cooldown:
    """At most one action per `period` seconds, for everybody together."""

    def __init__(self, period: float) -> None:
        self.period = float(period)
        self.last: Optional[float] = None

    def remaining(self, now: float) -> float:
        if self.last is None:
            return 0.0
        return max(0.0, self.last + self.period - now)

    def try_mark(self, now: float) -> float:
        """Mark the action if allowed. Returns 0.0 when allowed, else the seconds left to wait."""
        left = self.remaining(now)
        if left > 0:
            return left
        self.last = now
        return 0.0


def bounded_int(value: Any, lo: int, hi: int, default: Optional[int] = None) -> int:
    """Parse an integer and check lo <= v <= hi. Raises ValueError otherwise (bools are not integers)."""
    if value is None:
        if default is None:
            raise ValueError("missing")
        return default
    if isinstance(value, bool):
        raise ValueError("not an integer")
    if isinstance(value, str):
        if not value.strip().lstrip("-").isdigit() or len(value) > 6:
            raise ValueError("not an integer")
        value = int(value)
    if not isinstance(value, int):
        raise ValueError("not an integer")
    if not lo <= value <= hi:
        raise ValueError(f"must be between {lo} and {hi}")
    return value


def one_of(value: Any, allowed, default: Optional[str] = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"must be one of {', '.join(sorted(allowed))}")
    return value


def client_ip(headers: Dict[str, str], peer: Optional[str], trust_proxy: bool) -> str:
    """The address rate limits key on.

    Behind the edge (Caddy) the container is reachable only on 127.0.0.1, and Caddy overwrites X-Real-IP with
    the connection's address, so that header is trustworthy there. Without a trusted proxy the peer is used.
    """
    if trust_proxy:
        real = (headers.get("X-Real-IP") or "").strip()
        if real and len(real) <= 64:
            return real
        xff = (headers.get("X-Forwarded-For") or "").split(",")
        last = xff[-1].strip() if xff else ""
        if last and len(last) <= 64:
            return last
    return peer or "unknown"
