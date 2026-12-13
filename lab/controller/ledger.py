"""
The demo ledger: a 3-replica Raft cluster from distributed/ledger, run by its own launcher
(`python -m distributed.ledger.launcher up --admin --allow-tamper`) on 127.0.0.1, supervised by the controller.

The controller holds the cluster's party keys (ground truth, evaluator, model owners) and signs demo requests
itself; keys never leave this process. Node kills go through the launcher's control API (real SIGKILLs).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp

from .config import Config
from .errors import BadRequest, Busy, NotFound, Refused, Unavailable, UpstreamError
from .hub import EventHub, read_sse
from .procs import ManagedProcess, cap_file, kill_pid

AUDIT_KEEP = ("ok", "duration_ms", "checked_at", "tampered_replicas", "n_findings", "unresolved")


def _rand_digest() -> str:
    return hashlib.sha256(secrets.token_bytes(32)).hexdigest()


class LedgerCluster:
    def __init__(self, cfg: Config, hub: EventHub) -> None:
        self.cfg = cfg
        self.hub = hub
        self.ctl = f"http://127.0.0.1:{cfg.ledger_control_port}"
        self.node_ids = [f"n{i + 1}" for i in range(cfg.ledger_nodes)]
        self.urls = {nid: f"http://127.0.0.1:{cfg.ledger_base_port + i}" for i, nid in enumerate(self.node_ids)}
        self.gen = 0
        self.launcher: Optional[ManagedProcess] = None
        self.session: Optional[aiohttp.ClientSession] = None
        self.cluster_cfg = None
        self.parties: Dict[str, Any] = {}
        self.alive: Dict[str, bool] = {n: False for n in self.node_ids}
        self.pids: Dict[str, Optional[int]] = {n: None for n in self.node_ids}
        self.dead_since: Dict[str, Optional[float]] = {n: None for n in self.node_ids}
        self.status: Dict[str, Optional[Dict[str, Any]]] = {n: None for n in self.node_ids}
        self.status_at: Dict[str, float] = {n: 0.0 for n in self.node_ids}
        self.cluster_ok_at = 0.0
        self.last_audit: Optional[Dict[str, Any]] = None
        self.last_audit_at = 0.0
        self.audit_lock = asyncio.Lock()
        self.write_lock = asyncio.Lock()
        self.life_lock = asyncio.Lock()
        self.tamper: Optional[Dict[str, Any]] = None
        self.pending_failover: Optional[Dict[str, Any]] = None
        self.last_failover: Optional[Dict[str, Any]] = None
        self.writes = {"batches": 0, "accepted": 0, "refused": 0, "failed": 0}
        self.recent_entries: List[Dict[str, Any]] = []
        self._sse_tasks: List[asyncio.Task] = []
        self._model_counter = 0

    # ------------------------------------------------------------------ plumbing
    @property
    def run_dir(self) -> Path:
        return self.cfg.run_dir / "ledger" / f"gen-{self.gen:03d}"

    def publish(self, typ: str, **data: Any) -> None:
        self.hub.publish("lab", typ, area="ledger", **data)

    async def _req(self, method: str, url: str, body: Any = None, timeout: float = 2.0) -> Any:
        async with self.session.request(method, url, json=body, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            data = await r.json(content_type=None)
            if r.status >= 400:
                raise UpstreamError(r.status, data)
            return data

    def leader(self) -> Optional[str]:
        best = None
        for nid in self.node_ids:
            st = self.status.get(nid)
            if st and self.alive.get(nid) and st.get("role") == "leader":
                if best is None or st["term"] > self.status[best]["term"]:
                    best = nid
        return best

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self.session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=30))
        await self._start_generation()
        self._sse_tasks = [asyncio.create_task(self._node_events(nid)) for nid in self.node_ids]

    async def _start_generation(self) -> None:
        from distributed.ledger.client import Party
        from distributed.ledger.cluster import make_cluster
        d = self.run_dir
        shutil.rmtree(d, ignore_errors=True)
        self.cluster_cfg = make_cluster(d, self.cfg.ledger_nodes, base_port=self.cfg.ledger_base_port,
                                        host="127.0.0.1", profile="lan", model_owners=16,
                                        name=f"nusacarbon-lab-ledger-{self.gen}")
        gh = self.cluster_cfg.genesis_hash
        self.parties = {p: Party(p, self.cluster_cfg.key_path(p), gh) for p in self.cluster_cfg.genesis["parties"]}
        self._start_launcher()
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            try:
                await self._req("GET", self.ctl + "/cluster", timeout=1.0)
                break
            except Exception:
                await asyncio.sleep(0.2)
        self.tamper = None
        self.pending_failover = None
        self.last_failover = None
        self.writes = {"batches": 0, "accepted": 0, "refused": 0, "failed": 0}
        self.last_audit = None
        self.recent_entries = []
        self.dead_since = {n: None for n in self.node_ids}

    def _start_launcher(self) -> None:
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "LANG")}
        env.update(PYTHONPATH=os.pathsep.join(x for x in (str(self.cfg.root), self.cfg.pythonpath_extra) if x), PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
        argv = [self.cfg.python, "-m", "distributed.ledger.launcher", "up", "--dir", str(self.run_dir),
                "--admin", "--allow-tamper", "--control-host", "127.0.0.1", "--control-port", str(self.cfg.ledger_control_port)]
        self.launcher = ManagedProcess("ledger-launcher", argv, self.cfg.root, env,
                                       self.cfg.run_dir / "logs" / "ledger-launcher.log", own_group=True)
        self.launcher.start()

    def _kill_everything(self) -> None:
        known = [p for p in self.pids.values() if p]
        if self.launcher:
            self.launcher.kill_group()
        if os.name != "posix":
            for pid in known:      # no process groups on Windows: kill the replicas the launcher reported
                kill_pid(pid)
        self.alive = {n: False for n in self.node_ids}
        self.pids = {n: None for n in self.node_ids}

    async def stop(self) -> None:
        for t in self._sse_tasks:
            t.cancel()
        await asyncio.gather(*self._sse_tasks, return_exceptions=True)
        self._kill_everything()
        if self.session:
            await self.session.close()

    async def reset(self, reason: str) -> None:
        async with self.life_lock:
            self._kill_everything()
            await asyncio.sleep(0.3)
            old = self.run_dir
            self.gen += 1
            shutil.rmtree(old, ignore_errors=True)
            self.status = {n: None for n in self.node_ids}
            await self._start_generation()
            self.publish("ledger_reset", generation=self.gen, reason=reason)

    # ------------------------------------------------------------------ supervision
    async def refresh(self, now: float) -> None:
        if self.life_lock.locked():
            return
        try:
            c = await self._req("GET", self.ctl + "/cluster", timeout=1.5)
            for nid in self.node_ids:
                n = (c.get("nodes") or {}).get(nid) or {}
                self.alive[nid] = bool(n.get("alive"))
                self.pids[nid] = n.get("pid")
            self.cluster_ok_at = now
        except Exception:
            pass   # an audit can keep the launcher busy for a moment: keep the last known view

        async def one(nid: str):
            if not self.alive.get(nid):
                return nid, None
            try:
                return nid, await self._req("GET", self.urls[nid] + "/status", timeout=0.8)
            except Exception:
                return nid, None
        for nid, st in await asyncio.gather(*(one(n) for n in self.node_ids)):
            if st is not None:
                self.status[nid] = st
                self.status_at[nid] = now
            elif not self.alive.get(nid):
                self.status[nid] = None
        self._check_failover(now)

    def _check_failover(self, now: float, ev_ts: Optional[float] = None, node: Optional[str] = None,
                        term: Optional[int] = None) -> None:
        pf = self.pending_failover
        if not pf:
            return
        if node is None:
            node = self.leader()
            if node is None:
                return
            term = self.status[node]["term"]
        if node == pf["old"] or term is None or term <= pf["term"]:
            return
        ms = round(((ev_ts or now) - pf["t_kill"]) * 1000, 1)
        self.last_failover = {"old": pf["old"], "new": node, "old_term": pf["term"], "term": term, "ms": ms, "at": now,
                              "measured_by": "role event from the new leader" if ev_ts else "status poll"}
        self.pending_failover = None
        self.publish("ledger_new_leader", **self.last_failover)

    async def monitor(self, now: float) -> None:
        if self.life_lock.locked():
            return
        if self.launcher is not None and not self.launcher.observe(now):
            async with self.life_lock:
                self._kill_everything()
                self._start_launcher()      # same data directories: the replicas recover from disk
            self.publish("launcher_restarted", generation=self.gen)
            return
        if now - self.cluster_ok_at > 5.0:
            return
        down = [n for n in self.node_ids if not self.alive[n]]
        for nid in self.node_ids:
            if self.alive[nid]:
                self.dead_since[nid] = None
            elif self.dead_since[nid] is None:
                self.dead_since[nid] = now
        majority_down = len(down) > len(self.node_ids) // 2
        heal = []
        for nid in down:
            ds = self.dead_since[nid] or now
            if now - ds >= self.cfg.heal_after:
                heal.append(nid)
        if majority_down and not heal:
            oldest = min(down, key=lambda n: self.dead_since[n] or now)
            if now - (self.dead_since[oldest] or now) >= self.cfg.majority_heal_after:
                heal.append(oldest)
        for nid in heal:
            try:
                await self._req("POST", f"{self.ctl}/cluster/nodes/{nid}/start", timeout=3.0)
                self.alive[nid] = True
                self.publish("auto_heal", node=nid, after_s=round(now - (self.dead_since[nid] or now), 1),
                             majority_was_down=majority_down)
                self.dead_since[nid] = None
            except Exception:
                pass
        if self.tamper and now >= self.tamper["reset_at"]:
            await self.reset("automatic reset after a tamper demo")
            return
        longest = max((st or {}).get("log_length", 0) for st in self.status.values())
        if longest > self.cfg.ledger_max_entries:
            await self.reset(f"automatic reset: the log passed {self.cfg.ledger_max_entries} entries")
            return
        for f in (self.cfg.run_dir / "logs" / "ledger-launcher.log",
                  *[self.run_dir / "logs" / f"{n}.log" for n in self.node_ids]):
            cap_file(f)

    # ------------------------------------------------------------------ upstream events
    async def _node_events(self, nid: str) -> None:
        while True:
            try:
                if not self.alive.get(nid) or self.life_lock.locked():
                    await asyncio.sleep(0.3)
                    continue
                async with self.session.get(self.urls[nid] + "/events",
                                            timeout=aiohttp.ClientTimeout(total=None, sock_connect=1, sock_read=40)) as r:
                    if r.status != 200:
                        raise UpstreamError(r.status, None)
                    async for msg in read_sse(r.content):
                        try:
                            self._on_node_event(nid, msg)
                        except Exception:   # one odd event must not drop the stream
                            pass
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(0.3)

    def _on_node_event(self, nid: str, msg: Dict[str, Any]) -> None:
        import json
        try:
            ev = json.loads(msg["data"])
        except ValueError:
            return
        typ = msg["event"]
        if typ == "hello":
            self.hub.publish("ledger", "node_online", node=nid, role=ev.get("role"), term=ev.get("term"),
                             leader=ev.get("leader"), commit_index=ev.get("commit_index"), log_length=ev.get("log_length"),
                             chain_length=ev.get("chain_length"))
            return
        ev.pop("type", None)
        ev.pop("node", None)
        ts = ev.pop("ts", None)
        if typ == "audit":
            ev["first_findings"] = (ev.get("first_findings") or [])[:3]
        if "at" in ev:                      # a tamper event carries its own time
            ev["event_at"] = ev.pop("at")
        self.hub.publish("ledger", typ, **{**ev, "node": nid, "at": ts})
        if typ == "role" and ev.get("role") == "leader":
            self._check_failover(time.time(), ev_ts=ts, node=nid, term=ev.get("term"))

    # ------------------------------------------------------------------ actions: nodes
    def _check_node(self, nid: str) -> None:
        if nid not in self.node_ids:
            raise NotFound("unknown replica")
        if self.life_lock.locked():
            raise Busy("the ledger is being reset")

    async def kill(self, nid: str) -> Dict[str, Any]:
        self._check_node(nid)
        if not self.alive.get(nid):
            raise Refused(f"{nid} is already down")
        if sum(1 for n in self.node_ids if self.alive.get(n)) <= 1:
            raise Refused("refused: at least one replica stays up, so the minority can be seen refusing writes")
        st = self.status.get(nid) or {}
        was_leader = st.get("role") == "leader"
        r = await self._req("POST", f"{self.ctl}/cluster/nodes/{nid}/kill", timeout=6.0)
        t = r.get("killed_at") or time.time()
        self.alive[nid] = False
        self.dead_since[nid] = t
        if was_leader:
            self.pending_failover = {"old": nid, "term": st.get("term", 0), "t_kill": t}
        remaining = sum(1 for n in self.node_ids if self.alive.get(n))
        quorum = len(self.node_ids) // 2 + 1
        self.publish("ledger_node_killed", node=nid, was_leader=was_leader, term=st.get("term"), t_kill=t,
                     alive=remaining, quorum=quorum, heal_in_s=self.cfg.heal_after)
        if was_leader:
            msg = (f"SIGKILL sent to the leader {nid} (term {st.get('term')}). The followers stop hearing heartbeats; "
                   f"the first election timeout (300 to 600 ms) starts an election.")
        elif remaining < quorum:
            msg = (f"SIGKILL sent to {nid}. Only {remaining} of {len(self.node_ids)} replicas are up: below the quorum "
                   f"of {quorum}, so no entry can commit until a replica returns (auto-heal in "
                   f"{self.cfg.majority_heal_after:.0f} s).")
        else:
            msg = f"SIGKILL sent to follower {nid}. A majority is still up, so writes keep committing."
        return {"ok": True, "node": nid, "was_leader": was_leader, "t_kill": t, "message": msg}

    async def start_node(self, nid: str, restart: bool = False) -> Dict[str, Any]:
        self._check_node(nid)
        if not restart and self.alive.get(nid):
            raise Refused(f"{nid} is already running")
        st = self.status.get(nid) or {}
        if restart and self.alive.get(nid) and st.get("role") == "leader":
            self.pending_failover = {"old": nid, "term": st.get("term", 0), "t_kill": time.time()}
        await self._req("POST", f"{self.ctl}/cluster/nodes/{nid}/{'restart' if restart else 'start'}", timeout=8.0)
        self.alive[nid] = True
        self.dead_since[nid] = None
        self.publish("ledger_node_restarted" if restart else "ledger_node_started", node=nid)
        return {"ok": True, "node": nid,
                "message": f"{nid} {'restarted' if restart else 'started'}: it reloads its log from disk, replays it "
                           f"through the state machine and catches up from the leader."}

    # ------------------------------------------------------------------ actions: writes
    async def write(self, n: int) -> Dict[str, Any]:
        if not 1 <= n <= self.cfg.write_max:
            raise BadRequest(f"n must be between 1 and {self.cfg.write_max}")
        if self.life_lock.locked():
            raise Busy("the ledger is being reset")
        if self.write_lock.locked():
            raise Busy("another batch is being written")
        from distributed.ledger.client import LedgerClient
        async with self.write_lock:
            t0 = time.perf_counter()
            out = {"accepted": 0, "refused": 0, "failed": 0, "latencies_ms": [], "errors": {}}
            gt = self.parties["gt"]
            owners = sorted(p for p in self.parties if p.startswith("m"))
            sealed = _rand_digest()
            async with LedgerClient(self.urls, timeout=3.0, max_wait=4.0, session=self.session) as cli:
                async def send(req) -> Optional[Dict[str, Any]]:
                    t = time.perf_counter()
                    r = await cli.submit(req)
                    if r.get("status") == 200 and r.get("ok"):
                        out["accepted"] += 1
                        out["latencies_ms"].append(round((time.perf_counter() - t) * 1000, 2))
                    elif r.get("status") in (409, 403, 400):
                        out["refused"] += 1
                        out["errors"][r.get("error", "?")] = out["errors"].get(r.get("error", "?"), 0) + 1
                    else:
                        out["failed"] += 1
                        out["errors"][r.get("error", "?")] = out["errors"].get(r.get("error", "?"), 0) + 1
                        return None
                    return r

                r = await send(gt.seal(sealed, _rand_digest()))
                epoch = r.get("epoch") if r and r.get("ok") else None
                if epoch is not None:
                    commits = max(0, n - 2) if n >= 2 else 0
                    for k in range(commits):
                        self._model_counter += 1
                        owner = self.parties[owners[k % len(owners)]]
                        if await send(owner.commit(epoch, f"demo-model-{self._model_counter:05d}", _rand_digest())) is None:
                            break
                    if n >= 2 and out["failed"] == 0:
                        await send(gt.reveal(epoch, sealed))
            lat = sorted(out.pop("latencies_ms"))
            out.update(n=n, epoch=epoch, wall_ms=round((time.perf_counter() - t0) * 1000, 1),
                       p50_ms=lat[len(lat) // 2] if lat else None, max_ms=lat[-1] if lat else None)
            for k in ("accepted", "refused", "failed"):
                self.writes[k] += out[k]
            self.writes["batches"] += 1
            self.publish("ledger_write", **out)
            if out["failed"]:
                msg = (f"{out['accepted']} committed, then the ledger stopped answering ({', '.join(out['errors'])}): "
                       f"without a quorum nothing can commit.")
            else:
                msg = (f"{out['accepted']} signed entries committed (epoch {epoch}: seal, "
                       f"{max(0, out['accepted'] - 2)} commits, reveal) in {out['wall_ms']:.0f} ms; "
                       f"median {out['p50_ms']} ms each.")
            return {"ok": out["failed"] == 0, **out, "message": msg}

    # ------------------------------------------------------------------ actions: tamper and audit
    async def _pick_entry(self) -> Optional[int]:
        lead = self.leader() or next((n for n in self.node_ids if self.alive.get(n)), None)
        if lead is None:
            return None
        st = self.status.get(lead) or {}
        frm = max(0, int(st.get("chain_length", 0)) - 200)
        r = await self._req("GET", f"{self.urls[lead]}/ledger/entries?from={frm}&limit=200", timeout=2.0)
        for e in reversed(r.get("entries") or []):
            if e.get("kind") == "commit_left_grid":
                return int(e["raft_index"])
        return None

    async def tamper_follower(self, nid: Optional[str] = None) -> Dict[str, Any]:
        if self.life_lock.locked():
            raise Busy("the ledger is being reset")
        if self.tamper:
            raise Refused(f"{self.tamper['node']} was already tampered with; reset the demo or wait for the "
                          f"automatic reset to try again")
        lead = self.leader()
        if lead is None:
            raise Unavailable("no leader right now: wait for the election, then try again")
        followers = [n for n in self.node_ids if self.alive.get(n) and n != lead]
        if nid is not None:
            if nid not in self.node_ids:
                raise NotFound("unknown replica")
            if nid == lead:
                raise Refused("pick a follower: this demo edits a follower's disk")
            if nid not in followers:
                raise Refused(f"{nid} is not running")
        elif not followers:
            raise Refused("no follower is running")
        target = nid or followers[-1]
        index = await self._pick_entry()
        if index is None:
            await self.write(4)
            await asyncio.sleep(0.4)
            index = await self._pick_entry()
        if index is None:
            raise Unavailable("could not find a committed model commit to edit")
        for _ in range(20):        # the follower must hold the entry as committed
            st = self.status.get(target) or {}
            if st.get("commit_index", 0) >= index:
                break
            await asyncio.sleep(0.1)
            try:
                self.status[target] = await self._req("GET", self.urls[target] + "/status", timeout=0.8)
            except Exception:
                pass
        r = await self._req("POST", f"{self.urls[target]}/admin/tamper",
                            {"op": "flip", "index": index, "path": "req.body.predictions_sha256"}, timeout=5.0)
        now = time.time()
        self.tamper = {"node": target, "index": index, "at": now, "reset_at": now + self.cfg.tamper_reset_after,
                       "old": r.get("old"), "new": r.get("new"), "before_sha256": r.get("before_sha256"),
                       "after_sha256": r.get("after_sha256")}
        self.publish("ledger_tampered", node=target, index=index, field="req.body.predictions_sha256",
                     old=(r.get("old") or "")[:16], new=(r.get("new") or "")[:16], reset_in_s=self.cfg.tamper_reset_after)
        asyncio.create_task(self._audit_after_tamper())
        return {"ok": True, "node": target, "index": index,
                "message": f"Flipped one hex digit of the signed prediction digest in Raft entry {index} on {target}'s "
                           f"disk (index and term unchanged). Raft does not look at content, so commits continue; "
                           f"the audit compares content across replicas."}

    async def _audit_after_tamper(self) -> None:
        await asyncio.sleep(0.3)
        try:
            await self.audit(force=True)
        except Exception:
            pass

    async def audit(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        if self.last_audit and now - self.last_audit_at < self.cfg.audit_min_interval and not force:
            return {**self.last_audit, "cached": True}
        if self.life_lock.locked():
            raise Busy("the ledger is being reset")
        if self.audit_lock.locked():
            raise Busy("an audit is already running")
        async with self.audit_lock:
            rep = await self._req("GET", self.ctl + "/cluster/audit", timeout=40.0)
            self.last_audit = self._trim_audit(rep)
            self.last_audit_at = time.time()
            self.publish("ledger_audit", ok=self.last_audit["ok"], tampered_replicas=self.last_audit["tampered_replicas"],
                         n_findings=self.last_audit["n_findings"], duration_ms=self.last_audit["duration_ms"],
                         entries_checked=self.last_audit["reference"].get("entries_checked"))
            return self.last_audit

    @staticmethod
    def _trim_audit(rep: Dict[str, Any]) -> Dict[str, Any]:
        out = {k: rep.get(k) for k in AUDIT_KEEP}
        out["unresolved"] = (rep.get("unresolved") or [])[:5]
        out["findings"] = [{k: f.get(k) for k in ("replica", "index", "kind", "signature_ok", "fields_changed", "detail")
                            if k in f} for f in (rep.get("findings") or [])[:12]]
        ref = rep.get("reference") or {}
        out["reference"] = {k: ref.get(k) for k in ("replica", "entries_checked", "chain_length", "chain_ok",
                                                    "refused_by_state_machine", "accepted")}
        out["replicas"] = {rid: {k: (v.get(k)[:10] if isinstance(v.get(k), list) else v.get(k))
                                 for k in ("reachable", "source", "commit_index", "first_divergence", "divergent_indices",
                                           "disk_matches_memory", "memory_chain_ok")}
                           for rid, v in (rep.get("replicas") or {}).items()}
        out["at"] = time.time()
        return out

    async def entries(self, limit: int) -> Dict[str, Any]:
        node = self.leader() or next((n for n in self.node_ids if self.alive.get(n) and self.status.get(n)), None)
        if node is None:
            raise Unavailable("no replica is answering")
        st = self.status.get(node) or {}
        frm = max(0, int(st.get("chain_length", 0)) - limit)
        r = await self._req("GET", f"{self.urls[node]}/ledger/entries?from={frm}&limit={limit}", timeout=2.0)
        keep = ("seq", "raft_index", "raft_term", "kind", "party", "epoch", "leader_ts_ms", "prev_hash", "entry_hash")
        ents = [{**{k: e.get(k) for k in keep}, "model_id": (e.get("body") or {}).get("model_id")}
                for e in reversed(r.get("entries") or [])]
        return {"node": node, "chain_length": r.get("chain_length"), "chain_head": r.get("chain_head"), "entries": ents}

    # ------------------------------------------------------------------ views
    def health(self) -> Dict[str, Any]:
        return {"launcher_alive": bool(self.launcher and self.launcher.alive()),
                "nodes_alive": sum(1 for n in self.node_ids if self.alive.get(n)), "nodes": len(self.node_ids),
                "leader": self.leader(), "generation": self.gen}

    def snapshot(self, now: float) -> Dict[str, Any]:
        lead = self.leader()
        nodes = []
        for nid in self.node_ids:
            st = self.status.get(nid) if self.alive.get(nid) else None
            stale = st is not None and now - self.status_at.get(nid, 0) > 3.0
            ds = self.dead_since.get(nid)
            down = [n for n in self.node_ids if not self.alive.get(n)]
            majority_down = len(down) > len(self.node_ids) // 2
            heal_in = None
            if not self.alive.get(nid) and ds:
                heal_in = max(0.0, self.cfg.heal_after - (now - ds))
                if majority_down and min(down, key=lambda n: self.dead_since.get(n) or now) == nid:
                    heal_in = min(heal_in, max(0.0, self.cfg.majority_heal_after - (now - ds)))
            hb = (st or {}).get("last_heartbeat")
            nodes.append({
                "id": nid, "alive": bool(self.alive.get(nid)), "pid": self.pids.get(nid), "stale": stale,
                "role": (st or {}).get("role") if st else "down", "term": (st or {}).get("term"),
                "leader": (st or {}).get("leader"), "voted_for": (st or {}).get("voted_for"),
                "commit_index": (st or {}).get("commit_index"), "last_applied": (st or {}).get("last_applied"),
                "log_length": (st or {}).get("log_length"), "chain_length": (st or {}).get("chain_length"),
                "chain_head": (st or {}).get("chain_head"), "epochs": (st or {}).get("epochs"),
                "heartbeat_age_ms": round((now - hb) * 1000) if isinstance(hb, (int, float)) and hb > 1e9 else None,
                "elections_started": ((st or {}).get("stats") or {}).get("elections_started"),
                "peers": (st or {}).get("peers"),
                "heal_in_s": round(heal_in, 1) if heal_in is not None else None,
                "tampered": bool(self.tamper and self.tamper["node"] == nid),
            })
        live = [n for n in nodes if n["alive"] and n["chain_head"]]
        by_len: Dict[int, set] = {}
        for n in live:
            by_len.setdefault(n["chain_length"], set()).add(n["chain_head"])
        heads = {"replicas": len(live), "distinct_heads": len({n["chain_head"] for n in live}),
                 "all_equal": len({(n["chain_length"], n["chain_head"]) for n in live}) <= 1 and bool(live),
                 "conflict": any(len(v) > 1 for v in by_len.values())}
        alive = sum(1 for n in nodes if n["alive"])
        quorum = len(self.node_ids) // 2 + 1
        return {"nodes": nodes, "leader": lead, "term": (self.status.get(lead) or {}).get("term") if lead else None,
                "alive": alive, "quorum": quorum, "has_quorum": alive >= quorum, "heads": heads,
                "generation": self.gen, "launcher_alive": bool(self.launcher and self.launcher.alive()),
                "tamper": ({**self.tamper, "reset_in_s": round(max(0.0, self.tamper["reset_at"] - now), 1)}
                           if self.tamper else None),
                "last_failover": self.last_failover, "pending_failover": bool(self.pending_failover),
                "last_audit": self.last_audit, "writes": dict(self.writes), "busy": self.write_lock.locked() or
                self.audit_lock.locked() or self.life_lock.locked(),
                "settings": {"heal_after_s": self.cfg.heal_after, "majority_heal_after_s": self.cfg.majority_heal_after,
                             "write_max": self.cfg.write_max, "max_entries": self.cfg.ledger_max_entries,
                             "tamper_reset_after_s": self.cfg.tamper_reset_after,
                             "timing": (self.cluster_cfg.timing if self.cluster_cfg else None)}}
