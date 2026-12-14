"""Map scans: box validation, the global grid and its blocks, the scan rate limits, the endpoints and the
per-block status (no processes and no Earth Engine here)."""

import asyncio
import json
import math

import pytest
from aiohttp.test_utils import TestClient, TestServer

from distributed.cluster.common import task_key
from lab.controller.app import Lab, build_app
from lab.controller.config import Config
from lab.controller.errors import BadRequest, Busy, RateLimited
from lab.controller.scan import BLOCK_DEG, CELL_DEG, ScanLimits, Scans, model_tag, plan_scan

from .test_api import FakeLedger

MODEL = "0123456789ab"
DANUM = [117.7860, 4.9580, 117.7932, 4.9652]          # 4 x 4 blocks = 8 x 8 cells


def code_of(fn):
    with pytest.raises(BadRequest) as ei:
        fn()
    return ei.value.extra.get("code")


# ---------------------------------------------------------------------------------------------- validation
@pytest.mark.parametrize("raw", [None, "117,4,118,5", [1, 2, 3], [1, 2, 3, 4, 5], [117.0, 4.9, "x", 5.0],
                                 [117.0, 4.9, True, 5.0], [117.0, float("nan"), 117.1, 5.0],
                                 [117.1, 4.9, 117.0, 5.0], [117.0, 5.0, 117.1, 4.9], [-181, 0, 1, 1]])
def test_malformed_boxes_are_refused(raw):
    assert code_of(lambda: plan_scan(raw, MODEL, 2024)) == "bad_bbox"


def test_outside_the_realm_and_too_big():
    assert code_of(lambda: plan_scan([10.0, 50.0, 10.004, 50.004], MODEL, 2024)) == "outside_realm"   # Europe
    assert code_of(lambda: plan_scan([93.990, 2.0, 93.9936, 2.0036], MODEL, 2024)) == "outside_realm"  # west edge
    assert code_of(lambda: plan_scan([117.0, 7.499, 117.0036, 7.5026], MODEL, 2024)) == "outside_realm"
    assert code_of(lambda: plan_scan([110.0, -1.0, 112.0, 1.0], MODEL, 2024)) == "too_big"
    # 12 cells wide after snapping to blocks
    w = 117.7860
    assert code_of(lambda: plan_scan([w, 4.958, w + 6 * BLOCK_DEG, 4.958 + BLOCK_DEG], MODEL, 2024)) == "too_big"


def test_sizes_from_two_to_ten_cells():
    p = plan_scan([117.79, 4.96, 117.79 + 1e-5, 4.96 + 1e-5], MODEL, 2024)    # a click: one block
    assert (p.nx, p.ny, len(p.blocks), p.n_cells) == (2, 2, 1, 4)
    w, s = 117.7860, 4.9580
    p = plan_scan([w, s, w + 5 * BLOCK_DEG, s + 5 * BLOCK_DEG], MODEL, 2024)
    assert (p.nx, p.ny, len(p.blocks), p.n_cells) == (10, 10, 25, 100)
    p = plan_scan([w, s, w + 2 * BLOCK_DEG, s + 3 * BLOCK_DEG], MODEL, 2024)
    assert (p.nx, p.ny) == (4, 6)
    assert 0.98 * 24 < p.area_ha() < 1.0 * 24


# ---------------------------------------------------------------------------------------------- grid
def test_the_same_box_gives_the_same_tasks_and_keys():
    a = plan_scan(DANUM, MODEL, 2024)
    b = plan_scan([x + 3e-5 for x in DANUM], MODEL, 2024)          # a slightly different drag snaps the same
    assert [x.key for x in a.blocks] == [x.key for x in b.blocks]
    assert a.bbox == b.bbox and (a.nx, a.ny) == (8, 8) and len(a.blocks) == 16
    assert len({x.key for x in a.blocks}) == 16
    # the key is the coordinator's: SHA-256 of the task as it arrives over JSON
    for blk in a.blocks:
        assert blk.key == task_key(json.loads(json.dumps(blk.task)))
    # another model or year never shares a key
    assert plan_scan(DANUM, "ffffffffffff", 2024).blocks[0].key != a.blocks[0].key
    assert plan_scan(DANUM, MODEL, 2023).blocks[0].key != a.blocks[0].key


