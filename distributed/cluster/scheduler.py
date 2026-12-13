"""
Scheduling policies. A scheduler owns the queues of PENDING tasks of one job (leased, done and failed
tasks are tracked by the coordinator, not here). Queue contents are soft state: after a coordinator
restart they are rebuilt from the log by re-placing every pending task with the policy's own rule.

  tile      static. Whole spatial tiles (never split) placed on workers by consistent hashing.
  ring      static. Hot tiles split into sub-buckets (ShardedRunner rule), buckets placed by consistent hashing.
  lpt       static. Same buckets, Graham's longest-processing-time rule: largest expected bucket cost first,
            onto the worker with the least expected cost so far.
  queue     dynamic. One shared FIFO in submission order; any worker pulls the head.
  affinity  dynamic. Home queues as in `ring` (scene locality); a worker whose home queue is empty steals from
            the most loaded other queue, from its tail, either half of its tasks (`steal=half`) or one bucket
            (`steal=bucket`; a lone bucket is split in half).

Worker death (detected by the coordinator's heartbeat failure detector) is handled the same way by every
static policy: the dead worker's queue is orphaned and each of its buckets is re-placed over the LIVE workers
with the policy's own rule (consistent hashing over the surviving ring for tile/ring/affinity, LPT onto the
least loaded survivor for lpt). Tasks whose lease expired go back through the same rule when their holder is
dead, or to the front of the holder's own queue when it is alive. Workers that join after the job started get
no static work (they only receive re-placed orphans); under queue and affinity they start pulling or stealing
at once.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .common import Ring, build_buckets

POLICIES = ("tile", "ring", "lpt", "queue", "affinity")
STATIC = ("tile", "ring", "lpt")


class Queue:
    """A deque of buckets; each bucket is [name, deque(keys)]."""

    def __init__(self) -> None:
        self.buckets: Deque[List[Any]] = deque()
        self.n = 0
        self.cost = 0.0

    def __len__(self) -> int:
        return self.n

    def push_back(self, name: str, keys: Iterable[str], cost: Callable[[str], float]) -> None:
        ks = deque(keys)
        if not ks:
            return
        self.buckets.append([name, ks])
        self.n += len(ks)
        self.cost += sum(cost(k) for k in ks)

    def push_front(self, name: str, keys: Iterable[str], cost: Callable[[str], float]) -> None:
        ks = deque(keys)
        if not ks:
            return
        self.buckets.appendleft([name, ks])
        self.n += len(ks)
        self.cost += sum(cost(k) for k in ks)

    def pop_front(self, cost: Callable[[str], float]) -> Optional[str]:
        while self.buckets and not self.buckets[0][1]:
            self.buckets.popleft()
        if not self.buckets:
            return None
        k = self.buckets[0][1].popleft()
        if not self.buckets[0][1]:
            self.buckets.popleft()
        self.n -= 1
        self.cost -= cost(k)
        return k

    def take_back(self, n_tasks: int, cost: Callable[[str], float]) -> List[Tuple[str, List[str]]]:
        """Remove about n_tasks from the tail, whole buckets first, splitting the last one if needed."""
        out: List[Tuple[str, List[str]]] = []
        need = n_tasks
        while need > 0 and self.buckets:
            name, ks = self.buckets[-1]
            if len(ks) <= need:
                self.buckets.pop()
                taken = list(ks)
            else:
                taken = [ks.pop() for _ in range(need)][::-1]
                name = name + "/s"
            need -= len(taken)
            self.n -= len(taken)
            self.cost -= sum(cost(k) for k in taken)
            out.append((name, taken))
        return out[::-1]

    def drain(self) -> List[Tuple[str, List[str]]]:
        out = [(name, list(ks)) for name, ks in self.buckets if ks]
        self.buckets.clear()
        self.n = 0
        self.cost = 0.0
        return out


class Scheduler:
    def __init__(self, policy: str, tasks: Dict[str, Dict[str, Any]], order: Sequence[str], workers: Sequence[str],
                 cost: Optional[Callable[[str], float]] = None, steal: str = "half",
                 include: Optional[Set[str]] = None) -> None:
        if policy not in POLICIES:
            raise ValueError(f"unknown policy {policy}; choose from {POLICIES}")
        if steal not in ("half", "bucket"):
            raise ValueError("steal must be half|bucket")
        self.policy = policy
        self.steal_mode = steal
        self.tasks = tasks
        self.cost = cost or (lambda k: 1.0)
        self.live: List[str] = sorted(set(workers))
        self.queues: Dict[str, Queue] = {w: Queue() for w in self.live}
        self.shared = Queue()
        self.steal_events = 0
        self.stolen_tasks = 0
        self.replaced_buckets = 0
        self._ring: Optional[Ring] = Ring(self.live) if self.live else None
        self.initial_workers = list(self.live)
        self.bucket_of: Dict[str, str] = {}
        self._place_initial(order, include)

    # ---------------------------------------------------------------- placement
    def _place_initial(self, order: Sequence[str], include: Optional[Set[str]]) -> None:
        """Bucket structure is computed over every task of the job; only `include` (pending) tasks are queued.

        After a coordinator restart this rebuilds the same buckets as the original placement, so a requeued
        task still hashes to its own bucket's owner.
        """
        keep = (lambda k: True) if include is None else (lambda k: k in include)
        if self.policy == "queue":
            self.shared.push_back("fifo", [k for k in order if keep(k)], self.cost)
            return
        buckets = build_buckets(self.tasks, order, max(1, len(self.live)), split=self.policy != "tile")
        for name, ks in buckets:
            for k in ks:
                self.bucket_of[k] = name
        buckets = [(name, [k for k in ks if keep(k)]) for name, ks in buckets]
        buckets = [(name, ks) for name, ks in buckets if ks]
        if not self.live:  # nobody to place on yet: park whole buckets until a worker joins
            for name, ks in buckets:
                self.shared.push_back(name, ks, self.cost)
            return
        if self.policy == "lpt":
            for name, ks in sorted(buckets, key=lambda b: (-sum(self.cost(k) for k in b[1]), b[0])):
                w = min(self.live, key=lambda i: (self.queues[i].cost, i))
                self.queues[w].push_back(name, ks, self.cost)
        else:
            for name, ks in buckets:
                self.queues[self._ring.owner(name)].push_back(name, ks, self.cost)

    def _replace(self, name: str, keys: List[str], front: bool = False) -> None:
        """Place an orphaned bucket over the live workers with the policy's own rule."""
        if self.policy == "queue" or not self.live:
            (self.shared.push_front if front else self.shared.push_back)(name, keys, self.cost)
            return
        if self.policy == "lpt":
            w = min(self.live, key=lambda i: (self.queues[i].cost, i))
        else:
            w = self._ring.owner(name.split("/")[0])
        (self.queues[w].push_front if front else self.queues[w].push_back)(name, keys, self.cost)
        self.replaced_buckets += 1

    # ---------------------------------------------------------------- membership
    def worker_joined(self, wid: str) -> None:
        if wid in self.live:
            return
        self.live = sorted(self.live + [wid])
        self.queues.setdefault(wid, Queue())
        self._ring = Ring(self.live)
        if self.policy != "queue" and len(self.shared):
            for name, ks in self.shared.drain():  # work parked while nobody was alive
                self._replace(name, ks)

    def worker_left(self, wid: str) -> int:
        """Re-place a dead worker's queue over the survivors. Returns the number of tasks moved."""
        if wid not in self.live:
            return 0
        self.live = [w for w in self.live if w != wid]
        self._ring = Ring(self.live) if self.live else None
        q = self.queues.pop(wid, None)
        if q is None:
            return 0
        moved = q.drain()
        for name, ks in moved:
            self._replace(name, ks)
        return sum(len(ks) for _, ks in moved)

    # ---------------------------------------------------------------- task flow
    def requeue(self, key: str, holder: Optional[str]) -> None:
        """A leased task came back (lease expired or attempt failed)."""
        if self.policy == "queue":
            self.shared.push_front("requeue", [key], self.cost)
        elif holder is not None and holder in self.queues and holder in self.live:
            self.queues[holder].push_front("requeue", [key], self.cost)
        else:
            self._replace(self.bucket_of.get(key, "requeue"), [key], front=True)

    def requeue_elsewhere(self, key: str, failed_on: str) -> None:
        """A failed attempt goes to a different live worker when there is one.

        A retry on the same process can fail again at once (the real backend's GDAL/HTTP layer caches the failed
        read per process), so static and affinity placement send it to the failing worker's successor on the
        surviving ring (tile, ring, affinity) or to the least loaded other worker (lpt).
        """
        others = [w for w in self.live if w != failed_on]
        if self.policy == "queue" or not others:
            self.requeue(key, failed_on)
            return
        if self.policy == "lpt":
            w = min(others, key=lambda i: (self.queues[i].cost, i))
        else:
            w = Ring(others).owner(self.bucket_of.get(key, "requeue"))
        self.queues[w].push_front("retry", [key], self.cost)

    def take(self, wid: str, n: int = 1) -> List[str]:
        out: List[str] = []
        if self.policy == "queue":
            while len(out) < n:
                k = self.shared.pop_front(self.cost)
                if k is None:
                    break
                out.append(k)
            return out
        q = self.queues.get(wid)
        if q is None:
            return out
        while len(out) < n:
            k = q.pop_front(self.cost)
            if k is None:
                if self.policy == "affinity" and self._steal(wid):
                    continue
                break
            out.append(k)
        return out

    def _steal(self, thief: str) -> bool:
        victims = [(q.cost, len(q), w) for w, q in self.queues.items() if w != thief and len(q) > 0]
        if not victims:
            return False
        _, n, victim = max(victims)
        vq = self.queues[victim]
        if self.steal_mode == "bucket":
            if len(vq.buckets) >= 2:
                moved = vq.take_back(len(vq.buckets[-1][1]), self.cost)
            else:
                moved = vq.take_back(max(1, n // 2), self.cost)
        else:
            moved = vq.take_back(max(1, n // 2), self.cost)
        for name, ks in moved:
            self.queues[thief].push_back(name, ks, self.cost)
        self.steal_events += 1
        self.stolen_tasks += sum(len(ks) for _, ks in moved)
        return True

    # ---------------------------------------------------------------- views
    def pending(self) -> int:
        return len(self.shared) + sum(len(q) for q in self.queues.values())

    def queue_lengths(self) -> Dict[str, int]:
        if self.policy == "queue":
            return {"shared": len(self.shared)}
        out = {w: len(q) for w, q in self.queues.items()}
        if len(self.shared):
            out["parked"] = len(self.shared)
        return out
