"""
L1: commit latency and throughput vs replicas (N) and concurrent signed clients (c).

Every trial starts a FRESH cluster (new genesis, empty disks), seals epoch 0, then c client
processes (bench/loadgen.py, one party key each) submit signed commit_left_grid requests in a
closed loop. Raw per-trial JSON goes to data/estimation/results/ds/ledger/<out>/.

  python -m distributed.ledger.bench.l1_latency --out l1_proc --nodes 3 5 --clients 1 4 16 --trials 5
  python -m distributed.ledger.bench.l1_latency --out l1_netem10 --backend docker --netem-ms 10 ...
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import aiohttp  # noqa: E402

from distributed.ledger.bench.backends import DockerBackend, ProcBackend  # noqa: E402
from distributed.ledger.bench.common import (RESULTS, CpuSampler, current_leader, fresh_dir, host_info,  # noqa: E402
                                             save_json, stats, statuses)
from distributed.ledger.client import LedgerClient, Party  # noqa: E402
from distributed.ledger.launcher import REPO_ROOT  # noqa: E402


async def one_trial(args, n: int, c: int, t: int, out_dir: Path, work: Path) -> dict:
    run_dir = fresh_dir(work / f"n{n}_c{c}_t{t}")
    if args.backend == "docker":
        be = DockerBackend(run_dir, n, args.base_port, profile=args.profile, netem_ms=args.netem_ms,
                           jitter_ms=args.jitter_ms)
    else:
        extra = ["--net-delay-ms", str(args.app_delay_ms)] if args.app_delay_ms else []
        be = ProcBackend(run_dir, n, args.base_port, profile=args.profile, extra_args=extra)
    be.start_all()
    procs = []
    try:
        async with aiohttp.ClientSession() as s:
            leader = await current_leader(s, be.urls(), timeout=30)
            cfg = be.cfg
            async with LedgerClient(be.urls()) as cl:
                r = await cl.submit(Party("gt", cfg.key_path("gt"), cfg.genesis_hash).seal("a" * 64, "b" * 64))
                assert r.get("ok"), r
            before = await statuses(s, be.urls())
            backend_info = be.describe()
            start_at = time.time() + args.spawn_lead
            sampler = CpuSampler().start()
            files = []
            for k in range(c):
                f = run_dir / f"client{k}.json"
                files.append(f)
                procs.append(subprocess.Popen(
                    [sys.executable, "-m", "distributed.ledger.bench.loadgen", "--cluster", str(be.cluster_path),
                     "--party", f"m{k + 1:02d}", "--epoch", "0", "--start-at", str(start_at), "--warmup",
                     str(args.warmup), "--duration", str(args.duration), "--out", str(f)],
                    cwd=str(REPO_ROOT), stdout=subprocess.DEVNULL, stderr=open(run_dir / f"client{k}.err", "wb")))
            for p in procs:
                p.wait(timeout=args.spawn_lead + args.warmup + args.duration + 120)
            cpu = sampler.stop()
            after = await statuses(s, be.urls())
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        be.stop_all()
    clients = [json.loads(f.read_text()) for f in files]
    lat = [x for cr in clients for x in cr["latencies_ms"]]
    n_ok = sum(cr["n_ok"] for cr in clients)
    terms = {nid: (st or {}).get("term") for nid, st in after.items()}
    rec = {
        "experiment": "L1", "nodes": n, "clients": c, "trial": t, "backend": backend_info,
        "profile": args.profile, "timing": be.cfg.timing, "app_delay_ms": args.app_delay_ms,
        "warmup_s": args.warmup, "duration_s": args.duration,
        "leader_at_start": leader["id"], "terms_at_end": terms,
        "leader_changed_during_run": len({st["term"] for st in after.values() if st}) > 1
                                    or any(st and st["term"] != leader["term"] for st in after.values()),
        "committed_ok": n_ok, "failed": sum(cr["n_fail"] for cr in clients),
        "throughput_ops_s": n_ok / args.duration,
        "latency_ms": stats(lat),
        "sign_ms_mean": sum(cr["sign_ms_mean"] or 0 for cr in clients) / max(1, len(clients)),
        "per_client": [{k: v for k, v in cr.items() if k != "latencies_ms"} for cr in clients],
        "latencies_ms": lat,
        "host_cpu_during_trial": cpu,
        "status_before": before, "status_after": after,
        "host": host_info(),
    }
    save_json(out_dir / f"n{n}_c{c}_trial{t}.json", rec)
    return rec


async def main_async(args) -> None:
    out_dir = RESULTS / args.out
    work = Path(args.work)
    if args.backend == "docker":
        DockerBackend.build_image()
    for t in range(args.trials):
        for n in args.nodes:
            for c in args.clients:
                rec = await one_trial(args, n, c, t, out_dir, work)
                L = rec["latency_ms"]
                oc = rec["host_cpu_during_trial"].get("other_cores_mean")
                print(f"N={n} c={c} trial {t}: {rec['throughput_ops_s']:.1f} ops/s, latency mean {L.get('mean', 0):.2f} "
                      f"p50 {L.get('p50', 0):.2f} p95 {L.get('p95', 0):.2f} ms, failed {rec['failed']}, "
                      f"leader change {rec['leader_changed_during_run']}, other cpu {oc if oc is None else round(oc, 2)} cores",
                      flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="subdirectory of data/estimation/results/ds/ledger")
    ap.add_argument("--nodes", type=int, nargs="+", default=[3, 5])
    ap.add_argument("--clients", type=int, nargs="+", default=[1, 4, 16])
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--warmup", type=float, default=2.0)
    ap.add_argument("--duration", type=float, default=15.0)
    ap.add_argument("--spawn-lead", type=float, default=4.0, help="seconds to let client processes start")
    ap.add_argument("--backend", choices=["proc", "docker"], default="proc")
    ap.add_argument("--netem-ms", type=float, default=0.0)
    ap.add_argument("--jitter-ms", type=float, default=0.0)
    ap.add_argument("--app-delay-ms", type=float, default=0.0)
    ap.add_argument("--profile", default="lan")
    ap.add_argument("--base-port", type=int, default=7401)
    ap.add_argument("--work", default=str(REPO_ROOT / "distributed" / "ledger" / "runs" / "l1"))
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