def test_cells_are_global_aligned_and_blocks_hold_two_by_two():
    for box in (DANUM, [113.988, -1.846, 113.9952, -1.8388]):          # north and south of the equator
        p = plan_scan(box, MODEL, 2024)
        cells = {c["id"]: c for c in p.cells}
        assert len(cells) == p.n_cells
        for blk in p.blocks:
            t = blk.task
            assert t["sensor"] == "frozen" and t["plot_id"] == blk.id and t["year"] == 2024 and t["model"] == MODEL
            assert len(t["cells"]) == 4 and [c["id"] for c in t["cells"]] == blk.cells
            bw, bs, be, bn = blk.bbox
            assert math.isclose(be - bw, BLOCK_DEG, abs_tol=1e-9) and math.isclose(bn - bs, BLOCK_DEG, abs_tol=1e-9)
            assert math.isclose(bw / BLOCK_DEG, round(bw / BLOCK_DEG), abs_tol=1e-6)
            assert bw < t["lon"] < be and bs < t["lat"] < bn
            for c in t["cells"]:
                cw, cs, ce, cn = cells[c["id"]]["bbox"]
                i, j = (int(v) for v in c["id"][1:].split("_"))
                assert math.isclose(cw, i * CELL_DEG, abs_tol=1e-9) and math.isclose(cs, j * CELL_DEG, abs_tol=1e-9)
                assert math.isclose(c["lon"], (cw + ce) / 2, abs_tol=1e-9) and math.isclose(c["lat"], (cs + cn) / 2, abs_tol=1e-9)
                assert bw - 1e-9 <= cw and ce <= be + 1e-9 and bs - 1e-9 <= cs and cn <= bn + 1e-9
    # overlapping boxes share the blocks they have in common, so a shifted box partly comes from the store
    a = {b.key for b in plan_scan(DANUM, MODEL, 2024).blocks}
    shifted = [DANUM[0] + BLOCK_DEG, DANUM[1], DANUM[2] + BLOCK_DEG, DANUM[3]]
    b = {x.key for x in plan_scan(shifted, MODEL, 2024).blocks}
    assert len(a & b) == 12


def test_model_tag_names_the_exported_model(tmp_path):
    (tmp_path / "booster.txt").write_bytes(b"tree\r\n1\r\n")
    (tmp_path / "meta.json").write_bytes(b"{}")
    t1 = model_tag(tmp_path)
    (tmp_path / "booster.txt").write_bytes(b"tree\n1\n")       # same model with other line endings
    assert model_tag(tmp_path) == t1 and len(t1) == 12
    (tmp_path / "booster.txt").write_bytes(b"tree\n2\n")
    assert model_tag(tmp_path) != t1


# ---------------------------------------------------------------------------------------------- limits
def test_per_address_gap_and_hourly_cap():
    lim = ScanLimits(min_gap=20, per_hour=3, cells_per_hour=400)
    t = 1000.0
    lim.check_address("a", t)
    lim.record("a", 16, t)
    with pytest.raises(RateLimited) as ei:
        lim.check_address("a", t + 5)
    assert ei.value.extra["retry_after_s"] == 15.0 and ei.value.status == 429
    lim.check_address("b", t + 5)                                      # other addresses are not affected
    lim.record("a", 0, t + 21)
    lim.record("a", 0, t + 42)
    with pytest.raises(RateLimited) as ei:                              # 3 in the hour
        lim.check_address("a", t + 70)
    assert 3500 < ei.value.extra["retry_after_s"] <= 3600 - 70
    lim.check_address("a", t + 3601)                                    # the first one left the window


