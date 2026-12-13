"""
L5: one cluster whose replicas run on different machines (here: n1, n2 on the home PC, n3 on the
laptop, connected over Tailscale). Each machine runs `launcher up --nodes ...` with its control API;
this driver (on the PC) kills and restarts replicas through those APIs.

With 2 of 3 replicas on one machine, WHERE THE LEADER IS decides what a commit costs: a leader on
the PC reaches a majority without leaving the PC; a leader on the laptop needs a Tailscale round
trip for every commit. So latency is measured separately with the leader placed on each side
(placement is forced by killing the leader until the wanted node wins an election).
Failover times use the driver's own clock only (no cross-machine clock comparison).

  python -m distributed.ledger.bench.l5_cross_machine --cluster runs/l5/cluster.json \
     --control n1=http://PC:7810,n2=http://PC:7810,n3=http://LAPTOP:7810 --out l5_cross_machine
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import aiohttp  # noqa: E402

from distributed.ledger.bench.common import (RESULTS, CpuSampler, current_leader, host_info, save_json,  # noqa: E402
                                             stats, statuses, wait_converged)
from distributed.ledger.client import LedgerClient, Party  # noqa: E402
from distributed.ledger.cluster import load_cluster  # noqa: E402
from distributed.ledger.launcher import REPO_ROOT  # noqa: E402


async def ctl(s, control, nid, action):
    async with s.post(f"{control[nid]}/cluster/nodes/{nid}/{action}", timeout=aiohttp.ClientTimeout(total=10)) as r:
        return await r.json()


async def place_leader(s, urls, control, want, tries=12):
    for _ in range(tries):
        await wait_converged(s, urls, timeout=60)
        ld = await current_leader(s, urls)
        if ld["id"] == want:
            return True
        await ctl(s, control, ld["id"], "kill")
        await current_leader(s, urls, exclude=(ld["id"],), timeout=30)
        await ctl(s, control, ld["id"], "start")
    return False


async def latency_windows(args, s, cfg, urls, control, placement, c, trials, out):
    for t in range(trials):
        ok = await place_leader(s, urls, control, placement)
        await wait_converged(s, urls, timeout=60)
        ld = await current_leader(s, urls)
        start_at = time.time() + 4.0
        files, procs = [], []
        for k in range(c):
            f = Path(args.work) / f"l5_{placement}_c{c}_t{t}_client{k}.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            files.append(f)
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "distributed.ledger.bench.loadgen", "--cluster", str(cfg.path), "--party",
                 f"m{k + 1:02d}", "--epoch", "0", "--start-at", str(start_at), "--warmup", "2", "--duration",
                 str(args.duration), "--tag", f"L5-{placement}-{c}-{t}", "--out", str(f)], cwd=str(REPO_ROOT),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for p in procs:
            p.wait(timeout=args.duration + 120)
        after = await statuses(s, urls)
        clients = [json.loads(f.read_text()) for f in files]
        lat = [x for cr in clients for x in cr["latencies_ms"]]
        rec = {"placement_wanted": placement, "placement_ok": ok, "leader": ld["id"], "clients": c, "trial": t,
               "window": [start_at + 2.0, start_at + 2.0 + args.duration],
               "leader_changed": any(st and st["term"] != ld["term"] for st in after.values()),
               "committed_ok": sum(cr["n_ok"] for cr in clients), "failed": sum(cr["n_fail"] for cr in clients),
               "throughput_ops_s": sum(cr["n_ok"] for cr in clients) / args.duration, "latency_ms": stats(lat),
               "latencies_ms": lat}
        out.append(rec)
        print(f"latency leader={ld['id']} c={c} t={t}: {rec['throughput_ops_s']:.1f} ops/s mean {rec['latency_ms'].get('mean', 0):.2f} ms "
              f"p95 {rec['latency_ms'].get('p95', 0):.2f} ms", flush=True)


async def failovers(args, s, cfg, urls, control, trials, out):
    rng = random.Random(5)
    party = Party("m02", cfg.key_path("m02"), cfg.genesis_hash)
    for t in range(trials):
        await wait_converged(s, urls, timeout=90)
        await asyncio.sleep(rng.uniform(0.5, 1.5))
        ld = await current_leader(s, urls)
        old, old_term = ld["id"], ld["term"]
        survivors = {k: u for k, u in urls.items() if k != old}
        req = party.commit(0, f"L5-failover-{t}", f"{t:064x}")
        t_kill = time.time()
        await ctl(s, control, old, "kill")
        t_killed = time.time()

        async def watch():
            while True:
                sts = await statuses(s, survivors, timeout=0.3)
                for st in sts.values():
                    if st and st["role"] == "leader" and st["term"] > old_term:
                        return st, time.time()
                await asyncio.sleep(0.005)

        async def probe():
            async with LedgerClient(urls, timeout=2.0, retry_interval=0.01, max_wait=30) as c:
                c.leader = old
                r = await c.submit(req)
                return r, time.time()
        (st, t_seen), (res, t_ok) = await asyncio.wait_for(asyncio.gather(watch(), probe()), timeout=60)
        rec = {"trial": t, "t_kill": t_kill, "t_commit_ok": t_ok, "killed": old,
               "killed_on": "laptop" if old in args.laptop_nodes else "pc",
               "new_leader": st["id"], "term_gap": st["term"] - old_term,
               "kill_call_ms": (t_killed - t_kill) * 1000,
               "time_to_leader_seen_ms": (t_seen - t_kill) * 1000,
               "time_to_commit_ms": (t_ok - t_kill) * 1000 if res.get("ok") else None,
               "commit_result": {k: res.get(k) for k in ("ok", "status", "index", "error", "attempts", "via")}}
        out.append(rec)
        print(f"failover {t}: killed {old} ({rec['killed_on']}) -> {st['id']} seen {rec['time_to_leader_seen_ms']:.0f} ms, "
              f"commit {rec['time_to_commit_ms']:.0f} ms", flush=True)
        await ctl(s, control, old, "start")


async def run(args):
    cfg = load_cluster(args.cluster)
    urls = cfg.urls()
    control = dict(x.split("=", 1) for x in args.control.split(","))
    res = {"experiment": "L5", "topology": {nid: cfg.url(nid) for nid in cfg.node_ids}, "laptop_nodes": args.laptop_nodes,
           "timing": cfg.timing, "host_driver": host_info()}
    try:
        ping = subprocess.run(["ping", "-c", "50", "-i", "0.2", "-q", args.ping_host], capture_output=True, text=True, timeout=60)
        res["ping_pc_to_laptop"] = ping.stdout.strip().splitlines()[-2:]
    except Exception as ex:
        res["ping_pc_to_laptop"] = str(ex)
    sampler = CpuSampler().start()
    async with aiohttp.ClientSession() as s:
        await current_leader(s, urls, timeout=60)
        async with LedgerClient(urls) as cl:
            eps = None
            try:
                async with s.get(f"{urls[cfg.node_ids[0]]}/ledger/epochs") as r:
                    eps = (await r.json())["epochs"]
            except Exception:
                pass
            if not eps:
                assert (await cl.submit(Party("gt", cfg.key_path("gt"), cfg.genesis_hash).seal("a" * 64, "b" * 64)))["ok"]
        lat = []
        for placement in args.placements:
            for c in args.clients:
                await latency_windows(args, s, cfg, urls, control, placement, c, args.trials, lat)
        res["latency"] = lat
        save_json(RESULTS / args.out / "latency.json", res)
        fo = []
        await failovers(args, s, cfg, urls, control, args.failovers, fo)
        res["failover"] = fo
        res["failover_summary"] = {
            "time_to_leader_seen_ms": stats(r["time_to_leader_seen_ms"] for r in fo),
            "time_to_commit_ms": stats(r["time_to_commit_ms"] for r in fo if r["time_to_commit_ms"] is not None),
            "by_location": {loc: {"n": sum(1 for r in fo if r["killed_on"] == loc),
                                  "time_to_commit_ms": stats(r["time_to_commit_ms"] for r in fo if r["killed_on"] == loc and r["time_to_commit_ms"])}
                            for loc in ("pc", "laptop")}}
        res["final_status"] = await wait_converged(s, urls, timeout=90)
    cpu = sampler.stop()
    for rec in lat:
        w = [x["other_cores"] for x in cpu.get("samples", []) if rec["window"][0] <= x["t"] <= rec["window"][1]]
        rec["pc_other_cores_mean"] = (sum(w) / len(w)) if w else None
    res["pc_cpu"] = {k: v for k, v in cpu.items() if k != "samples"}
    res["pc_cpu_samples"] = cpu.get("samples")
    save_json(RESULTS / args.out / "l5.json", res)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cluster", required=True)
    ap.add_argument("--control", required=True)
    ap.add_argument("--out", default="l5_cross_machine")
    ap.add_argument("--laptop-nodes", nargs="+", default=["n3"])
    ap.add_argument("--placements", nargs="+", default=["n1", "n3"])
    ap.add_argument("--clients", type=int, nargs="+", default=[1, 4])
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--duration", type=float, default=15.0)
    ap.add_argument("--failovers", type=int, default=20)
    ap.add_argument("--ping-host", default="100.124.228.96")
    ap.add_argument("--work", default=str(REPO_ROOT / "distributed" / "ledger" / "runs" / "l5_work"))
    args = ap.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
