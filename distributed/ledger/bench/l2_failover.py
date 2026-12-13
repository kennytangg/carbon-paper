"""
L2: leader failover. For each trial: wait until the cluster is converged, wait a random 0.5 to 1.5 s
(so the kill lands at a random point of the heartbeat cycle), SIGKILL the leader's process, then
concurrently
  * poll the survivors' /status every 5 ms until one reports role=leader with a higher term, and
  * submit one pre-signed request through a client that still believes the old leader leads
    (it must discover the new leader by itself: connection refused, 307 redirects, 503 retries
    every 10 ms).
time_to_leader uses the new leader's own clock reading of when it won (same host as the killer,
so the clocks are the same clock). time_to_commit is when the client got its committed answer.
The killed node is restarted and the cluster re-converges before the next trial.

  python -m distributed.ledger.bench.l2_failover --out l2_lan --nodes 3 5 --trials 35
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import aiohttp  # noqa: E402

from distributed.ledger.bench.backends import ProcBackend  # noqa: E402
from distributed.ledger.bench.common import (RESULTS, CpuSampler, current_leader, fresh_dir, host_info,  # noqa: E402
                                             save_json, stats, statuses, wait_converged)
from distributed.ledger.client import LedgerClient, Party  # noqa: E402
from distributed.ledger.launcher import REPO_ROOT  # noqa: E402


async def watch_leader(s, urls, old_term):
    while True:
        sts = await statuses(s, urls, timeout=0.2)
        t = time.time()
        for st in sts.values():
            if st and st["role"] == "leader" and st["term"] > old_term:
                return st, t
        await asyncio.sleep(0.005)


async def probe(urls, leader_hint, req):
    async with LedgerClient(urls, timeout=2.0, retry_interval=0.01, max_wait=30) as c:
        c.leader = leader_hint
        r = await c.submit(req)
        return r, time.time()


async def run_n(args, n: int, out_dir: Path) -> list:
    rng = random.Random(args.seed + n)
    run_dir = fresh_dir(Path(args.work) / f"n{n}")
    overrides = {}
    if args.election_min:
        overrides = {"election_min_ms": args.election_min, "election_max_ms": args.election_max,
                     "heartbeat_ms": args.heartbeat}
    be = ProcBackend(run_dir, n, args.base_port, profile=args.profile, timing_overrides=overrides)
    be.start_all()
    cfg = be.cfg
    urls = be.urls()
    party = Party("m01", cfg.key_path("m01"), cfg.genesis_hash)
    out = []
    sampler = CpuSampler().start()
    try:
        async with aiohttp.ClientSession() as s:
            await current_leader(s, urls, timeout=30)
            async with LedgerClient(urls) as cl:
                assert (await cl.submit(Party("gt", cfg.key_path("gt"), cfg.genesis_hash).seal("a" * 64, "b" * 64)))["ok"]
            for trial in range(args.trials):
                await wait_converged(s, urls, timeout=60)
                await asyncio.sleep(rng.uniform(0.5, 1.5))
                ld = await current_leader(s, urls)
                old, old_term = ld["id"], ld["term"]
                survivors = {k: u for k, u in urls.items() if k != old}
                req = party.commit(0, f"L2-trial{trial}", f"{trial:064x}")
                t_kill = be.kill(old)
                (new_st, t_seen), (res, t_ok) = await asyncio.wait_for(
                    asyncio.gather(watch_leader(s, survivors, old_term), probe(urls, old, req)), timeout=60)
                rec = {
                    "trial": trial, "nodes": n, "killed": old, "old_term": old_term,
                    "new_leader": new_st["id"], "new_term": new_st["term"], "term_gap": new_st["term"] - old_term,
                    "t_kill": t_kill, "new_leader_role_since": new_st["role_since"], "t_leader_seen": t_seen,
                    "t_commit_ok": t_ok,
                    "time_to_leader_ms": (new_st["role_since"] - t_kill) * 1000,
                    "time_to_leader_seen_ms": (t_seen - t_kill) * 1000,
                    "time_to_commit_ms": (t_ok - t_kill) * 1000 if res.get("ok") else None,
                    "commit_result": {k: res.get(k) for k in ("ok", "status", "index", "seq", "error", "attempts", "via", "duplicate")},
                }
                out.append(rec)
                print(f"N={n} trial {trial}: leader {old}->{rec['new_leader']} (term +{rec['term_gap']}) "
                      f"in {rec['time_to_leader_ms']:.0f} ms, commit in {rec['time_to_commit_ms']:.0f} ms", flush=True)
                be.start(old)
            final = await wait_converged(s, urls, timeout=60)
    finally:
        be.stop_all()
        cpu = sampler.stop()
    for rec in out:
        w = [x["other_cores"] for x in cpu.get("samples", []) if rec["t_kill"] - 1 <= x["t"] <= rec["t_commit_ok"] + 1]
        rec["other_cores_mean_around_failover"] = (sum(w) / len(w)) if w else None
    summary = {
        "experiment": "L2", "nodes": n, "trials": len(out), "profile": args.profile, "timing": cfg.timing,
        "kill": "SIGKILL of the leader's OS process", "time_to_leader_ms": stats(r["time_to_leader_ms"] for r in out),
        "time_to_leader_seen_ms": stats(r["time_to_leader_seen_ms"] for r in out),
        "time_to_commit_ms": stats(r["time_to_commit_ms"] for r in out if r["time_to_commit_ms"] is not None),
        "commits_failed": sum(1 for r in out if r["time_to_commit_ms"] is None),
        "term_gap_counts": {str(g): sum(1 for r in out if r["term_gap"] == g) for g in sorted({r["term_gap"] for r in out})},
        "final_status": final, "host": host_info(), "trials_raw": out,
        "host_cpu_during_run": {k: v for k, v in cpu.items() if k != "samples"}, "host_cpu_samples": cpu.get("samples"),
    }
    save_json(out_dir / f"n{n}.json", summary)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--nodes", type=int, nargs="+", default=[3, 5])
    ap.add_argument("--trials", type=int, default=35)
    ap.add_argument("--profile", default="lan")
    ap.add_argument("--election-min", type=int, default=0)
    ap.add_argument("--election-max", type=int, default=0)
    ap.add_argument("--heartbeat", type=int, default=50)
    ap.add_argument("--base-port", type=int, default=7501)
    ap.add_argument("--seed", type=int, default=20261214)
    ap.add_argument("--work", default=str(REPO_ROOT / "distributed" / "ledger" / "runs" / "l2"))
    args = ap.parse_args()
    out_dir = RESULTS / args.out

    async def go():
        for n in args.nodes:
            await run_n(args, n, out_dir)
    asyncio.run(go())


if __name__ == "__main__":
    main()