def test_shared_budget_counts_only_fresh_cells():
    lim = ScanLimits(min_gap=0, per_hour=100, cells_per_hour=100)
    t = 0.0
    lim.check_budget(64, t)
    lim.record("a", 64, t)
    lim.check_budget(0, t + 1)                                          # all from the store: always free
    lim.check_budget(36, t + 1)
    lim.record("b", 36, t + 600)
    with pytest.raises(RateLimited) as ei:
        lim.check_budget(4, t + 700)
    assert ei.value.extra["code"] == "budget" and ei.value.extra["cells_left"] == 0
    assert 2899 <= ei.value.extra["retry_after_s"] <= 2900               # when the first 64 leave the window
    lim.check_budget(64, t + 3600.5)


# ---------------------------------------------------------------------------------------------- endpoints
class ScanCluster:
    ids = ["w00", "w01", "w02", "w03"]
    details = {}
    model_tag = MODEL

    def __init__(self):
        self.lock = asyncio.Lock()
        self.submitted = []
        self.busy = False
        self.stored = set()
        self.scans = Scans()

    async def submit_scan(self, plan, admit):
        if self.busy:
            raise Busy("a job is already running: one job at a time", code="busy")
        fresh = [b for b in plan.blocks if b.key not in self.stored]
        admit(sum(len(b.cells) for b in fresh))
        self.submitted.append(plan)
        self.stored |= {b.key for b in plan.blocks}
        jid = f"job-{len(self.submitted):03d}-abc"
        self.scans.add(jid, plan, len(fresh))
        return {"ok": True, "job_id": jid, "fresh_cells": sum(len(b.cells) for b in fresh), **plan.geometry()}

    async def scan_cells(self, jid, now):
        from lab.controller.errors import NotFound
        if self.scans.get(jid) is None:
            raise NotFound("unknown scan")
        return {"ok": True, "job": jid}

    def health(self):
        return {}

    def snapshot(self, now):
        return {"workers": []}


def run(fn, **cfg_kw):
    async def main():
        cfg = Config(**{"action_burst": 50, "action_rate": 1.0, "trust_proxy": True, **cfg_kw})
        lab = Lab(cfg, cluster=ScanCluster(), ledger=FakeLedger(), supervise=False)
        app = build_app(lab, static_dir=cfg.root / "lab" / "tests")
        async with TestClient(TestServer(app)) as client:
            await fn(client, lab)
    asyncio.run(main())


async def post(client, body, ip="203.0.113.5"):
    r = await client.post("/lab-api/scan", data=json.dumps(body),
                          headers={"Content-Type": "application/json", "X-Real-IP": ip})
    return r.status, await r.json(), r.headers


def test_scan_endpoint_validates_and_limits():
    async def t(client, lab):
        s, b, _ = await post(client, {"bbox": [10.0, 50.0, 10.004, 50.004]})
        assert s == 400 and b["code"] == "outside_realm" and "Indo-Malaya" in b["error"]
        s, b, _ = await post(client, {"bbox": [110.0, -1.0, 112.0, 1.0]})
        assert s == 400 and b["code"] == "too_big"
        s, b, _ = await post(client, {"bbox": "everything"})
        assert s == 400 and b["code"] == "bad_bbox"
        assert lab.cluster.submitted == []                              # refusals reach nothing
        s, b, _ = await post(client, {"bbox": DANUM})
        assert s == 200 and b["n_cells"] == 64 and b["n_blocks"] == 16 and len(b["blocks"]) == 16
        assert all(len(x["key"]) == 12 and len(x["cells"]) == 4 for x in b["blocks"])
        s, b, h = await post(client, {"bbox": DANUM})                   # same address, 20 s gap
        assert s == 429 and b["code"] == "rate_limited" and int(h["Retry-After"]) >= 1
        s, b, _ = await post(client, {"bbox": DANUM}, ip="198.51.100.9")  # another address: served from the store
        assert s == 200 and b["fresh_cells"] == 0
        lab.cluster.busy = True
        s, b, _ = await post(client, {"bbox": DANUM}, ip="198.51.100.10")
        assert s == 409 and b["code"] == "busy" and "one job at a time" in b["error"]
        lab.cluster.busy = False
        big = [113.9880, -1.8460, 113.9880 + 5 * BLOCK_DEG, -1.8460 + 5 * BLOCK_DEG]   # 100 fresh cells, budget 120
        s, b, _ = await post(client, {"bbox": big}, ip="198.51.100.11")
        assert s == 429 and b["code"] == "budget"
        r = await client.get("/lab-api/scan/job-001-abc/cells")
        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
        assert (await client.get("/lab-api/scan/job-999-zzz/cells")).status == 404
        assert (await client.get("/lab-api/scan/" + "x" * 60 + "/cells")).status == 404
    run(t, scan_cells_per_hour=120)


