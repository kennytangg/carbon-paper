"""
Shared helpers: task identity, spatial tiles, canonical result bytes, consistent hashing, buckets.

task_key() is byte-for-byte the same function as estimation.runner.task_key, so the coordinator's
result store is laid out exactly like ShardedRunner's cache (<key[:2]>/<key>.json holding
{"task": ..., "result": ...}) and ShardedRunner.collect() can read it.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
from typing import Any, Dict, Iterable, List, Sequence, Tuple


def task_key(task: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(task, sort_keys=True, default=str).encode()).hexdigest()


def tile_of(task: Dict[str, Any], deg: float = 0.5) -> str:
    return f"{int(task['lat'] // deg)}:{int(task['lon'] // deg)}"


def scene_of(task: Dict[str, Any]) -> str:
    """Scene-cache key: one sensor's scenes over one spatial tile."""
    return f"{tile_of(task)}|{task.get('sensor', '?')}"


def canonical(result: Any) -> str:
    """The exact bytes a result is hashed and stored as."""
    return json.dumps(result, sort_keys=True, separators=(",", ":"), default=str)


def digest_of(result_json: str) -> str:
    return hashlib.sha256(result_json.encode()).hexdigest()


def _h(s: str) -> int:
    return int(hashlib.md5(s.encode()).hexdigest(), 16)


class Ring:
    """Consistent hashing over string node ids with virtual nodes (Karger et al. 1997)."""

    def __init__(self, nodes: Iterable[str], vnodes: int = 64) -> None:
        self.nodes = sorted(set(nodes))
        self.ring: List[Tuple[int, str]] = sorted((_h(f"{n}#{v}"), n) for n in self.nodes for v in range(vnodes))
        self.keys = [h for h, _ in self.ring]

    def owner(self, key: str) -> str:
        if not self.ring:
            raise LookupError("empty ring")
        return self.ring[bisect.bisect(self.keys, _h(key)) % len(self.ring)][1]


Bucket = Tuple[str, List[str]]  # (bucket name, task keys in submission order)


def build_buckets(tasks: Dict[str, Dict[str, Any]], order: Sequence[str], n_workers: int, split: bool) -> List[Bucket]:
    """Group tasks by spatial tile; optionally split hot tiles into sub-buckets by plot id.

    Same rule as estimation.runner.ShardedRunner.place: target = ceil(n / m) tasks per worker, a tile
    holding more than the target is split into ceil(len / target) sub-buckets by md5(plot_id) mod n_sub,
    and all sensors of one plot stay in one bucket.
    """
    tiles: Dict[str, List[str]] = {}
    for k in order:
        tiles.setdefault(tile_of(tasks[k]), []).append(k)
    target = max(1, math.ceil(len(order) / max(1, n_workers)))
    out: List[Bucket] = []
    for tile, ks in tiles.items():
        n_sub = math.ceil(len(ks) / target) if split else 1
        subs: Dict[int, List[str]] = {}
        for k in ks:
            t = tasks[k]
            sub = _h(str(t.get("plot_id", t["lat"]))) % n_sub
            subs.setdefault(sub, []).append(k)
        for sub in sorted(subs):
            out.append((f"{tile}#{sub}", subs[sub]))
    return out
