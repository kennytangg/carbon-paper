"""
One ledger replica: Raft + blind state machine behind an aiohttp HTTP API.

  python -m distributed.ledger.server --cluster runs/demo/cluster.json --id n1 [--admin] [--allow-tamper]

Public API (JSON; CORS open for a dashboard):
  GET  /status                     role, term, leader, commitIndex, lastApplied, log length, chain head, heartbeat
  GET  /ledger/entries?from=&limit= accepted hash-chain entries applied on this replica
  GET  /ledger/epochs              blind-protocol epochs (seal / commits / reveal)
  GET  /ledger/rejections?from=    requests the state machine refused (they stay in the Raft log)
  POST /ledger/submit              signed request; 200 accepted, 409 refused by protocol rules,
                                   403/400 refused before logging, 307 not leader, 503/504 retry
  GET  /events                     Server-Sent Events: hello, role, leader, term, commit, audit
  GET  /audit                      cross-replica audit run by this node over all replicas
  GET  /audit/log?full=0|1&from=&to=  this replica's committed prefix as on disk (hashes or records)
  GET  /genesis                    genesis block and its hash
Raft RPC (node to node): POST /raft/vote, POST /raft/append
Admin (only with --admin): POST /admin/crash, /admin/stop, /admin/partition, /admin/heal,
  /admin/tamper and /admin/inject (these two also need --allow-tamper; demo only)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import aiohttp
from aiohttp import web

from .audit import disk_line_hashes, run_online_audit
from .blind_sm import BlindStateMachine, Rejected
from .cluster import ClusterConfig, load_cluster
from .raft import LEADER, LostLeadership, NotLeader, RaftNode, Timing
from .storage import LogStore, encode_record, read_log_records
from . import tamper as tamper_mod

log = logging.getLogger("ledger")

PRECHECK_403 = {"bad_signature", "unknown_party", "role_not_allowed", "wrong_cluster"}


class LedgerNode:
    def __init__(self, cfg: ClusterConfig, node_id: str, *, admin: bool = False, allow_tamper: bool = False,
                 audit_interval: float = 0.0, net_delay_ms: float = 0.0, fsync: bool = True,
                 data_dir: Optional[Path] = None, submit_timeout: float = 10.0) -> None:
        self.cfg = cfg
        self.id = node_id
        self.urls = cfg.urls()
        self.admin = admin
        self.allow_tamper = allow_tamper
        self.audit_interval = audit_interval
        self.net_delay = net_delay_ms / 1000
        self.submit_timeout = submit_timeout
        self.data_dir = Path(data_dir or cfg.data_dir(node_id))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        gfile = self.data_dir / "genesis_hash"
        if gfile.exists() and gfile.read_text().strip() != cfg.genesis_hash:
            raise SystemExit(f"{self.data_dir} belongs to genesis {gfile.read_text().strip()[:16]}, "
                             f"not {cfg.genesis_hash[:16]}: refusing to start")
        gfile.write_text(cfg.genesis_hash + "\n")
        self.sm = BlindStateMachine(cfg.genesis)
        self.store = LogStore(self.data_dir, fsync=fsync)
        self.timing = Timing.from_dict(cfg.timing)
        self.raft = RaftNode(node_id, cfg.node_ids, self.store, self.sm.apply, self._rpc, self.timing,
                             on_event=self._publish)
        self.subscribers: Set[asyncio.Queue] = set()
        self.pending: Dict[str, asyncio.Future] = {}
        self.blocked: Set[str] = set()
        self.session: Optional[aiohttp.ClientSession] = None
        self.last_audit: Optional[Dict[str, Any]] = None
        self.started_at = time.time()
        self._mem_hashes: List[str] = []
        self._tasks: List[asyncio.Task] = []
        self.stop_event = asyncio.Event()

    # Lifecycle ------------------------------------------------------------------------------------

    async def start(self) -> None:
        self.session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0, ttl_dns_cache=300))
        await self.raft.start()
        self._tasks = [asyncio.create_task(self._event_pump()), asyncio.create_task(self._commit_hint_writer())]
        if self.audit_interval > 0:
            self._tasks.append(asyncio.create_task(self._audit_loop()))

    def write_commit_hint(self) -> None:
        ci = self.raft.commit_index
        if ci > 0:
            try:
                (self.data_dir / "commit_hint.json").write_text(
                    json.dumps({"commit_index": ci, "term": self.raft.current_term, "ts": time.time()}))
            except OSError:
                pass

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self.write_commit_hint()
        await self.raft.stop()
        if self.session:
            await self.session.close()

    # Transport ------------------------------------------------------------------------------------

    async def _rpc(self, peer: str, rpc: str, payload: Dict[str, Any], timeout_ms: int) -> Dict[str, Any]:
        if peer in self.blocked:
            raise ConnectionError("partitioned (admin)")
        if self.net_delay:
            await asyncio.sleep(self.net_delay)
        async with self.session.post(f"{self.urls[peer]}/raft/{rpc}", data=json.dumps(payload),
                                     headers={"Content-Type": "application/json", "X-Raft-From": self.id},
                                     timeout=aiohttp.ClientTimeout(total=timeout_ms / 1000)) as r:
            if r.status != 200:
                raise ConnectionError(f"{peer}/{rpc}: HTTP {r.status}")
            return await r.json(content_type=None)

    # Events ---------------------------------------------------------------------------------------

    def _publish(self, ev: Dict[str, Any]) -> None:
        ev.setdefault("node", self.id)
        ev.setdefault("ts", time.time())
        for q in list(self.subscribers):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass

    async def _event_pump(self) -> None:
        last = (None, None, None)
        while True:
            await asyncio.sleep(0.1)
            cur = (self.raft.current_term, self.raft.commit_index, self.raft.last_applied)
            if cur[0] != last[0]:
                self._publish({"type": "term", "term": cur[0], "role": self.raft.role, "leader": self.raft.leader_id})
            if cur[1:] != last[1:]:
                self._publish({"type": "commit", "term": cur[0], "commit_index": cur[1], "last_applied": cur[2],
                               "chain_length": len(self.sm.chain), "chain_head": self.sm.head})
            last = cur

    async def _commit_hint_writer(self) -> None:
        """Write commitIndex (a hint for offline audits; never used for safety) about once a second."""
        last = -1
        while True:
            await asyncio.sleep(1.0)
            if self.raft.commit_index != last:
                last = self.raft.commit_index
                self.write_commit_hint()

    async def _audit_loop(self) -> None:
        while True:
            await asyncio.sleep(self.audit_interval)
            try:
                await self.run_audit()
            except Exception:
                log.exception("background audit failed")

    async def run_audit(self) -> Dict[str, Any]:
        rep = await run_online_audit(self.urls, self.cfg.genesis, session=self.session)
        rep["auditor"] = self.id
        self.last_audit = rep
        self._publish({"type": "audit", "ok": rep["ok"], "tampered_replicas": rep["tampered_replicas"],
                       "n_findings": rep["n_findings"], "duration_ms": rep["duration_ms"],
                       "first_findings": rep["findings"][:5]})
        return rep

    # Audit view ------------------------------------------------------------------------------------

    def _memory_hashes(self, upto: int) -> List[str]:
        log_ = self.raft.log
        while len(self._mem_hashes) < upto:
            i = len(self._mem_hashes) + 1
            self._mem_hashes.append(hashlib.sha256(encode_record(i, log_[i].term, log_[i].data)[:-1]).hexdigest())
        return self._mem_hashes[:upto]

    async def audit_view(self) -> Dict[str, Any]:
        ci = self.raft.commit_index
        head, applied, length = self.sm.head, self.sm.applied_index, len(self.sm.chain)
        mem = self._memory_hashes(ci)
        disk = await asyncio.get_running_loop().run_in_executor(None, disk_line_hashes, self.store.log_path, ci)
        return {"node": self.id, "genesis_hash": self.sm.genesis_hash, "commit_index": ci,
                "last_applied": self.raft.last_applied, "chain_head": head, "chain_applied_index": applied,
                "chain_length": length, "disk_hashes": disk, "memory_hashes": mem}

    # Client submit -----------------------------------------------------------------------------------

    async def _propose(self, req: Dict[str, Any]):
        data = {"type": "req", "req": req, "leader_ts_ms": int(time.time() * 1000)}
        return await self.raft.submit(data, self.submit_timeout)

    async def submit(self, req: Dict[str, Any]) -> web.Response:
        if self.raft.role != LEADER:
            return self._not_leader()
        try:
            self.sm.precheck(req)
        except Rejected as r:
            return web.json_response({"ok": False, "error": r.code, "detail": r.detail, "logged": False},
                                     status=403 if r.code in PRECHECK_403 else 400)
        key = f"{req['party']}:{req['nonce']}"
        prior = self.sm.seen.get(key)
        if prior is not None:
            return web.json_response({**prior, "duplicate": True, "node": self.id}, status=200 if prior["ok"] else 409)
        fut = self.pending.get(key)
        if fut is None:
            fut = asyncio.ensure_future(self._propose(req))
            self.pending[key] = fut

            def done(f: asyncio.Future, key=key) -> None:
                self.pending.pop(key, None)
                if not f.cancelled():
                    f.exception()
            fut.add_done_callback(done)
        try:
            idx, result = await asyncio.shield(fut)
        except NotLeader:
            return self._not_leader()
        except LostLeadership:
            return web.json_response({"ok": False, "error": "lost_leadership", "retry": True,
                                      "detail": "outcome unknown; retry with the same nonce"}, status=503)
        except asyncio.TimeoutError:
            return web.json_response({"ok": False, "error": "commit_timeout", "retry": True,
                                      "detail": "outcome unknown; retry with the same nonce"}, status=504)
        body = {**result, "node": self.id, "term": self.raft.current_term, "commit_index": self.raft.commit_index,
                "chain_head": self.sm.head}
        return web.json_response(body, status=200 if result.get("ok") else 409)

    def _not_leader(self) -> web.Response:
        lid = self.raft.leader_id
        if lid and lid != self.id and lid in self.urls:
            url = self.urls[lid]
            return web.json_response({"ok": False, "error": "not_leader", "leader": lid, "leader_url": url, "retry": True},
                                     status=307, headers={"Location": f"{url}/ledger/submit"})
        return web.json_response({"ok": False, "error": "no_leader", "leader": None, "retry": True}, status=503)

    # Status ------------------------------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        st = self.raft.status()
        st.update({
            "node": self.id,
            "url": self.urls[self.id],
            "chain_length": len(self.sm.chain),
            "chain_head": self.sm.head,
            "genesis_hash": self.sm.genesis_hash,
            "epochs": len(self.sm.epochs),
            "state_machine": dict(self.sm.counts),
            "started_at": self.started_at,
            "now": time.time(),
            "timing": self.cfg.timing,
            "admin": self.admin,
            "last_audit": None if not self.last_audit else {
                k: self.last_audit[k] for k in ("ok", "checked_at", "duration_ms", "tampered_replicas", "n_findings")},
        })
        return st


# HTTP app ----------------------------------------------------------------------------------------------

@web.middleware
async def cors(request: web.Request, handler):
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


def build_app(node: LedgerNode) -> web.Application:
    app = web.Application(middlewares=[cors], client_max_size=64 * 1024 * 1024)
    r = app.router

    def blocked(request: web.Request) -> bool:
        return request.headers.get("X-Raft-From") in node.blocked

    async def raft_vote(request: web.Request):
        if blocked(request):
            return web.json_response({"error": "partitioned"}, status=503)
        return web.json_response(await node.raft.on_vote(await request.json()))

    async def raft_append(request: web.Request):
        if blocked(request):
            return web.json_response({"error": "partitioned"}, status=503)
        return web.json_response(await node.raft.on_append(await request.json()))

    async def status(request: web.Request):
        return web.json_response(node.status())

    async def entries(request: web.Request):
        frm = int(request.query.get("from", "0"))
        limit = min(int(request.query.get("limit", "500")), 5000)
        chain = node.sm.chain
        return web.json_response({"node": node.id, "commit_index": node.raft.commit_index,
                                  "last_applied": node.raft.last_applied, "chain_length": len(chain),
                                  "chain_head": node.sm.head, "genesis_hash": node.sm.genesis_hash,
                                  "entries": chain[frm:frm + limit]})

    async def epochs(request: web.Request):
        return web.json_response({"node": node.id, "epochs": node.sm.epochs_summary(),
                                  "commits": {str(e["epoch"]): node.sm.committed_models(e["epoch"]) for e in node.sm.epochs}})

    async def rejections(request: web.Request):
        frm = int(request.query.get("from", "0"))
        return web.json_response({"node": node.id, "total": len(node.sm.rejected), "rejections": node.sm.rejected[frm:frm + 1000]})

    async def submit(request: web.Request):
        try:
            req = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "malformed", "detail": "body is not JSON"}, status=400)
        return await node.submit(req)

    async def genesis(request: web.Request):
        return web.json_response({"genesis_hash": node.sm.genesis_hash, "genesis": node.cfg.genesis,
                                  "nodes": node.urls})

    async def events(request: web.Request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache",
                                           "Access-Control-Allow-Origin": "*", "X-Accel-Buffering": "no"})
        await resp.prepare(request)
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        node.subscribers.add(q)
        try:
            await resp.write(f"event: hello\ndata: {json.dumps(node.status())}\n\n".encode())
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
                    continue
                await resp.write(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
        except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            node.subscribers.discard(q)
        return resp

    async def audit(request: web.Request):
        return web.json_response(await node.run_audit())

    async def audit_log(request: web.Request):
        if request.query.get("full", "0") == "1":
            ci = node.raft.commit_index
            lo = max(1, int(request.query.get("from", "1")))
            hi = min(int(request.query.get("to", str(ci))), ci)
            recs = await asyncio.get_running_loop().run_in_executor(None, read_log_records, node.store.log_path, lo, hi) \
                if hi >= lo else []
            return web.json_response({"node": node.id, "from": lo, "to": hi, "records": recs})
        return web.json_response(await node.audit_view())

    # Admin hooks ------------------------------------------------------------------------------------
    def need_admin(tamper: bool = False) -> Optional[web.Response]:
        if not node.admin or (tamper and not node.allow_tamper):
            return web.json_response({"ok": False, "error": "admin_disabled"}, status=403)
        return None

    async def admin_crash(request: web.Request):
        if (deny := need_admin()):
            return deny
        asyncio.get_running_loop().call_later(0.05, os._exit, 137)
        return web.json_response({"ok": True, "node": node.id, "action": "crash", "at": time.time()})

    async def admin_stop(request: web.Request):
        if (deny := need_admin()):
            return deny
        node.stop_event.set()
        return web.json_response({"ok": True, "node": node.id, "action": "stop"})

    async def admin_partition(request: web.Request):
        if (deny := need_admin()):
            return deny
        body = await request.json()
        peers = set(body.get("peers") or [p for p in node.urls if p != node.id])
        node.blocked |= peers
        ms = body.get("ms")
        if ms:
            async def heal_later(ps=frozenset(peers)):
                await asyncio.sleep(ms / 1000)
                node.blocked -= ps
            asyncio.create_task(heal_later())
        return web.json_response({"ok": True, "blocked": sorted(node.blocked)})

    async def admin_heal(request: web.Request):
        if (deny := need_admin()):
            return deny
        node.blocked.clear()
        return web.json_response({"ok": True, "blocked": []})

    async def admin_tamper(request: web.Request):
        """Edit entry content on THIS replica's disk without touching memory (demo only)."""
        if (deny := need_admin(tamper=True)):
            return deny
        body = await request.json()
        op = body.get("op", "flip")

        def do():
            if op == "flip":
                return tamper_mod.flip_hex(node.store.log_path, int(body["index"]), body.get("path", "req.body.predictions_sha256"))
            if op == "set":
                return tamper_mod.set_field(node.store.log_path, int(body["index"]), body["path"], body["value"])
            if op == "swap":
                return tamper_mod.swap_entries(node.store.log_path, int(body["i"]), int(body["j"]))
            raise ValueError(op)
        out = await node.store.run_in_disk_thread(do)
        await node.store.rescan()
        out["at"] = time.time()
        node._publish({"type": "tamper", **{k: v for k, v in out.items() if k in ("index", "op", "path", "at")}})
        return web.json_response({"ok": True, "node": node.id, **out})

    async def admin_inject(request: web.Request):
        """Act as a malicious leader: put a raw request in the Raft log WITHOUT the signature precheck."""
        if (deny := need_admin(tamper=True)):
            return deny
        body = await request.json()
        if node.raft.role != LEADER:
            return node._not_leader()
        data = {"type": "req", "req": body.get("request"), "leader_ts_ms": int(time.time() * 1000)}
        try:
            idx, result = await node.raft.submit(data, node.submit_timeout)
        except (LostLeadership, asyncio.TimeoutError, NotLeader) as ex:
            return web.json_response({"ok": False, "error": type(ex).__name__}, status=503)
        return web.json_response({"injected_index": idx, "state_machine_result": result, "node": node.id})

    r.add_post("/raft/vote", raft_vote)
    r.add_post("/raft/append", raft_append)
    r.add_get("/status", status)
    r.add_get("/ledger/entries", entries)
    r.add_get("/ledger/epochs", epochs)
    r.add_get("/ledger/rejections", rejections)
    r.add_post("/ledger/submit", submit)
    r.add_get("/genesis", genesis)
    r.add_get("/events", events)
    r.add_get("/audit", audit)
    r.add_get("/audit/log", audit_log)
    r.add_post("/admin/crash", admin_crash)
    r.add_post("/admin/stop", admin_stop)
    r.add_post("/admin/partition", admin_partition)
    r.add_post("/admin/heal", admin_heal)
    r.add_post("/admin/tamper", admin_tamper)
    r.add_post("/admin/inject", admin_inject)
    async def options(request: web.Request):
        return web.Response(status=204)

    r.add_route("OPTIONS", "/{tail:.*}", options)
    return app