# ---------------------------------------------------------------------------------------------- status
def test_block_status_from_executions_leases_and_relets(tmp_path):
    from lab.controller.hub import EventHub
    from lab.controller.jobcluster import JobCluster
    cfg = Config(run_dir=tmp_path / "runs", task_limit=4)
    jc = JobCluster(cfg, EventHub())
    plan = plan_scan(DANUM, jc.model_tag, 2024)
    rec = jc.scans.add("job-001-abc", plan, 14)
    k = [b.key for b in plan.blocks]
    ex = [{"key": k[0], "worker": "store", "status": "stored", "t": 1.0},
          {"key": k[1], "worker": "store", "status": "stored", "t": 1.0},
          {"key": k[2], "worker": "w02", "status": "stored", "exec_s": 6.123, "t": 9.0},
          {"key": k[2], "worker": "w01", "status": "duplicate", "t": 10.0},
          {"key": k[3], "worker": "w03", "status": "failed", "t": 5.0}]
    jc.state = {"leases": [{"job": "job-001-abc", "key": k[4][:12], "worker": "w00"},
                           {"job": "job-000-old", "key": k[5][:12], "worker": "w01"}]}
    d = {"state": "running", "elapsed_s": 12.0, "counters": {"reissued_leases": 1, "reused_results": 2},
         "relet": [{"key": k[4][:12], "from": "w01", "to": "w00"}],
         "kills": [{"target": "w01", "t_kill": 5.0, "detect_s": 2.4, "first_relet_s": 2.5}]}
    out = jc._scan_picture(rec, ex, d, 20.0)
    st = {b["key"]: b for b in out["blocks"]}
    assert st[k[0][:12]]["status"] == "store" and st[k[0][:12]]["worker"] is None
    assert st[k[2][:12]]["status"] == "done" and st[k[2][:12]]["worker"] == "w02" and st[k[2][:12]]["exec_s"] == 6.12
    assert st[k[2][:12]]["dups"] == 1
    assert st[k[3][:12]]["status"] == "pending" and st[k[3][:12]]["failed_attempts"] == 1   # a retry is pending
    assert st[k[4][:12]]["status"] == "leased" and st[k[4][:12]]["worker"] == "w00"
    assert st[k[4][:12]]["relet"] == [{"from": "w01", "to": "w00"}]
    assert st[k[5][:12]]["status"] == "pending"                          # another job's lease is not ours
    assert out["counts"] == {"pending": 12, "leased": 1, "done": 1, "store": 2, "failed": 0}
    assert out["per_worker"] == {"w02": 1} and out["counters"]["reissued_leases"] == 1
    assert out["kills"][0]["detect_s"] == 2.4 and out["n_cells"] == 64
    done = jc._scan_picture(rec, ex, {**d, "state": "finished"}, 30.0)
    assert {b["key"]: b for b in done["blocks"]}[k[3][:12]]["status"] == "failed"
