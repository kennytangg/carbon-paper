"""
Map scans: a box drawn on the map becomes one job of the paper's frozen method on the demo cluster.

Grid. Global and aligned: a cell is 0.0009 degrees in latitude and in longitude (about 100 m), cell (i, j) spans
lon [i * 0.0009, (i + 1) * 0.0009) and lat [j * 0.0009, (j + 1) * 0.0009). The model reads a 1 ha circle (radius
56.42 m) at the cell centre. A block is 2 x 2 aligned cells: block (bi, bj) holds cells 2bi..2bi+1 by 2bj..2bj+1.
One task is one block. A box is snapped to whole blocks, so the same box always gives the same tasks and the same
task keys, and the content-addressed result store serves a second scan of it without computing anything.

The task also names the model (a digest of lab/frozen_model) and the embedding year, so results of another model
never answer for this one.

Limits of the public demo: the box lies inside the Indo-Malayan realm (the bias correction mu is calibrated
there) and holds 2 x 2 to 10 x 10 cells; per address one scan every 20 s and 20 an hour; for everybody together
at most 400 freshly computed cells an hour (cells served from the store are free).
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple

from .errors import BadRequest, RateLimited

CELL_DEG = 0.0009
BLOCK_CELLS = 2
BLOCK_DEG = CELL_DEG * BLOCK_CELLS
REALM = (94.0, -11.5, 141.5, 7.5)          # Indo-Malaya: west, south, east, north
MIN_CELLS, MAX_CELLS = 2, 10                # per side
CELL_RADIUS_M = 56.42
_EPS = 1e-9


def model_tag(model_dir: Path) -> str:
    """12 hex characters naming the exported model (line endings normalised, so a checkout on any OS agrees)."""
    h = hashlib.sha256()
    for name in ("booster.txt", "meta.json"):
        p = Path(model_dir) / name
        h.update(p.read_bytes().replace(b"\r\n", b"\n") if p.exists() else b"missing")
    return h.hexdigest()[:12]


def _num(v: Any) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise BadRequest("bbox must be four numbers: [west, south, east, north]", code="bad_bbox")
    f = float(v)
    if not math.isfinite(f):
        raise BadRequest("bbox must be four finite numbers", code="bad_bbox")
    return f


def parse_bbox(raw: Any) -> Tuple[float, float, float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise BadRequest("bbox must be [west, south, east, north]", code="bad_bbox")
    w, s, e, n = (_num(v) for v in raw)
    if not (-180.0 <= w < e <= 180.0 and -90.0 <= s < n <= 90.0):
        raise BadRequest("bbox must be [west, south, east, north] with west < east and south < north", code="bad_bbox")
    return w, s, e, n


def _edges(lo: float, hi: float) -> Tuple[int, int]:
    """Block edge indices for one axis: each side to the nearest block edge, at least one block."""
    a, b = round(lo / BLOCK_DEG), round(hi / BLOCK_DEG)
    if b <= a:
        a = math.floor((lo + hi) / 2 / BLOCK_DEG + _EPS)
        b = a + 1
    return a, b


def snap(w: float, s: float, e: float, n: float) -> Tuple[int, int, int, int]:
    """The box as block edge indices (west, south, east, north)."""
    bw, be = _edges(w, e)
    bs, bn = _edges(s, n)
    return bw, bs, be, bn


def _deg(units: int, per: float) -> float:
    return round(units * per, 6)


@dataclass
class Block:
    id: str
    bi: int
    bj: int
    task: Dict[str, Any]
    key: str
    cells: List[str]

    @property
    def key12(self) -> str:
        return self.key[:12]

    @property
    def bbox(self) -> List[float]:
        return [_deg(self.bi, BLOCK_DEG), _deg(self.bj, BLOCK_DEG), _deg(self.bi + 1, BLOCK_DEG), _deg(self.bj + 1, BLOCK_DEG)]


@dataclass
class Plan:
    bbox: List[float]
    nx: int
    ny: int
    blocks: List[Block]
    cells: List[Dict[str, Any]]

    @property
    def n_cells(self) -> int:
        return self.nx * self.ny

    def area_ha(self) -> float:
        """Area of the box on the sphere (R = 6371.0088 km), in hectares."""
        w, s, e, n = self.bbox
        r = 6371008.8
        a = r * r * math.radians(e - w) * abs(math.sin(math.radians(n)) - math.sin(math.radians(s)))
        return a / 10000.0

    def geometry(self) -> Dict[str, Any]:
        return {"bbox": self.bbox, "nx": self.nx, "ny": self.ny, "cell_deg": CELL_DEG, "cell_radius_m": CELL_RADIUS_M,
                "area_ha": round(self.area_ha(), 2), "n_cells": self.n_cells, "n_blocks": len(self.blocks),
                "blocks": [{"key": b.key12, "id": b.id, "bbox": b.bbox, "cells": b.cells} for b in self.blocks],
                "cells": self.cells}


def plan_scan(bbox: Sequence[float], model: str, year: int) -> Plan:
    """Validate a box and turn it into tasks. Raises BadRequest with code bad_bbox, too_big or outside_realm."""
    from distributed.cluster.common import task_key

    w, s, e, n = parse_bbox(bbox)
    # cheap refusal before any grid work: a box this large cannot snap to 10 cells
    if e - w > (MAX_CELLS + 2) * CELL_DEG or n - s > (MAX_CELLS + 2) * CELL_DEG:
        raise BadRequest(f"too big: at most {MAX_CELLS} x {MAX_CELLS} cells (1 km x 1 km)", code="too_big")
    bw, bs, be, bn = snap(w, s, e, n)
    nx, ny = (be - bw) * BLOCK_CELLS, (bn - bs) * BLOCK_CELLS
    if nx > MAX_CELLS or ny > MAX_CELLS:
        raise BadRequest(f"too big: {nx} x {ny} cells, at most {MAX_CELLS} x {MAX_CELLS} (1 km x 1 km)", code="too_big")
    box = [_deg(bw, BLOCK_DEG), _deg(bs, BLOCK_DEG), _deg(be, BLOCK_DEG), _deg(bn, BLOCK_DEG)]
    rw, rs, re_, rn = REALM
    if box[0] < rw or box[2] > re_ or box[1] < rs or box[3] > rn:
        raise BadRequest("outside the realm: the bias correction is calibrated for Indo-Malaya "
                         "(lon 94 to 141.5, lat -11.5 to 7.5)", code="outside_realm")
    blocks: List[Block] = []
    cells: List[Dict[str, Any]] = []
    for bj in range(bn - 1, bs - 1, -1):                 # north to south, west to east: reading order
        for bi in range(bw, be):
            cell_rows, ids = [], []
            for dj in range(BLOCK_CELLS):
                for di in range(BLOCK_CELLS):
                    i, j = bi * BLOCK_CELLS + di, bj * BLOCK_CELLS + dj
                    cid = f"c{i}_{j}"
                    ids.append(cid)
                    lat, lon = round((2 * j + 1) * CELL_DEG / 2, 6), round((2 * i + 1) * CELL_DEG / 2, 6)
                    cell_rows.append({"id": cid, "lat": lat, "lon": lon})
                    cells.append({"id": cid, "block": f"b{bi}_{bj}",
                                  "bbox": [_deg(i, CELL_DEG), _deg(j, CELL_DEG), _deg(i + 1, CELL_DEG), _deg(j + 1, CELL_DEG)]})
            task = {"plot_id": f"b{bi}_{bj}", "lat": round((2 * bj + 1) * BLOCK_DEG / 2, 6),
                    "lon": round((2 * bi + 1) * BLOCK_DEG / 2, 6), "sensor": "frozen", "model": model, "year": int(year),
                    "cells": cell_rows}
            task = json.loads(json.dumps(task))           # hashed exactly as the coordinator receives it
            blocks.append(Block(f"b{bi}_{bj}", bi, bj, task, task_key(task), ids))
    return Plan(box, nx, ny, blocks, cells)


class ScanLimits:
    """Per address: one scan every `min_gap` seconds and `per_hour` an hour. For everybody together:
    `cells_per_hour` freshly computed cells an hour. The clock is passed in, so tests drive it without sleeping."""

    def __init__(self, min_gap: float = 20.0, per_hour: int = 20, cells_per_hour: int = 400, max_keys: int = 20000) -> None:
        self.min_gap = float(min_gap)
        self.per_hour = int(per_hour)
        self.cells_per_hour = int(cells_per_hour)
        self.max_keys = max_keys
        self._ip: "OrderedDict[str, Deque[float]]" = OrderedDict()
        self._fresh: Deque[Tuple[float, int]] = deque()

    def _times(self, ip: str, now: float) -> Deque[float]:
        q = self._ip.get(ip)
        if q is None:
            q = deque()
            self._ip[ip] = q
        while q and q[0] <= now - 3600.0:
            q.popleft()
        self._ip.move_to_end(ip)
        while len(self._ip) > self.max_keys:
            self._ip.popitem(last=False)
        return q

    def check_address(self, ip: str, now: float) -> None:
        q = self._times(ip, now)
        if q and now - q[-1] < self.min_gap:
            raise RateLimited(f"one scan every {self.min_gap:.0f} s from your address",
                              retry_after_s=round(self.min_gap - (now - q[-1]), 1), code="rate_limited")
        if len(q) >= self.per_hour:
            raise RateLimited(f"at most {self.per_hour} scans an hour from your address",
                              retry_after_s=round(q[0] + 3600.0 - now, 1), code="rate_limited")

    def used(self, now: float) -> int:
        while self._fresh and self._fresh[0][0] <= now - 3600.0:
            self._fresh.popleft()
        return sum(n for _, n in self._fresh)

    def check_budget(self, fresh_cells: int, now: float) -> None:
        if fresh_cells <= 0:
            return
        used = self.used(now)
        if used + fresh_cells <= self.cells_per_hour:
            return
        # wait until enough of the window has expired
        need, wait = used + fresh_cells - self.cells_per_hour, 0.0
        for t, n in self._fresh:
            need -= n
            wait = t + 3600.0 - now
            if need <= 0:
                break
        raise RateLimited(f"the demo computes at most {self.cells_per_hour} new cells an hour for everybody "
                          f"({max(0, self.cells_per_hour - used)} left); boxes scanned before are free",
                          retry_after_s=round(max(1.0, wait), 1), code="budget", cells_left=max(0, self.cells_per_hour - used))

    def record(self, ip: str, fresh_cells: int, now: float) -> None:
        self._times(ip, now).append(now)
        if fresh_cells > 0:
            self._fresh.append((now, int(fresh_cells)))


@dataclass
class ScanRecord:
    job: str
    plan: Plan
    created_at: float
    fresh_blocks: int
    final: Optional[Dict[str, Any]] = None
    last: Optional[Dict[str, Any]] = None
    last_at: float = 0.0
    archived: bool = False

    def summary(self) -> Dict[str, Any]:
        return {"job": self.job, "bbox": self.plan.bbox, "nx": self.plan.nx, "ny": self.plan.ny,
                "n_blocks": len(self.plan.blocks), "n_cells": self.plan.n_cells, "created_at": self.created_at,
                "fresh_blocks": self.fresh_blocks, "state": (self.final or self.last or {}).get("state")}


@dataclass
class Scans:
    """The controller's own record of scan jobs (bounded), so a scan's picture outlives a coordinator rotation."""
    keep: int = 64
    records: "OrderedDict[str, ScanRecord]" = field(default_factory=OrderedDict)

    def add(self, job: str, plan: Plan, fresh_blocks: int, now: Optional[float] = None) -> ScanRecord:
        rec = ScanRecord(job, plan, now or time.time(), fresh_blocks)
        self.records[job] = rec
        while len(self.records) > self.keep:
            self.records.popitem(last=False)
        return rec

    def get(self, job: str) -> Optional[ScanRecord]:
        return self.records.get(job)

    def latest(self) -> Optional[ScanRecord]:
        return next(reversed(self.records.values()), None) if self.records else None

    def keys_for(self, job: Optional[str]) -> Optional[List[str]]:
        rec = self.records.get(job) if job else None
        return [b.key12 for b in rec.plan.blocks] if rec else None
