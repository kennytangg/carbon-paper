"""In-process cluster for tests: real aiohttp servers on localhost, one event loop, crash = drop all
in-memory state and reload from disk."""

from __future__ import annotations

import asyncio
import socket
import time
from typing import Dict, List, Optional, Tuple

from aiohttp import web

from distributed.ledger.cluster import make_cluster
from distributed.ledger.server import LedgerNode, build_app


def free_ports(n: int) -> List[int]:
    socks, ports = [], []
    for _ in range(n):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        ports.append(s.getsockname()[1])
        socks.append(s)
    for s in socks:
        s.close()
    return ports


class InProcCluster:
    def __init__(self, tmp, n: int, model_owners: int = 3, profile: str = "test") -> None:
        self.cfg = make_cluster(tmp, n, profile=profile, model_owners=model_owners, ports=free_ports(n))
        self.nodes: Dict[str, LedgerNode] = {}
        self.runners: Dict[str, web.AppRunner] = {}
        self.leaders: List[Tuple[int, str]] = []   # every (term, node) that became leader

    async def start(self, nid: str) -> None:
        node = LedgerNode(self.cfg, nid, admin=True, allow_tamper=True)
        orig = node.raft.on_event

        def hook(ev, orig=orig, nid=nid):
            if ev.get("type") == "role" and ev.get("role") == "leader":
                self.leaders.append((ev["term"], nid))
            orig(ev)
        node.raft.on_event = hook
        runner = web.AppRunner(build_app(node), access_log=None, shutdown_timeout=0.1)
        await runner.setup()
        host, port = self.cfg.listen(nid)
        await web.TCPSite(runner, host, port).start()
        await node.start()
        self.nodes[nid] = node
        self.runners[nid] = runner

    async def crash(self, nid: str) -> None:
        node, runner = self.nodes.pop(nid), self.runners.pop(nid)
        await node.stop()
        await runner.cleanup()

    async def start_all(self) -> None:
        for nid in self.cfg.node_ids:
            await self.start(nid)

    async def stop_all(self) -> None:
        for nid in list(self.nodes):
            await self.crash(nid)

    async def wait_leader(self, timeout: float = 15.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            leaders = [n for n, x in self.nodes.items() if x.raft.role == "leader"]
            if len(leaders) == 1:
                lt = self.nodes[leaders[0]].raft.current_term
                if all(x.raft.current_term <= lt for x in self.nodes.values()):
                    return leaders[0]
            await asyncio.sleep(0.02)
        raise TimeoutError("no leader")

    async def wait_converged(self, timeout: float = 15.0) -> None:
        """All live nodes have the leader's whole log committed and applied."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                ld = self.nodes[await self.wait_leader(timeout=1.0)]
            except TimeoutError:
                continue
            last = ld.raft.last_index()
            if ld.raft.commit_index == last and all(
                    x.raft.last_index() == last and x.raft.commit_index == last and x.raft.last_applied == last
                    for x in self.nodes.values()):
                return
            await asyncio.sleep(0.05)
        raise TimeoutError("cluster did not converge")
