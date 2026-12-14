"""The public API's bounds and guards, against fake supervisors (no processes are started here)."""

import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer

from lab.controller.app import Lab, build_app
from lab.controller.config import Config
from lab.controller.errors import Refused


class FakeCluster:
    ids = ["w00", "w01", "w02", "w03"]
    details = {"job-001-abc": {"id": "job-001-abc"}}

    def __init__(self):
        self.lock = asyncio.Lock()
        self.calls = []

    async def submit(self, policy, steal):
        self.calls.append(("submit", policy, steal))
        return {"ok": True, "message": "submitted"}

    async def kill_worker(self, wid):
        self.calls.append(("kill", wid))
        if wid == "w03":
            raise Refused("refused: at least one worker stays up")
        return {"ok": True, "message": f"killed {wid}"}

    async def restart_worker(self, wid):
        self.calls.append(("restart", wid))
        return {"ok": True}

    async def kill_coordinator(self):
        self.calls.append(("kill_coordinator",))
        return {"ok": True}

    async def rotate(self, reason):
        self.calls.append(("rotate", reason))

    def health(self):
        return {"coordinator_alive": True}

    async def task_grid(self, now):
        return {"job": "job-001-abc", "keys": ["a" * 12, "b" * 12], "s": "dl", "w": [0, 2], "r": [1]}

    def snapshot(self, now):
        return {"workers": []}


class FakeLedger:
    node_ids = ["n1", "n2", "n3"]
    last_audit = None

    def __init__(self):
        self.calls = []

    async def write(self, n):
        self.calls.append(("write", n))
        return {"ok": True, "accepted": n}

    async def kill(self, nid):
        self.calls.append(("kill", nid))
        return {"ok": True}

    async def start_node(self, nid, restart=False):
        self.calls.append(("start", nid, restart))
        return {"ok": True}

    async def tamper_follower(self, nid):
        self.calls.append(("tamper", nid))
        return {"ok": True}

    async def audit(self, force=False):
        return {"ok": True, "tampered_replicas": []}

    async def entries(self, limit):
        return {"entries": [], "limit": limit}

    async def reset(self, reason):
        self.calls.append(("reset", reason))

    def health(self):
        return {"launcher_alive": True}

    def snapshot(self, now):
        return {"nodes": []}


def run(coro_fn, **cfg_kw):
    async def main():
        cfg = Config(**{"destructive_cooldown": 3.0, "action_burst": 50, "action_rate": 1.0, **cfg_kw})
        lab = Lab(cfg, cluster=FakeCluster(), ledger=FakeLedger(), supervise=False)
        app = build_app(lab, static_dir=cfg.root / "lab" / "tests")
        async with TestClient(TestServer(app)) as client:
            await coro_fn(client, lab)
    asyncio.run(main())


async def post(client, path, body=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    r = await client.post(path, data=json.dumps(body if body is not None else {}), headers=h)
    return r.status, await r.json()


def test_bounds_on_inputs():
    async def t(client, lab):
        assert (await post(client, "/lab-api/ledger/write", {"n": 51}))[0] == 400
        assert (await post(client, "/lab-api/ledger/write", {"n": 0}))[0] == 400
        assert (await post(client, "/lab-api/ledger/write", {"n": "1; rm -rf /"}))[0] == 400
        assert (await post(client, "/lab-api/cluster/jobs", {"policy": "fifo"}))[0] == 400
        assert (await post(client, "/lab-api/cluster/workers/w99/kill"))[0] == 404
        assert (await post(client, "/lab-api/ledger/nodes/n9/kill"))[0] == 404
        assert (await post(client, "/lab-api/cluster/workers/w00/explode"))[0] == 404
        assert (await post(client, "/lab-api/ledger/tamper", {"node": "../n1"}))[0] == 400
        r = await client.get("/lab-api/ledger/entries?limit=500")
        assert r.status == 400
        assert (await post(client, "/lab-api/ledger/write", {"n": 50}))[0] == 200
        assert ("write", 50) in lab.ledger.calls
        assert (await post(client, "/lab-api/cluster/jobs", {"policy": "lpt"}))[0] == 200
        assert ("submit", "lpt", "half") in lab.cluster.calls
    run(t)


def test_posts_must_be_json_and_same_site():
    async def t(client, lab):
        r = await client.post("/lab-api/reset", data="x=1", headers={"Content-Type": "application/x-www-form-urlencoded"})
        assert r.status == 415
        assert (await post(client, "/lab-api/reset", headers={"Sec-Fetch-Site": "cross-site"}))[0] == 403
        r = await client.put("/lab-api/reset", data="{}", headers={"Content-Type": "application/json"})
        assert r.status == 405
        assert ("reset" not in [c[0] for c in lab.ledger.calls])
    run(t)


def test_destructive_actions_share_a_cooldown_and_refusals_do_not_spend_it():
    async def t(client, lab):
        s, b = await post(client, "/lab-api/cluster/workers/w03/kill")      # refused by the cluster
        assert s == 409 and "at least one" in b["error"]
        s, b = await post(client, "/lab-api/cluster/workers/w00/kill")      # so the cooldown is still free
        assert s == 200
        s, b = await post(client, "/lab-api/ledger/nodes/n1/kill")          # any destructive action
        assert s == 429 and b["cooldown"] and 0 < b["retry_after_s"] <= 3
        lab.destructive.last -= 3.1
        assert (await post(client, "/lab-api/ledger/nodes/n1/kill"))[0] == 200
    run(t)


def test_reset_at_most_once_a_minute():
    async def t(client, lab):
        assert (await post(client, "/lab-api/reset"))[0] == 200
        s, b = await post(client, "/lab-api/reset")
        assert s == 429 and b["retry_after_s"] > 50
        assert [c[0] for c in lab.ledger.calls].count("reset") == 1
    run(t)


def test_per_address_rate_limit():
    async def t(client, lab):
        codes = [(await post(client, "/lab-api/ledger/audit"))[0] for _ in range(5)]
        assert codes[:3] == [200, 200, 200] and codes[3] == 429
        # another address (behind the trusted proxy) is not affected
        s, _ = await post(client, "/lab-api/ledger/audit", headers={"X-Real-IP": "198.51.100.7"})
        assert s == 200
    run(t, action_burst=3, action_rate=0.01, trust_proxy=True)


def test_reads_and_unknown_paths():
    async def t(client, lab):
        r = await client.get("/lab-api/health")
        assert r.status == 200 and (await r.json())["ok"] is True
        assert r.headers["Cache-Control"] == "no-store"
        assert "default-src 'none'" in r.headers["Content-Security-Policy"]
        r = await client.get("/lab-api/cluster/jobs/job-001-abc")
        assert r.status == 200
        r = await client.get("/lab-api/cluster/jobs/" + "x" * 60)
        assert r.status == 404
        r = await client.get("/lab-api/nope")
        assert r.status == 404
        r = await client.get("/lab-api/cluster/tasks")
        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
        g = await r.json()
        assert len(g["s"]) == len(g["keys"]) == len(g["w"])
    run(t)
