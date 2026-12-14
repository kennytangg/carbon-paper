"""
Workloads a worker can execute. A job carries its workload spec; the worker builds it on first use.

  real   calls estimation.backends.pc.extract(task): Microsoft Planetary Computer STAC search + COG window
         reads over HTTP. Runs in a thread pool so heartbeats keep flowing while it blocks.
  trace  sleeps for a duration drawn from an EMPIRICAL distribution measured on real runs (see
         distributed/bench/trace_model.py), with the cold-scene distribution used when the worker's scene
         cache misses. The draw for a task is a deterministic function of (task key, seed), so every policy
         in one trial sees the same task sizes. The result is a deterministic function of the task alone,
         which makes bit-identity across runs, kills and restarts checkable.

  frozen the paper's frozen production method (estimation.frozen_cells) on map cells: one task is a block of
         1 ha cells, {"plot_id": block id, "lat", "lon", "sensor": "frozen", "cells": [{"id", "lat", "lon"}]}.
         The worker computes the model's 149 features for the block in Earth Engine (eleven reductions run
         concurrently) and predicts with the exported model. Results are rounded so equal inputs give equal
         bytes, which keeps the store's digest check meaningful.

Trace spec: {"kind": "trace", "seed": int, "scale": float, "model": {sensor: {"warm": [sorted seconds],
"cold": [sorted seconds]}}, "fail_rate": float (optional transient failure probability, default 0)}.
Frozen spec: {"kind": "frozen", "model_dir": path of the exported model, "year": embedding year (optional)}.
"""

from __future__ import annotations

import asyncio
import hashlib
import random
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple


class SceneCache:
    """LRU of scene keys (tile|sensor) a worker has recently opened."""

    def __init__(self, capacity: int = 32) -> None:
        self.capacity = capacity
        self._d: "OrderedDict[str, None]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def touch(self, scene: str) -> bool:
        hit = scene in self._d
        if hit:
            self._d.move_to_end(scene)
            self.hits += 1
        else:
            self.misses += 1
            self._d[scene] = None
            if self.capacity > 0 and len(self._d) > self.capacity:
                self._d.popitem(last=False)
        return hit


def _unit(*parts: Any) -> float:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2.0 ** 64


def quantile(sorted_samples: List[float], u: float) -> float:
    """Inverse empirical CDF (type-1 quantile) of sorted samples at u in [0, 1)."""
    n = len(sorted_samples)
    return sorted_samples[min(n - 1, int(u * n))]


class TraceWorkload:
    kind = "trace"

    def __init__(self, spec: Dict[str, Any]) -> None:
        self.seed = int(spec.get("seed", 0))
        self.scale = float(spec.get("scale", 1.0))
        self.fail_rate = float(spec.get("fail_rate", 0.0))
        self.model: Dict[str, Dict[str, List[float]]] = spec["model"]
        pooled_w = sorted(x for m in self.model.values() for x in m.get("warm", []))
        pooled_c = sorted(x for m in self.model.values() for x in m.get("cold", []))
        self._pooled = {"warm": pooled_w, "cold": pooled_c or pooled_w}

    def duration(self, key: str, sensor: str, hit: bool) -> float:
        m = self.model.get(sensor) or self._pooled
        dist = m["warm"] if hit else (m.get("cold") or m["warm"])
        u = _unit("dur", self.seed, key)  # same quantile for warm and cold: the task's size is fixed
        return quantile(dist, u) * self.scale

    @staticmethod
    def result(task: Dict[str, Any], key: str) -> Dict[str, Any]:
        h = hashlib.sha256(("result|" + key).encode()).hexdigest()
        return {"plot_id": task.get("plot_id"), "sensor": task.get("sensor"), "trace_value": int(h[:13], 16) / 16 ** 13,
                "trace_tag": h[13:29]}

    async def run(self, task: Dict[str, Any], key: str, hit: bool, attempt: int) -> Tuple[Dict[str, Any], float]:
        d = self.duration(key, str(task.get("sensor")), hit)
        await asyncio.sleep(d)
        if self.fail_rate and _unit("fail", self.seed, key, attempt) < self.fail_rate:
            raise ConnectionError("trace: injected transient failure")
        return self.result(task, key), d


class RealWorkload:
    kind = "real"

    def __init__(self, spec: Dict[str, Any], pool) -> None:
        from estimation.backends.pc import extract  # heavy imports only when a real job arrives
        self._extract = extract
        self._pool = pool

    async def run(self, task: Dict[str, Any], key: str, hit: bool, attempt: int) -> Tuple[Dict[str, Any], float]:
        loop = asyncio.get_running_loop()
        out = await loop.run_in_executor(self._pool, self._extract, task)
        return out, 0.0


_FROZEN_MODELS: Dict[str, Any] = {}


class FrozenWorkload:
    kind = "frozen"

    def __init__(self, spec: Dict[str, Any], pool) -> None:
        # Nothing heavy here: this runs on the worker's event loop, and importing pandas, lightgbm and
        # earthengine there would stall the heartbeats long enough for the coordinator to void the lease.
        self.model_dir = str(spec["model_dir"])
        self.year = int(spec.get("year", 2024))
        self._pool = pool

    def _model(self):
        from estimation.frozen_cells import FrozenModel
        if self.model_dir not in _FROZEN_MODELS:
            _FROZEN_MODELS[self.model_dir] = FrozenModel.load(self.model_dir)
        return _FROZEN_MODELS[self.model_dir]

    def _compute(self, task: Dict[str, Any]) -> Dict[str, Any]:
        from estimation.frozen_cells import cell_features
        P = self._model().predict(cell_features(task["cells"], year=self.year))
        cells = []
        for r in P.itertuples(index=False):
            row = {}
            for k, v in r._asdict().items():
                if isinstance(v, float):
                    row[k] = None if v != v else round(float(v), 2)
                elif hasattr(v, "item"):
                    row[k] = v.item()
                else:
                    row[k] = v
            cells.append(row)
        return {"block": task.get("plot_id"), "year": self.year, "cells": cells}

    async def run(self, task: Dict[str, Any], key: str, hit: bool, attempt: int) -> Tuple[Dict[str, Any], float]:
        import time
        loop = asyncio.get_running_loop()
        t0 = time.monotonic()
        out = await loop.run_in_executor(self._pool, self._compute, task)
        return out, time.monotonic() - t0


def build(spec: Dict[str, Any], pool=None):
    kind = spec.get("kind")
    if kind == "trace":
        return TraceWorkload(spec)
    if kind == "real":
        return RealWorkload(spec, pool)
    if kind == "frozen":
        return FrozenWorkload(spec, pool)
    raise ValueError(f"unknown workload kind {kind!r}")
