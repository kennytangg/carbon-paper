"""
The lab controller's HTTP side: the static dashboard at /, a same-origin API under /lab-api/, and the loops that
supervise the job cluster and the ledger.

Public API (JSON; POST bodies must be application/json, at most 16 KB):
  GET  /lab-api/health
  GET  /lab-api/state                         cluster + ledger snapshot (refreshed every second)
  GET  /lab-api/events                        Server-Sent Events: coordinator, replicas, controller (and snapshots)
  GET  /lab-api/cluster/state | /lab-api/cluster/events | /lab-api/cluster/jobs/{id}
  GET  /lab-api/cluster/tasks                 per-task state of the active job (key, state, worker), for the task grid
  POST /lab-api/cluster/jobs                  {"policy": "affinity|queue|lpt|ring|tile", "steal": "half|bucket"}
  POST /lab-api/cluster/workers/{id}/kill | /restart
  POST /lab-api/cluster/coordinator/kill      (restarted on the same data directory a moment later)
  POST /lab-api/scan                          {"bbox": [west, south, east, north]}: the frozen method on 1 ha cells
  GET  /lab-api/scan/{job}/cells              per-block status and per-cell values of a scan
  GET  /lab-api/ledger/state | /lab-api/ledger/events | /lab-api/ledger/entries?limit=20 | /lab-api/ledger/audit
  POST /lab-api/ledger/nodes/{id}/kill | /start | /restart
  POST /lab-api/ledger/write                  {"n": 1..50}
  POST /lab-api/ledger/tamper                 {"node": optional follower id}
  POST /lab-api/ledger/audit
  POST /lab-api/reset                         at most once a minute
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Optional

import aiohttp
from aiohttp import web

from .config import Config
from .errors import ActionError, BadRequest, UpstreamError
from .guards import Cooldown, TokenBucket, bounded_int, client_ip, one_of
from .hub import EventHub, sse_frame
from .procs import dir_size
from .scan import ScanLimits, plan_scan
from .static import StaticSite

API_CSP = "default-src 'none'; frame-ancestors 'none'"
CLUSTER_SRC = {"cluster", "lab"}
LEDGER_SRC = {"ledger", "lab"}


class Lab:
    def __init__(self, cfg: Config, cluster=None, ledger=None, hub: Optional[EventHub] = None,
                 supervise: bool = True) -> None:
        self.cfg = cfg
        self.hub = hub or EventHub(max_subscribers=cfg.max_sse, per_ip=cfg.max_sse_per_ip)
        self.cluster = cluster
        self.ledger = ledger
        self.supervise = supervise
        self.read_bucket = TokenBucket(cfg.read_burst, cfg.read_rate)
        self.action_bucket = TokenBucket(cfg.action_burst, cfg.action_rate)
        self.destructive = Cooldown(cfg.destructive_cooldown)
        self.write_cd = Cooldown(cfg.write_cooldown)
        self.reset_cd = Cooldown(cfg.reset_interval)
        self.scan_limits = ScanLimits(cfg.scan_min_gap, cfg.scan_per_hour, cfg.scan_cells_per_hour)
        self.started_at = time.time()
        self.snapshot: Dict[str, Any] = {}
        self._tasks = []
        self._resetting = False

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self.cluster is None:
            from .jobcluster import JobCluster
            self.cluster = JobCluster(self.cfg, self.hub)
        if self.ledger is None:
            from .ledger import LedgerCluster
            self.ledger = LedgerCluster(self.cfg, self.hub)
        self.cfg.run_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.gather(self.cluster.start(), self.ledger.start())
        self.hub.publish("lab", "controller_started", area="demo")
        if self.supervise:
            self._tasks = [asyncio.create_task(self._tick_loop()), asyncio.create_task(self._disk_loop())]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await asyncio.gather(self.cluster.stop(), self.ledger.stop(), return_exceptions=True)

    async def tick(self) -> None:
        now = time.time()
        if not self._resetting:
            self.cluster.monitor(now)
            await self.ledger.monitor(now)
            await asyncio.gather(self.cluster.refresh(), self.ledger.refresh(now), return_exceptions=True)
            await self.cluster.maybe_abandon(now)
        self.snapshot = self.build_snapshot(time.time())
        if self.hub.subs:
            self.hub.publish("lab", "snapshot", keep=False, **self.snapshot)

    async def _tick_loop(self) -> None:
        while True:
            t0 = time.monotonic()
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as ex:   # never let supervision die
                self.hub.publish("lab", "controller_error", area="demo", error=type(ex).__name__)
            await asyncio.sleep(max(0.2, 1.0 - (time.monotonic() - t0)))

    async def _disk_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            try:
                size = await asyncio.get_running_loop().run_in_executor(None, dir_size, self.cfg.run_dir)
                if size > self.cfg.run_dir_cap_bytes:
                    await self.reset_all(f"automatic reset: data directories reached {size // (1024 * 1024)} MB")
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

    async def reset_all(self, reason: str) -> None:
        self._resetting = True
        try:
            async with self.cluster.lock:
                await self.cluster.rotate(reason)
            await self.ledger.reset(reason)
        finally:
            self._resetting = False
        self.hub.publish("lab", "demo_reset", area="demo", reason=reason)

    def build_snapshot(self, now: float) -> Dict[str, Any]:
        return {"now": round(now, 3), "cluster": self.cluster.snapshot(now), "ledger": self.ledger.snapshot(now),
                "guards": {"destructive_cooldown_s": round(self.destructive.remaining(now), 1),
                           "write_cooldown_s": round(self.write_cd.remaining(now), 1),
                           "reset_available_in_s": round(self.reset_cd.remaining(now), 1),
                           "resetting": self._resetting},
                "viewers": len(self.hub.subs)}

    # ------------------------------------------------------------------ helpers
    def ip(self, request: web.Request) -> str:
        peer = request.remote
        return client_ip(request.headers, peer, self.cfg.trust_proxy)

    async def body(self, request: web.Request) -> Dict[str, Any]:
        if not request.body_exists:
            return {}
        try:
            b = await request.json()
        except Exception:
            raise BadRequest("the body must be JSON")
        if not isinstance(b, dict):
            raise BadRequest("the body must be a JSON object")
        return b

    async def action(self, request: web.Request, fn: Callable[[], Awaitable[Dict[str, Any]]],
                     cooldown: Optional[Cooldown] = None) -> web.Response:
        now = time.monotonic()
        ok, wait = self.action_bucket.take(self.ip(request), now)
        if not ok:
            return jerr(429, "too many actions from your address: wait a little", retry_after_s=round(wait, 1))
        if self._resetting:
            return jerr(503, "the demo is being reset", retry_after_s=5)
        prev = cooldown.last if cooldown else None
        if cooldown:
            left = cooldown.try_mark(time.time())
            if left > 0:
                return jerr(429, f"cooling down: one such action every {cooldown.period:.0f} s for everybody",
                            retry_after_s=round(left, 1), cooldown=True)
        try:
            res = await fn()
        except ActionError as e:
            if cooldown:
                cooldown.last = prev
            return jerr(e.status, e.message, **e.extra)
        except (UpstreamError, aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            if cooldown:
                cooldown.last = prev
            return jerr(503, "the demo processes did not answer in time; try again in a moment",
                        detail=type(e).__name__)
        return web.json_response(res)


def jerr(status: int, message: str, **extra) -> web.Response:
    resp = web.json_response({"ok": False, "error": message, **extra}, status=status)
    if "retry_after_s" in extra:
        resp.headers["Retry-After"] = str(max(1, int(round(float(extra["retry_after_s"]) + 0.49))))
    return resp


def build_app(lab: Lab, static_dir=None) -> web.Application:
    cfg = lab.cfg
    site = StaticSite(static_dir or cfg.static_dir)

    @web.middleware
    async def guard(request: web.Request, handler):
        api = request.path.startswith("/lab-api/")
        if api:
            if request.method == "POST":
                if not request.content_type.startswith("application/json"):
                    return jerr(415, "send JSON (Content-Type: application/json)")
                if request.headers.get("Sec-Fetch-Site") == "cross-site":
                    return jerr(403, "cross-site requests are not accepted")
            elif request.method in ("GET", "HEAD"):
                ok, wait = lab.read_bucket.take(lab.ip(request), time.monotonic())
                if not ok:
                    return jerr(429, "too many requests from your address", retry_after_s=round(wait, 1))
            else:
                return jerr(405, "method not allowed")
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            if api and ex.status >= 400:
                resp = jerr(ex.status, ex.reason or "error")
            else:
                raise
        except Exception:
            if not api:
                raise
            resp = jerr(500, "internal error")
        if not resp.prepared:
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
            if api:
                resp.headers["Cache-Control"] = "no-store"
                resp.headers.setdefault("Content-Security-Policy", API_CSP)
        return resp

    app = web.Application(middlewares=[guard], client_max_size=16 * 1024)
    r = app.router

    # ------------------------------------------------------------------ reads
    async def health(request):
        return web.json_response({"ok": True, "uptime_s": round(time.time() - lab.started_at, 1),
                                  "cluster": lab.cluster.health(), "ledger": lab.ledger.health(),
                                  "events": lab.hub.stats()})

    async def state(request):
        return web.json_response(lab.snapshot or lab.build_snapshot(time.time()))

    async def cluster_state(request):
        return web.json_response((lab.snapshot or lab.build_snapshot(time.time()))["cluster"])

    async def ledger_state(request):
        return web.json_response((lab.snapshot or lab.build_snapshot(time.time()))["ledger"])

    async def job(request):
        jid = request.match_info["jid"]
        d = lab.cluster.details.get(jid) if len(jid) <= 40 else None
        if d is None:
            return jerr(404, "unknown job (only this generation's jobs are kept)")
        return web.json_response(d)

    async def tasks(request):
        try:
            return web.json_response(await lab.cluster.task_grid(time.time()))
        except Exception:
            return jerr(503, "the coordinator is not answering yet")

    async def entries(request):
        try:
            limit = bounded_int(request.query.get("limit"), 1, 50, default=20)
        except ValueError as e:
            return jerr(400, f"limit {e}")
        try:
            return web.json_response(await lab.ledger.entries(limit))
        except ActionError as e:
            return jerr(e.status, e.message)
        except Exception:
            return jerr(503, "no replica answered")

    async def audit_get(request):
        return web.json_response(lab.ledger.last_audit or {"ok": None, "message": "no audit has run yet"})

    async def events(request, flt=None):
        sub = lab.hub.subscribe(lab.ip(request), flt)
        if sub is None:
            return jerr(429, "too many live connections; close another tab of this page")
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform",
                                           "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff",
                                           "Content-Security-Policy": API_CSP})
        try:
            await resp.prepare(request)
            await resp.write(b"retry: 2000\n\n")
            last = request.headers.get("Last-Event-ID") or request.query.get("since")
            try:
                since = bounded_int(last, 0, 10 ** 12) if last is not None else None
            except ValueError:
                since = None
            backlog = lab.hub.recent(since, flt) if since is not None else lab.hub.history(flt)
            for ev in backlog:
                await resp.write(sse_frame(ev))
            if lab.snapshot:
                await resp.write(sse_frame({"id": lab.hub.seq, "t": lab.snapshot.get("now"), "src": "lab",
                                            "type": "snapshot", **lab.snapshot}))
            while True:
                try:
                    ev = await asyncio.wait_for(sub.queue.get(), 15)
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
                    continue
                await resp.write(sse_frame(ev))
                if sub.drops > 300:
                    break      # too slow: the browser reconnects with Last-Event-ID and replays from the buffer
        except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            lab.hub.unsubscribe(sub)
        return resp

    # ------------------------------------------------------------------ actions: cluster
    async def submit(request):
        async def go():
            b = await lab.body(request)
            try:
                policy = one_of(b.get("policy"), {"affinity", "queue", "lpt", "ring", "tile"}, default="affinity")
                steal = one_of(b.get("steal"), {"half", "bucket"}, default="half")
            except ValueError as e:
                raise BadRequest(f"policy {e}")
            return await lab.cluster.submit(policy, steal)
        return await lab.action(request, go)

    async def worker_action(request):
        wid, act = request.match_info["wid"], request.match_info["act"]
        if wid not in lab.cluster.ids:
            return jerr(404, "unknown worker")
        if act == "kill":
            return await lab.action(request, lambda: lab.cluster.kill_worker(wid), lab.destructive)
        if act == "restart":
            return await lab.action(request, lambda: lab.cluster.restart_worker(wid), lab.destructive)
        return jerr(404, "unknown action")

    async def coord_kill(request):
        return await lab.action(request, lab.cluster.kill_coordinator, lab.destructive)

    # ------------------------------------------------------------------ map scans
    async def scan(request):
        async def go():
            b = await lab.body(request)
            plan = plan_scan(b.get("bbox"), lab.cluster.model_tag, cfg.scan_year)
            ip = lab.ip(request)
            lab.scan_limits.check_address(ip, time.time())
            res = await lab.cluster.submit_scan(plan, lambda n: lab.scan_limits.check_budget(n, time.time()))
            lab.scan_limits.record(ip, int(res.get("fresh_cells", 0)), time.time())
            return res
        return await lab.action(request, go)

    async def scan_cells(request):
        jid = request.match_info["jid"]
        if len(jid) > 40:
            return jerr(404, "unknown scan")
        try:
            return web.json_response(await lab.cluster.scan_cells(jid, time.time()))
        except ActionError as e:
            return jerr(e.status, e.message)
        except Exception:
            return jerr(503, "the coordinator is not answering yet")

    # ------------------------------------------------------------------ actions: ledger
    async def node_action(request):
        nid, act = request.match_info["nid"], request.match_info["act"]
        if nid not in lab.ledger.node_ids:
            return jerr(404, "unknown replica")
        if act == "kill":
            return await lab.action(request, lambda: lab.ledger.kill(nid), lab.destructive)
        if act in ("start", "restart"):
            return await lab.action(request, lambda: lab.ledger.start_node(nid, restart=act == "restart"), lab.destructive)
        return jerr(404, "unknown action")

    async def write(request):
        async def go():
            b = await lab.body(request)
            try:
                n = bounded_int(b.get("n"), 1, cfg.write_max, default=10)
            except ValueError as e:
                raise BadRequest(f"n {e}")
            return await lab.ledger.write(n)
        return await lab.action(request, go, lab.write_cd)

    async def tamper(request):
        async def go():
            b = await lab.body(request)
            node = b.get("node")
            if node is not None and node not in lab.ledger.node_ids:
                raise BadRequest("unknown replica")
            return await lab.ledger.tamper_follower(node)
        return await lab.action(request, go, lab.destructive)

    async def audit_post(request):
        async def go():
            rep = await lab.ledger.audit()
            return {**rep, "message": ("no divergence: every replica holds the same content" if rep.get("ok") else
                                       f"tampering found on {', '.join(rep.get('tampered_replicas') or []) or 'a replica'}")}
        return await lab.action(request, go)

    async def reset(request):
        async def go():
            await lab.reset_all("reset from the page")
            return {"ok": True, "message": "Fresh coordinator data directory, fresh workers and a new ledger genesis."}
        return await lab.action(request, go, lab.reset_cd)

    r.add_get("/lab-api/health", health)
    r.add_get("/lab-api/state", state)
    async def all_events(request):
        return await events(request, None)

    async def cluster_events(request):
        return await events(request, CLUSTER_SRC)

    async def ledger_events(request):
        return await events(request, LEDGER_SRC)

    r.add_get("/lab-api/events", all_events)
    r.add_get("/lab-api/cluster/state", cluster_state)
    r.add_get("/lab-api/cluster/events", cluster_events)
    r.add_get("/lab-api/cluster/jobs/{jid}", job)
    r.add_get("/lab-api/cluster/tasks", tasks)
    r.add_post("/lab-api/cluster/jobs", submit)
    r.add_post("/lab-api/cluster/workers/{wid}/{act}", worker_action)
    r.add_post("/lab-api/cluster/coordinator/kill", coord_kill)
    r.add_post("/lab-api/scan", scan)
    r.add_get("/lab-api/scan/{jid}/cells", scan_cells)
    r.add_get("/lab-api/ledger/state", ledger_state)
    r.add_get("/lab-api/ledger/events", ledger_events)
    r.add_get("/lab-api/ledger/entries", entries)
    r.add_get("/lab-api/ledger/audit", audit_get)
    r.add_post("/lab-api/ledger/audit", audit_post)
    r.add_post("/lab-api/ledger/nodes/{nid}/{act}", node_action)
    r.add_post("/lab-api/ledger/write", write)
    r.add_post("/lab-api/ledger/tamper", tamper)
    r.add_post("/lab-api/reset", reset)

    async def api_404(request):
        return jerr(404, "no such endpoint")
    r.add_route("*", "/lab-api/{tail:.*}", api_404)
    r.add_route("*", "/{tail:.*}", site.handle)
    return app
