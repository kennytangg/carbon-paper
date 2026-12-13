"""
Run a ledger cluster as separate OS processes, or generate a docker-compose deployment.

  python -m distributed.ledger.launcher init --dir runs/demo --nodes 3            # keys + cluster.json
  python -m distributed.ledger.launcher up --dir runs/demo --control-port 7100    # N processes + control API
  python -m distributed.ledger.launcher compose --dir runs/docker3 --nodes 3      # docker-compose.yml

Control API of `up` (what a demo dashboard calls; kills are real SIGKILLs of real processes):
  GET  /cluster                           nodes (url, pid, alive) and recent actions
  GET  /cluster/status                    /status of every node, null if unreachable
  POST /cluster/nodes/{id}/kill           SIGKILL (TerminateProcess on Windows)
  POST /cluster/nodes/{id}/start
  POST /cluster/nodes/{id}/restart        kill then start
  POST /cluster/nodes/{id}/tamper         {"op": "flip"|"set"|"swap", "index": i, ...}; needs --allow-tamper
  GET  /cluster/audit[?offline=1]         audit over HTTP, or straight from the data directories
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

from .cluster import PROFILES, load_cluster, make_cluster

REPO_ROOT = Path(__file__).resolve().parents[2]


class ProcessCluster:
    def __init__(self, cluster_path, extra_args: Optional[List[str]] = None, python: str = sys.executable,
                 per_node_args: Optional[Dict[str, List[str]]] = None) -> None:
        self.cfg = load_cluster(cluster_path)
        self.python = python
        self.extra = list(extra_args or [])
        self.per_node = per_node_args or {}
        self.procs: Dict[str, subprocess.Popen] = {}
        self.log_dir = self.cfg.path.parent / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.actions: List[Dict] = []

    def alive(self, nid: str) -> bool:
        p = self.procs.get(nid)
        return p is not None and p.poll() is None

    def start(self, nid: str) -> None:
        if self.alive(nid):
            return
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUNBUFFERED"] = "1"
        cmd = [self.python, "-m", "distributed.ledger.server", "--cluster", str(self.cfg.path), "--id", nid,
               *self.extra, *self.per_node.get(nid, [])]
        logf = open(self.log_dir / f"{nid}.log", "ab")
        self.procs[nid] = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=str(REPO_ROOT), env=env)
        logf.close()
        self.actions.append({"ts": time.time(), "action": "start", "node": nid, "pid": self.procs[nid].pid})

    def kill(self, nid: str) -> Optional[float]:
        """SIGKILL the node. Returns the wall-clock time just before the signal was sent."""
        p = self.procs.get(nid)
        if p is None or p.poll() is not None:
            return None
        t = time.time()
        p.kill()
        p.wait()
        self.actions.append({"ts": t, "action": "kill", "node": nid, "pid": p.pid})
        return t

    def restart(self, nid: str) -> None:
        self.kill(nid)
        self.start(nid)

    def start_all(self) -> None:
        for nid in self.cfg.node_ids:
            self.start(nid)

    def kill_all(self) -> None:
        for nid in self.cfg.node_ids:
            self.kill(nid)

    def pids(self) -> Dict[str, Optional[int]]:
        return {nid: (self.procs[nid].pid if self.alive(nid) else None) for nid in self.cfg.node_ids}


async def wait_for_leader(urls: Dict[str, str], timeout: float = 20.0, exclude=()) -> Optional[Dict]:
    """Poll /status until exactly one reachable node reports itself leader of the highest term."""
    import aiohttp
    deadline = time.monotonic() + timeout
    async with aiohttp.ClientSession() as s:
        while time.monotonic() < deadline:
            async def one(n, u):
                try:
                    async with s.get(f"{u}/status", timeout=aiohttp.ClientTimeout(total=0.5)) as r:
                        return await r.json()
                except Exception:
                    return None
            sts = [x for x in await asyncio.gather(*(one(n, u) for n, u in urls.items() if n not in exclude)) if x]
            leaders = [x for x in sts if x["role"] == "leader"]
            if leaders:
                top = max(leaders, key=lambda x: x["term"])
                if all(x["term"] <= top["term"] for x in sts):
                    return top
            await asyncio.sleep(0.02)
    return None


def control_app(pc: ProcessCluster, allow_tamper: bool, managed=None):
    from aiohttp import web
    import aiohttp
    from .audit import run_offline_audit, run_online_audit
    from . import tamper as tamper_mod

    r = web.RouteTableDef()

    @r.get("/cluster")
    async def cluster(request):
        return web.json_response({"nodes": {nid: {"url": pc.cfg.url(nid), "pid": pc.pids()[nid], "alive": pc.alive(nid)}
                                            for nid in pc.cfg.node_ids}, "actions": pc.actions[-100:]})

    @r.get("/cluster/status")
    async def cluster_status(request):
        async with aiohttp.ClientSession() as s:
            async def one(nid):
                try:
                    async with s.get(f"{pc.cfg.url(nid)}/status", timeout=aiohttp.ClientTimeout(total=0.5)) as resp:
                        return nid, await resp.json()
                except Exception:
                    return nid, None
            return web.json_response(dict(await asyncio.gather(*(one(n) for n in pc.cfg.node_ids))))

    @r.post("/cluster/nodes/{nid}/{action}")
    async def node_action(request):
        nid, action = request.match_info["nid"], request.match_info["action"]
        if nid not in pc.cfg.nodes or (managed and nid not in managed):
            return web.json_response({"ok": False, "error": "unknown node or not managed by this launcher"}, status=404)
        if action == "kill":
            t = pc.kill(nid)
            return web.json_response({"ok": True, "killed_at": t})
        if action == "start":
            pc.start(nid)
            return web.json_response({"ok": True, "pid": pc.pids()[nid]})
        if action == "restart":
            pc.restart(nid)
            return web.json_response({"ok": True, "pid": pc.pids()[nid]})
        if action == "tamper":
            if not allow_tamper:
                return web.json_response({"ok": False, "error": "start the launcher with --allow-tamper"}, status=403)
            body = await request.json()
            path = pc.cfg.data_dir(nid) / "log.jsonl"
            op = body.get("op", "flip")
            if op == "flip":
                out = tamper_mod.flip_hex(path, int(body["index"]), body.get("path", "req.body.predictions_sha256"))
            elif op == "set":
                out = tamper_mod.set_field(path, int(body["index"]), body["path"], body["value"])
            elif op == "swap":
                out = tamper_mod.swap_entries(path, int(body["i"]), int(body["j"]))
            else:
                return web.json_response({"ok": False, "error": f"unknown op {op}"}, status=400)
            pc.actions.append({"ts": time.time(), "action": "tamper", "node": nid, **{k: v for k, v in body.items()}})
            return web.json_response({"ok": True, **out})
        return web.json_response({"ok": False, "error": f"unknown action {action}"}, status=400)

    @r.get("/cluster/audit")
    async def cluster_audit(request):
        if request.query.get("offline") == "1":
            rep = await run_offline_audit({n: pc.cfg.data_dir(n) for n in pc.cfg.node_ids}, pc.cfg.genesis)
        else:
            rep = await run_online_audit(pc.cfg.urls(), pc.cfg.genesis)
        return web.json_response(rep)

    @web.middleware
    async def cors(request, handler):
        resp = web.Response(status=204) if request.method == "OPTIONS" else await handler(request)
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return resp

    app = web.Application(middlewares=[cors])
    app.add_routes(r)
    return app


def cmd_up(args) -> None:
    from aiohttp import web
    run_dir = Path(args.dir)
    extra = []
    if args.admin or args.allow_tamper:
        extra.append("--admin")
    if args.allow_tamper:
        extra.append("--allow-tamper")
    if args.audit_interval:
        extra += ["--audit-interval", str(args.audit_interval)]
    pc = ProcessCluster(run_dir / "cluster.json", extra_args=extra)
    mine = args.nodes.split(",") if args.nodes else pc.cfg.node_ids
    for nid in mine:
        pc.start(nid)
    print(f"started {len(mine)} of {len(pc.cfg.node_ids)} nodes: { {n: pc.pids()[n] for n in mine} }")

    async def main():
        runner = web.AppRunner(control_app(pc, args.allow_tamper, set(mine)), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, args.control_host, args.control_port).start()
        print(f"control API on http://{args.control_host}:{args.control_port}/cluster  (Ctrl-C stops everything)")
        leader = await wait_for_leader(pc.cfg.urls(), timeout=60)
        print("leader:", leader and leader["id"], "term", leader and leader["term"], flush=True)
        try:
            while True:
                await asyncio.sleep(3600)
        finally:
            await runner.cleanup()

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    finally:
        pc.kill_all()


COMPOSE_NODE = """  {nid}:
    build: {build_ctx}
    image: carbon-ledger:latest
    container_name: ledger-{nid}
    hostname: {nid}
    cap_add: [NET_ADMIN]
    environment:
      NETEM_DELAY_MS: "${{NETEM_DELAY_MS:-0}}"
      NETEM_JITTER_MS: "${{NETEM_JITTER_MS:-0}}"
    command: ["--cluster", "/run/cluster.json", "--id", "{nid}", "--data-dir", "/data", "--admin"]
    volumes:
      - ./cluster.json:/run/cluster.json:ro
      - data_{nid}:/data
    ports:
      - "{host_port}:{port}"
    networks: [ledger]
