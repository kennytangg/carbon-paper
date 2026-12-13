"""
One signed client in its own OS process (closed loop: next request after the previous answer).

Latency is measured from just before the HTTP POST to the committed-and-applied answer, so it
includes HTTP, Raft replication to a majority with fsync, and the state machine; request signing is
timed separately and excluded. Only requests that START inside [start_at + warmup, + duration] count.

  python -m distributed.ledger.bench.loadgen --cluster C --party m01 --epoch 0 --start-at T \
         --warmup 2 --duration 15 --out client.json [--think-ms 0] [--record-all]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from distributed.ledger.client import LedgerClient, Party  # noqa: E402
from distributed.ledger.cluster import load_cluster  # noqa: E402


async def run(args) -> dict:
    cfg = load_cluster(args.cluster)
    party = Party(args.party, cfg.key_path(args.party), cfg.genesis_hash)
    lat, sign_ms, errors, records = [], [], Counter(), []
    n_ok = n_fail = 0
    k = 0
    async with LedgerClient(cfg.urls(), timeout=args.timeout, retry_interval=args.retry_ms / 1000,
                            max_wait=args.max_wait) as c:
        while time.time() < args.start_at:
            await asyncio.sleep(min(0.05, max(0.0, args.start_at - time.time())))
        t_lo = args.start_at + args.warmup
        t_hi = t_lo + args.duration
        while True:
            now = time.time()
            if now >= t_hi:
                break
            s0 = time.perf_counter()
            req = party.commit(args.epoch, f"{args.tag}-{args.party}-{k}", f"{k % 2**32:064x}")
            s1 = time.perf_counter()
            t_send = time.time()
            r = await c.submit(req)
            dt = (time.perf_counter() - s1) * 1000
            k += 1
            in_window = t_send >= t_lo
            if in_window:
                sign_ms.append((s1 - s0) * 1000)
                if r.get("ok"):
                    n_ok += 1
                    lat.append(dt)
                else:
                    n_fail += 1
                    errors[str(r.get("error"))] += 1
            if args.record_all:
                records.append({"t": t_send, "ms": round(dt, 3), "ok": bool(r.get("ok")), "nonce": req["nonce"],
                                "index": r.get("index"), "entry_hash": r.get("entry_hash"), "error": r.get("error"),
                                "attempts": r.get("attempts"), "duplicate": bool(r.get("duplicate"))})
            if args.think_ms:
                await asyncio.sleep(args.think_ms / 1000)
    out = {"party": args.party, "window": [t_lo, t_hi], "n_ok": n_ok, "n_fail": n_fail, "errors": dict(errors),
           "latencies_ms": [round(x, 3) for x in lat],
           "sign_ms_mean": (sum(sign_ms) / len(sign_ms)) if sign_ms else None, "n_sent_total": k}
    if args.record_all:
        out["records"] = records
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cluster", required=True)
    ap.add_argument("--party", required=True)
    ap.add_argument("--epoch", type=int, default=0)
    ap.add_argument("--start-at", type=float, required=True)
    ap.add_argument("--warmup", type=float, default=2.0)
    ap.add_argument("--duration", type=float, default=15.0)
    ap.add_argument("--think-ms", type=float, default=0.0)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--retry-ms", type=float, default=20.0)
    ap.add_argument("--max-wait", type=float, default=30.0)
    ap.add_argument("--tag", default="L1")
    ap.add_argument("--record-all", action="store_true")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = asyncio.run(run(args))
    Path(args.out).write_text(json.dumps(out), encoding="utf-8")


if __name__ == "__main__":
    main()
