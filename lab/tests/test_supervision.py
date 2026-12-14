"""
Process supervision with real OS processes (about a minute): the controller's guards around kills, auto-heal of
workers and replicas, coordinator restart with WAL replay, leader failover, majority-down healing, tamper + audit.
"""

import asyncio
import random
import socket
import time

import pytest

from lab.controller.app import Lab
from lab.controller.config import Config
from lab.controller.errors import Refused

from .conftest import free_ports


def consecutive_free(n: int) -> int:
    for _ in range(200):
        base = random.randint(21000, 39000)
        try:
            socks = []
            for p in range(base, base + n):
                s = socket.socket()
                s.bind(("127.0.0.1", p))
                socks.append(s)
            for s in socks:
                s.close()
            return base
        except OSError:
            for s in socks:
                s.close()
    raise RuntimeError("no free port range")


def config(tmp_path) -> Config:
    coord, ctl = free_ports(2)
    return Config(run_dir=tmp_path / "runs", coord_port=coord, ledger_control_port=ctl,
                  ledger_base_port=consecutive_free(3), heal_after=2.0, majority_heal_after=1.5,
                  coord_restart_delay=0.5, task_limit=12, time_scale=0.004, fresh_workers_per_job=False,
                  tamper_reset_after=600)


async def until(pred, timeout: float, step: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if asyncio.iscoroutine(v):
            v = await v
        if v:
            return v
        await asyncio.sleep(step)
    raise AssertionError("condition not met in time")


def test_job_cluster_supervision(tmp_path):
    async def main():
        lab = Lab(config(tmp_path))
        await lab.start()
        c = lab.cluster
        try:
            def workers_alive(n):
                st = c.state or {}
                return sum(1 for w in st.get("workers", []) if w["alive"]) == n
            await until(lambda: workers_alive(4), 20)

            # a SIGKILLed worker is detected by the coordinator, then restarted by the controller
            old_pid = c.workers["w01"].pid
            r = await c.kill_worker("w01")
            assert r["ok"] and not c.workers["w01"].alive()
            await until(lambda: any(w["id"] == "w01" and not w["alive"] for w in (c.state or {}).get("workers", [])), 6)
            await until(lambda: c.workers["w01"].alive(), 6)
            assert c.workers["w01"].pid != old_pid
            await until(lambda: workers_alive(4), 10)

            # the last worker can never be killed
            for w in ("w00", "w01", "w02"):
                await c.kill_worker(w)
            with pytest.raises(Refused):
                await c.kill_worker("w03")
            for w in ("w00", "w01", "w02"):
                await c.restart_worker(w)
            await until(lambda: workers_alive(4), 10)

            # a job runs to completion through a coordinator SIGKILL; the restart replays the WAL
            sub = await c.submit("affinity")
            await until(lambda: c.active_job() == sub["job_id"], 5)
            await c.kill_coordinator()
            with pytest.raises(Refused):
                await c.kill_coordinator()
            await until(lambda: c.coord.alive() and c.coord_restart_at is None, 10)
            await until(lambda: ((c.state or {}).get("coordinator") or {}).get("boot", {}).get("replayed_records", 0) > 0, 10)
            await until(lambda: (c.details.get(sub["job_id"]) or {}).get("state") == "finished", 60)
            d = c.details[sub["job_id"]]
            assert d["done"] == d["n_tasks"] and d["failed"] == 0
            assert d["counters"]["duplicate_conflicts"] == 0
            assert any(k["target"] == "coordinator" and k.get("downtime_s") for k in d["kills"])
            # the task grid of a finished job: every task stored, each by a known worker
            await c.refresh()
            g = await c.task_grid(time.time() + 5)
            assert g["job"] == sub["job_id"] and len(g["keys"]) == len(g["s"]) == d["n_tasks"]
            assert g["s"] == "d" * d["n_tasks"] and min(g["w"]) >= 0
            want = {"worker_killed", "worker_dead", "auto_heal", "coordinator_killed", "coordinator_ready", "job_done"}
            await until(lambda: want <= {e["type"] for e in lab.hub.buffer}, 5)
        finally:
            await lab.stop()
        assert not c.coord.alive() and not any(p.alive() for p in c.workers.values())
    asyncio.run(main())


def test_ledger_supervision(tmp_path):
    async def main():
        lab = Lab(config(tmp_path))
        await lab.start()
        L = lab.ledger
        try:
            await until(lambda: L.leader(), 20)
            w = await L.write(6)
            assert w["accepted"] == 6 and w["failed"] == 0

            # kill the leader: a follower wins a later term and the failover is measured
            old = L.leader()
            term = L.status[old]["term"]
            await L.kill(old)
            await until(lambda: L.last_failover is not None, 10)
            assert L.last_failover["old"] == old and L.last_failover["term"] > term and L.last_failover["ms"] > 0
            await until(lambda: L.alive[old], 8)            # healed after heal_after

            # with a majority down, nothing commits, and the controller brings one replica back soon
            await until(lambda: all(L.alive.values()), 8)
            await until(lambda: L.leader(), 10)
            down = [n for n in L.node_ids if n != L.leader()][:1] + [L.leader()]
            await L.kill(down[0])
            await asyncio.sleep(0.2)
            await L.kill(down[1])
            with pytest.raises(Refused):
                await L.kill([n for n in L.node_ids if n not in down][0])
            await until(lambda: sum(L.alive.values()) >= 2, 8)
            await until(lambda: L.leader(), 10)

            # tamper with a follower: Raft keeps committing; the audit names the replica and the index
            await until(lambda: all(L.alive.values()), 10)
            t = await L.tamper_follower()
            assert t["node"] != L.leader()
            w2 = await L.write(4)
            assert w2["failed"] == 0
            rep = await L.audit(force=True)
            assert not rep["ok"] and rep["tampered_replicas"] == [t["node"]]
            assert any(f["index"] == t["index"] and f["replica"] == t["node"] for f in rep["findings"])
            with pytest.raises(Refused):
                await L.tamper_follower()
        finally:
            await lab.stop()
    asyncio.run(main())