"""


def cmd_compose(args) -> None:
    run_dir = Path(args.dir)
    hosts = [f"n{i + 1}" for i in range(args.nodes)]
    cfg = make_cluster(run_dir, args.nodes, base_port=args.port, node_hosts=hosts, listen_host="0.0.0.0",
                       profile=args.profile, model_owners=args.model_owners)
    # Host-side view of the same cluster (published ports) for clients and benchmarks on the host.
    host_raw = json.loads(cfg.path.read_text())
    for i, nid in enumerate(hosts):
        host_raw["nodes"][nid] = {"url": f"http://127.0.0.1:{args.host_port + i}", "listen": f"0.0.0.0:{args.port}"}
    (run_dir / "cluster.host.json").write_text(json.dumps(host_raw, indent=2) + "\n")
    build_ctx = os.path.relpath(Path(__file__).resolve().parent, run_dir.resolve()).replace("\\", "/")
    body = "services:\n" + "".join(COMPOSE_NODE.format(nid=nid, build_ctx=build_ctx, port=args.port,
                                                         host_port=args.host_port + i) for i, nid in enumerate(hosts))
    body += "networks:\n  ledger: {}\nvolumes:\n" + "".join(f"  data_{nid}: {{}}\n" for nid in hosts)
    (run_dir / "docker-compose.yml").write_text(body)
    print(f"wrote {run_dir / 'docker-compose.yml'}, cluster.json (container view), cluster.host.json (host view)")


def main() -> None:
    ap = argparse.ArgumentParser(description="Blind ledger cluster launcher")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--dir", required=True)
    i.add_argument("--nodes", type=int, default=3)
    i.add_argument("--base-port", type=int, default=7101)
    i.add_argument("--host", default="127.0.0.1")
    i.add_argument("--profile", choices=sorted(PROFILES), default="lan")
    i.add_argument("--model-owners", type=int, default=16)
    u = sub.add_parser("up")
    u.add_argument("--dir", required=True)
    u.add_argument("--control-host", default="127.0.0.1")
    u.add_argument("--control-port", type=int, default=7100)
    u.add_argument("--admin", action="store_true")
    u.add_argument("--allow-tamper", action="store_true")
    u.add_argument("--audit-interval", type=float, default=0.0)
    u.add_argument("--nodes", default="", help="comma-separated subset to run here (replicas on several machines)")
    c = sub.add_parser("compose")
    c.add_argument("--dir", required=True)
    c.add_argument("--nodes", type=int, default=3)
    c.add_argument("--port", type=int, default=7101)
    c.add_argument("--host-port", type=int, default=7101)
    c.add_argument("--profile", choices=sorted(PROFILES), default="lan")
    c.add_argument("--model-owners", type=int, default=16)
    args = ap.parse_args()
    if args.cmd == "init":
        cfg = make_cluster(args.dir, args.nodes, args.base_port, args.host, profile=args.profile,
                           model_owners=args.model_owners)
        print(f"wrote {cfg.path} ({len(cfg.node_ids)} nodes, {len(cfg.genesis['parties'])} parties, "
              f"genesis {cfg.genesis_hash[:16]})")
    elif args.cmd == "up":
        cmd_up(args)
    else:
        cmd_compose(args)


if __name__ == "__main__":
    main()
