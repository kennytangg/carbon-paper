"""
Raft consensus (Ongaro and Ousterhout, USENIX ATC 2014), written for the blind ledger.

Implemented
  * leader election with randomized election timeouts (one vote per term, persisted before reply;
    vote only for candidates whose log is at least as up to date, section 5.4.1)
  * AppendEntries with the log-matching consistency check on (prevLogIndex, prevLogTerm),
    conflict truncation, and the conflict-term hint for fast nextIndex backoff
  * commit by majority; only entries of the leader's current term are committed by counting
    replicas (section 5.4.2); a no-op is appended when a leader takes office
  * in-order apply to a deterministic state machine
  * currentTerm, votedFor and the log persisted with fsync before the node answers an RPC
    that depends on them, and recovery from disk on restart
  * client redirection: non-leaders raise NotLeader carrying the leader they know of
  * CheckQuorum: a leader that has not heard from a majority within one maximum election timeout
    steps down, so a minority side answers "no leader" instead of accepting writes it cannot commit
  * group commit: the leader batches whatever arrived during the previous fsync into one write

Not implemented (by design for this project): snapshots / log compaction, membership changes,
pre-vote, leader leases / linearizable reads. Reads served by a replica are its applied state.

Concurrency model: everything runs on one asyncio loop. Disk writes run on a single worker
thread (storage.LogStore) so they are ordered. Every handler that can change the term, the vote
or the log (RequestVote, AppendEntries, starting an election, the leader's flush) holds
self._log_lock across its disk writes, so no vote can be granted on a log that an in-flight
AppendEntries is about to change.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .storage import LogStore

log = logging.getLogger("raft")

FOLLOWER, CANDIDATE, LEADER = "follower", "candidate", "leader"


class NotLeader(Exception):
    def __init__(self, leader_id: Optional[str]) -> None:
        super().__init__(f"not leader (leader={leader_id})")
        self.leader_id = leader_id


class LostLeadership(Exception):
    """Leadership was lost before the entry was applied. The outcome is unknown; retry with the same nonce."""


class SafetyViolation(Exception):
    pass


@dataclass
class Timing:
    heartbeat_ms: int = 50
    election_min_ms: int = 300
    election_max_ms: int = 600
    rpc_timeout_ms: int = 250
    max_batch: int = 256
    check_quorum: bool = True

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Timing":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class Entry:
    __slots__ = ("term", "data")

    def __init__(self, term: int, data: Dict[str, Any]) -> None:
        self.term = term
        self.data = data


Transport = Callable[[str, str, Dict[str, Any], int], Awaitable[Dict[str, Any]]]


class RaftNode:
    def __init__(self, node_id: str, node_ids: List[str], store: LogStore,
                 apply_fn: Callable[[int, int, Dict[str, Any]], Dict[str, Any]],
                 transport: Transport, timing: Timing,
                 on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
                 rng: Optional[random.Random] = None) -> None:
        self.id = node_id
        self.peers = [p for p in node_ids if p != node_id]
        self.n = len(self.peers) + 1
        self.majority = self.n // 2 + 1
        self.store = store
        self.apply_fn = apply_fn
        self.transport = transport
        self.t = timing
        self.on_event = on_event or (lambda ev: None)
        self.rng = rng or random.Random()

        term, voted, entries = store.load()
        self.current_term: int = term
        self.voted_for: Optional[str] = voted
        self.log: List[Entry] = [Entry(0, {"type": "sentinel"})] + [Entry(t, d) for t, d in entries]
        self.persisted_index = len(self.log) - 1
        self.commit_index = 0
        self.last_applied = 0
        self.role = FOLLOWER
        self.leader_id: Optional[str] = None
        self.role_since = time.time()
        # wall clock of the last AppendEntries this node accepted (follower) or got answered (leader)
        self.last_heartbeat: Optional[float] = None
        self.next_index: Dict[str, int] = {}
        self.match_index: Dict[str, int] = {}
        self.last_ack: Dict[str, float] = {}             # monotonic send time of the last answered RPC
        self.waiters: Dict[int, Tuple[asyncio.Future, int]] = {}
        self.history: List[Tuple[int, str, float]] = []  # (term, role, wall time) of role changes
        self.stats = {"elections_started": 0, "votes_granted": 0, "append_rpcs": 0, "append_failures": 0,
                      "entries_appended_as_follower": 0, "truncations": 0, "safety_violations": 0}

        self._log_lock = asyncio.Lock()
        self._commit_event = asyncio.Event()
        self._flush_event = asyncio.Event()
        self._repl_events: Dict[str, asyncio.Event] = {p: asyncio.Event() for p in self.peers}
        self._tasks: List[asyncio.Task] = []
        self._term_tasks: List[asyncio.Task] = []
        self._deadline = 0.0
        self._leader_since_mono = 0.0
        self._running = False

    # Helpers ------------------------------------------------------------------------------------

    def last_index(self) -> int:
        return len(self.log) - 1

    def _emit(self, ev: Dict[str, Any]) -> None:
        ev.setdefault("node", self.id)
        ev.setdefault("ts", time.time())
        try:
            self.on_event(ev)
        except Exception:  # an event sink must never break consensus
            log.exception("event sink failed")

    def _set_role(self, role: str) -> None:
        if role != self.role:
            self.role = role
            self.role_since = time.time()
            self.history.append((self.current_term, role, self.role_since))
            self._emit({"type": "role", "role": role, "term": self.current_term, "leader": self.leader_id})

    def _set_leader(self, leader: Optional[str]) -> None:
        if leader != self.leader_id:
            self.leader_id = leader
            self._emit({"type": "leader", "leader": leader, "term": self.current_term})

    def _reset_election_timer(self) -> None:
        self._deadline = time.monotonic() + self.rng.uniform(self.t.election_min_ms, self.t.election_max_ms) / 1000

    async def _persist_meta(self) -> None:
        # Values are captured now and written in submission order by the single disk thread.
        await self.store.save_meta(self.current_term, self.voted_for)

    # Lifecycle ----------------------------------------------------------------------------------

    async def start(self) -> None:
        self._running = True
        self._reset_election_timer()
        self._tasks = [asyncio.create_task(self._ticker(), name=f"{self.id}-ticker"),
                       asyncio.create_task(self._apply_loop(), name=f"{self.id}-apply"),
                       asyncio.create_task(self._flush_loop(), name=f"{self.id}-flush")]

    async def stop(self) -> None:
        self._running = False
        tasks = self._tasks + self._term_tasks
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._fail_waiters()
        self.store.close()

    def _fail_waiters(self) -> None:
        for fut, _ in self.waiters.values():
            if not fut.done():
                fut.set_exception(LostLeadership())
                fut.exception()  # mark retrieved
        self.waiters.clear()

    # Timer --------------------------------------------------------------------------------------

    async def _ticker(self) -> None:
        while self._running:
            now = time.monotonic()
            if self.role == LEADER:
                if self.t.check_quorum and self.n > 1:
                    window = self.t.election_max_ms / 1000
                    fresh = 1 + sum(1 for p in self.peers if now - self.last_ack.get(p, 0.0) <= window)
                    if fresh < self.majority and now - self._leader_since_mono > window:
                        log.warning("%s: lost contact with a majority, stepping down (term %d)", self.id, self.current_term)
                        self._step_down(self.current_term)
                await asyncio.sleep(self.t.heartbeat_ms / 1000)
                continue
            deadline = self._deadline
            if now >= deadline:
                await self._start_election(deadline)
                continue
            await asyncio.sleep(max(0.0, self._deadline - now))

    # Elections ----------------------------------------------------------------------------------

    async def _start_election(self, deadline: float) -> None:
        async with self._log_lock:
            # A heartbeat or a granted vote that arrived while we waited for the lock moved the deadline.
            if self.role == LEADER or not self._running or self._deadline != deadline:
                return
            self._reset_election_timer()
            self.current_term += 1
            self.voted_for = self.id
            self._set_leader(None)
            self._set_role(CANDIDATE)
            self.stats["elections_started"] += 1
            term = self.current_term
            await self._persist_meta()
            last = self.last_index()
            req = {"term": term, "candidate": self.id, "last_log_index": last, "last_log_term": self.log[last].term}
        if self.role != CANDIDATE or self.current_term != term:
            return
        if self.majority <= 1:
            self._become_leader()
            return
        self._term_tasks = [t for t in self._term_tasks if not t.done()]
        self._term_tasks.append(asyncio.create_task(self._collect_votes(term, req), name=f"{self.id}-votes-{term}"))

    async def _collect_votes(self, term: int, req: Dict[str, Any]) -> None:
        votes = {self.id}

        async def ask(p: str):
            try:
                return p, await self.transport(p, "vote", req, self.t.rpc_timeout_ms)
            except Exception:
                return p, None

        for fut in asyncio.as_completed([ask(p) for p in self.peers]):
            p, resp = await fut
            if resp is None:
                continue
            if resp["term"] > self.current_term:
                self._step_down(resp["term"])
                await self._persist_meta()
                return
            if self.role != CANDIDATE or self.current_term != term:
                return
            if resp.get("granted"):
                votes.add(p)
                if len(votes) >= self.majority:
                    self._become_leader()
                    return

    def _step_down(self, term: int, leader: Optional[str] = None) -> bool:
        """Adopt `term` (if newer) and become follower. Returns True if the term changed."""
        changed = term > self.current_term
        if changed:
            self.current_term = term
            self.voted_for = None
        was = self.role
        if was != FOLLOWER:
            if was == LEADER:
                self._end_leadership()
            self._set_role(FOLLOWER)
            self._reset_election_timer()
        if leader is not None:
            self._set_leader(leader)
        elif changed:
            self._set_leader(None)
        return changed

    def _become_leader(self) -> None:
        self._set_leader(self.id)
        self._set_role(LEADER)
        self._leader_since_mono = time.monotonic()
        nxt = self.last_index() + 1
        for p in self.peers:
            self.next_index[p] = nxt
            self.match_index[p] = 0
            self.last_ack[p] = 0.0
        term = self.current_term
        self._append_local({"type": "noop", "leader": self.id})
        self._term_tasks = [t for t in self._term_tasks if not t.done()]
        for p in self.peers:
            self._term_tasks.append(asyncio.create_task(self._replicator(p, term), name=f"{self.id}-repl-{p}-{term}"))
        log.info("%s: leader for term %d (last index %d)", self.id, term, self.last_index())

    def _end_leadership(self) -> None:
        for t in self._term_tasks:
            if t is not asyncio.current_task():
                t.cancel()
        self._term_tasks = []
        self._fail_waiters()

    async def on_vote(self, req: Dict[str, Any]) -> Dict[str, Any]:
        async with self._log_lock:
            term = int(req["term"])
            changed = False
            if term > self.current_term:
                self._step_down(term)
                changed = True
            granted = False
            if term == self.current_term and self.voted_for in (None, req["candidate"]):
                last = self.last_index()
                if (int(req["last_log_term"]), int(req["last_log_index"])) >= (self.log[last].term, last):
                    self.voted_for = req["candidate"]
                    granted = True
                    changed = True
                    self.stats["votes_granted"] += 1
                    self._reset_election_timer()
            if changed:
                await self._persist_meta()
            return {"term": self.current_term, "granted": granted}

    # Log replication: leader side -----------------------------------------------------------------

    def _append_local(self, data: Dict[str, Any]) -> int:
        self.log.append(Entry(self.current_term, data))
        self._flush_event.set()
        for ev in self._repl_events.values():
            ev.set()
        return self.last_index()

    async def _flush_pending(self) -> None:
        """Persist entries that exist only in memory (leader appends). Caller holds _log_lock."""
        while self.persisted_index < self.last_index():
            start, end = self.persisted_index + 1, self.last_index()
            await self.store.append([(i, self.log[i].term, self.log[i].data) for i in range(start, end + 1)])
            self.persisted_index = end

    async def _flush_loop(self) -> None:
        while self._running:
            await self._flush_event.wait()
            self._flush_event.clear()
            async with self._log_lock:
                await self._flush_pending()
            self._advance_commit()

    async def _wait_event(self, ev: asyncio.Event, timeout: float) -> None:
        if ev.is_set():
            return
        try:
            await asyncio.wait_for(ev.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    async def _replicator(self, peer: str, term: int) -> None:
        ev = self._repl_events[peer]
        while self._running and self.role == LEADER and self.current_term == term:
            ev.clear()
            ni = self.next_index[peer]
            prev = ni - 1
            hi = min(self.last_index(), prev + self.t.max_batch)
            req = {"term": term, "leader": self.id, "prev_index": prev, "prev_term": self.log[prev].term,
                   "entries": [[self.log[i].term, self.log[i].data] for i in range(ni, hi + 1)],
                   "commit": self.commit_index}
            sent = time.monotonic()
            self.stats["append_rpcs"] += 1
            try:
                resp = await self.transport(peer, "append", req, self.t.rpc_timeout_ms)
            except Exception:
                resp = None
            if self.role != LEADER or self.current_term != term:
                return
            if resp is None:
                self.stats["append_failures"] += 1
                await asyncio.sleep(self.t.heartbeat_ms / 1000)
                continue
            if resp["term"] > self.current_term:
                self._step_down(resp["term"])
                await self._persist_meta()
                return
            self.last_ack[peer] = sent
            self.last_heartbeat = time.time()   # leader: last time a follower answered AppendEntries
            if resp.get("success"):
                m = int(resp["match_index"])
                self.next_index[peer] = m + 1
                if m > self.match_index[peer]:
                    self.match_index[peer] = m
                    self._advance_commit()
                if self.next_index[peer] <= self.last_index():
                    continue
                await self._wait_event(ev, self.t.heartbeat_ms / 1000)
            else:
                ct, ci = resp.get("conflict_term"), int(resp.get("conflict_index") or 1)
                nxt = ci
                if ct is not None:
                    j = min(prev, self.last_index())
                    while j > 0 and self.log[j].term > ct:
                        j -= 1
                    if j > 0 and self.log[j].term == ct:
                        nxt = j + 1
                self.next_index[peer] = max(1, min(nxt, self.last_index() + 1))

    def _advance_commit(self) -> None:
        if self.role != LEADER:
            return
        acked = sorted([self.persisted_index] + [self.match_index[p] for p in self.peers], reverse=True)
        n = acked[self.majority - 1]
        if n > self.commit_index and self.log[n].term == self.current_term:
            self.commit_index = n
            self._commit_event.set()

    async def submit(self, data: Dict[str, Any], timeout: float) -> Tuple[int, Dict[str, Any]]:
        """Append `data` as leader and wait until it is applied. Raises NotLeader, LostLeadership,
        or asyncio.TimeoutError (outcome unknown)."""
        if self.role != LEADER:
            raise NotLeader(self.leader_id)
        term = self.current_term
        idx = self._append_local(data)
        fut = asyncio.get_running_loop().create_future()
        self.waiters[idx] = (fut, term)
        return idx, await asyncio.wait_for(asyncio.shield(fut), timeout)

    # Log replication: follower side ----------------------------------------------------------------

    async def on_append(self, req: Dict[str, Any]) -> Dict[str, Any]:
        term = int(req["term"])
        if term < self.current_term:
            return {"term": self.current_term, "success": False}
        async with self._log_lock:
            changed = False
            if term > self.current_term or self.role != FOLLOWER:
                changed = self._step_down(term, leader=req["leader"])
            if term != self.current_term:
                return {"term": self.current_term, "success": False}
            self._set_leader(req["leader"])
            self._reset_election_timer()
            self.last_heartbeat = time.time()
            if changed:
                await self._persist_meta()
            await self._flush_pending()  # a deposed leader may still hold unpersisted entries
            prev, prev_term = int(req["prev_index"]), int(req["prev_term"])
            if prev > self.last_index():
                return {"term": self.current_term, "success": False, "conflict_index": self.last_index() + 1,
                        "conflict_term": None}
            if self.log[prev].term != prev_term:
                ct = self.log[prev].term
                ci = prev
                while ci > 1 and self.log[ci - 1].term == ct:
                    ci -= 1
                return {"term": self.current_term, "success": False, "conflict_index": ci, "conflict_term": ct}
            entries = req["entries"]
            k = 0
            while k < len(entries):
                i = prev + 1 + k
                if i > self.last_index() or self.log[i].term != int(entries[k][0]):
                    break
                k += 1
            if k < len(entries):
                first = prev + 1 + k
                if first <= self.last_index():
                    if first <= self.commit_index:
                        self.stats["safety_violations"] += 1
                        raise SafetyViolation(f"{self.id}: asked to truncate committed index {first}")
                    await self.store.truncate_from(first)
                    del self.log[first:]
                    self.persisted_index = first - 1
                    self.stats["truncations"] += 1
                new = [(prev + 1 + j, int(entries[j][0]), entries[j][1]) for j in range(k, len(entries))]
                await self.store.append(new)
                self.log.extend(Entry(t, d) for _, t, d in new)
                self.persisted_index = self.last_index()
                self.stats["entries_appended_as_follower"] += len(new)
            if self.current_term != term:  # term moved while we were writing: do not ack the old leader
                return {"term": self.current_term, "success": False}
            match = prev + len(entries)
            lc = int(req["commit"])
            if lc > self.commit_index:
                nc = min(lc, match)
                if nc > self.commit_index:
                    self.commit_index = nc
                    self._commit_event.set()
            return {"term": self.current_term, "success": True, "match_index": match}

    # Apply ---------------------------------------------------------------------------------------

    async def _apply_loop(self) -> None:
        while self._running:
            await self._commit_event.wait()
            self._commit_event.clear()
            n = 0
            while self.last_applied < self.commit_index:
                i = self.last_applied + 1
                e = self.log[i]
                try:
                    result = self.apply_fn(i, e.term, e.data)
                except Exception as ex:  # the state machine must be total; record, do not crash
                    log.exception("apply failed at %d", i)
                    result = {"ok": False, "index": i, "error": "apply_exception", "detail": str(ex)}
                self.last_applied = i
                w = self.waiters.pop(i, None)
                if w is not None:
                    fut, wterm = w
                    if not fut.done():
                        if wterm == e.term:
                            fut.set_result(result)
                        else:
                            fut.set_exception(LostLeadership())
                            fut.exception()
                n += 1
                if n % 200 == 0:
                    await asyncio.sleep(0)

    # Introspection --------------------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        now = time.monotonic()
        st = {
            "id": self.id,
            "role": self.role,
            "term": self.current_term,
            "leader": self.leader_id,
            "voted_for": self.voted_for,
            "commit_index": self.commit_index,
            "last_applied": self.last_applied,
            "log_length": self.last_index(),
            "last_log_term": self.log[self.last_index()].term,
            "persisted_index": self.persisted_index,
            "last_heartbeat": self.last_heartbeat,
            "role_since": self.role_since,
            "cluster_size": self.n,
            "stats": dict(self.stats),
        }
        if self.role == LEADER:
            st["peers"] = {p: {"next_index": self.next_index[p], "match_index": self.match_index[p],
                               "last_ack_ms_ago": None if not self.last_ack.get(p) else round((now - self.last_ack[p]) * 1000, 1)}
                           for p in self.peers}
        return st