async def serve(node: LedgerNode, host: str, port: int) -> None:
    app = build_app(node)
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    site = web.TCPSite(runner, host, port, reuse_address=sys.platform != "win32")
    await site.start()
    await node.start()
    log.info("%s listening on %s:%d (cluster of %d)", node.id, host, port, node.raft.n)
    try:
        await node.stop_event.wait()
    finally:
        await node.stop()
        await runner.cleanup()


def main() -> None:
    ap = argparse.ArgumentParser(description="Run one replica of the blind ledger")
    ap.add_argument("--cluster", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--admin", action="store_true", help="enable /admin/crash, /stop, /partition, /heal")
    ap.add_argument("--allow-tamper", action="store_true", help="also enable /admin/tamper and /admin/inject (demo only)")
    ap.add_argument("--audit-interval", type=float, default=0.0, help="seconds between background audits (0 = off)")
    ap.add_argument("--net-delay-ms", type=float, default=0.0, help="application-level delay before every outgoing Raft RPC")
    ap.add_argument("--no-fsync", action="store_true", help="ablation only: skip fsync (NOT crash safe)")
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--listen", default=None, help="host:port override")
    ap.add_argument("--log-level", default="WARNING")
    args = ap.parse_args()
    logging.basicConfig(level=args.log_level, format=f"%(asctime)s {args.id} %(name)s %(levelname)s %(message)s")
    cfg = load_cluster(args.cluster)
    host, port = (args.listen.rsplit(":", 1) if args.listen else cfg.listen(args.id))

    async def run():
        node = LedgerNode(cfg, args.id, admin=args.admin, allow_tamper=args.allow_tamper,
                          audit_interval=args.audit_interval, net_delay_ms=args.net_delay_ms,
                          fsync=not args.no_fsync, data_dir=Path(args.data_dir) if args.data_dir else None)
        await serve(node, host, int(port))

    asyncio.run(run())


if __name__ == "__main__":
    main()
