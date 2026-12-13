"""
L3: safety under chaos.

Phase 1 (chaos, --chaos-s): every 0.3 to 2.0 s either SIGKILL a replica (the current leader with
probability --p-leader) or restart a dead one, never letting more than f = (N-1)//2 be down,
while --clients signed clients append in closed loops (each request retried with the same nonce for
up to --max-wait s, then abandoned with an unknown outcome).
Phase 2 (no majority, --majority-s): restart everything, converge, then SIGKILL f+1 replicas
including the leader. Expect unavailability: no acknowledgement for any request sent in this phase
and no commitIndex advance on the survivors.
Phase 3: restart all, converge, keep appending a few seconds, stop clients, converge.
Verification: cross-replica audit (committed prefixes identical, every signature and the hash chain
verify on replay), every acknowledged write present at its index with its entry hash on every
replica, no (party, nonce) twice in the chain, and an offline audit of the data directories.

  python -m distributed.ledger.bench.l3_chaos --out l3_chaos --nodes 5 --chaos-s 300 --majority-s 30
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import aiohttp  # noqa: E402

from distributed.ledger.audit import run_offline_audit, run_online_audit  # noqa: E402
from distributed.ledger.bench.backends import ProcBackend  # noqa: E402
from distributed.ledger.bench.common import (RESULTS, current_leader, fresh_dir, host_info, save_json,  # noqa: E402
                                             stats, statuses, wait_caught_up, wait_converged)
from distributed.ledger.client import LedgerClient, Party  # noqa: E402
from distributed.ledger.launcher import REPO_ROOT  # noqa: E402


async def client_loop(cid, party, urls, stop, log, think, max_wait):
    async with LedgerClient(urls, timeout=2.0, retry_interval=0.05, max_wait=max_wait) as c:
        k = 0
        while not stop.is_set():
            req = party.commit(0, f"L3-c{cid}-{k}", f"{(cid << 32) + k:064x}")
            t0 = time.time()
            r = await c.submit(req)
            log.append({"cid": cid, "k": k, "party": party.id, "nonce": req["nonce"], "t_send": t0, "t_done": time.time(),
                        "ok": bool(r.get("ok")), "status": r.get("status"), "index": r.get("index"), "seq": r.get("seq"),
                        "entry_hash": r.get("entry_hash"), "error": r.get("error"), "attempts": r.get("attempts"),
                        "duplicate": bool(r.get("duplicate")), "gave_up": bool(r.get("gave_up"))})
            k += 1
            await asyncio.sleep(think)


async def sampler(s, urls, stop, timeline, period=0.5):
    while not stop.is_set():
        sts = await statuses(s, urls, timeout=0.3)
        timeline.append({"t": time.time(), "nodes": {n: (None if st is None else
                         [st["role"], st["term"], st["commit_index"], st["last_applied"], st["log_length"]])
                         for n, st in sts.items()}})
        await asyncio.sleep(period)


async def fetch_chain(s, url):
    out = []
    while True:
        async with s.get(f"{url}/ledger/entries", params={"from": str(len(out)), "limit": "5000"},
                         timeout=aiohttp.ClientTimeout(total=60)) as r:
            page = (await r.json())["entries"]
        out.extend(page)
        if len(page) < 5000:
            return out


async def run(args) -> None:
    rng = random.Random(args.seed)
    n = args.nodes
    f = (n - 1) // 2
    run_dir = fresh_dir(Path(args.work) / f"n{n}")
    be = ProcBackend(run_dir, n, args.base_port, profile=args.profile, model_owners=max(16, args.clients))
    cfg, urls, ids = be.cfg, be.urls(), be.cfg.node_ids
    be.start_all()
    log, timeline, actions = [], [], []
    stop_clients, stop_sampler = asyncio.Event(), asyncio.Event()
    phases = {}
    try:
        async with aiohttp.ClientSession() as s:
            await current_leader(s, urls, timeout=30)
            async with LedgerClient(urls) as cl:
                assert (await cl.submit(Party("gt", cfg.key_path("gt"), cfg.genesis_hash).seal("a" * 64, "b" * 64)))["ok"]
            parties = [Party(f"m{k + 1:02d}", cfg.key_path(f"m{k + 1:02d}"), cfg.genesis_hash) for k in range(args.clients)]
            tasks = [asyncio.create_task(client_loop(k, parties[k], urls, stop_clients, log, args.think_ms / 1000, args.max_wait))
                     for k in range(args.clients)]
            samp = asyncio.create_task(sampler(s, urls, stop_sampler, timeline))

            # Phase 1: chaos with at most f replicas down.
            down = set()
            phases["chaos"] = [time.time(), None]
            t_end = time.time() + args.chaos_s
            while time.time() < t_end:
                await asyncio.sleep(rng.uniform(args.min_gap, args.max_gap))
                if down and (len(down) >= f or rng.random() < 0.5):
                    nid = rng.choice(sorted(down))
                    be.start(nid)
                    down.discard(nid)
                    actions.append({"t": time.time(), "action": "restart", "node": nid, "down_after": sorted(down)})
                else:
                    alive = [x for x in ids if x not in down]
                    sts = await statuses(s, {x: urls[x] for x in alive}, timeout=0.2)
                    leaders = [st["id"] for st in sts.values() if st and st["role"] == "leader"]
                    target_leader = bool(leaders) and rng.random() < args.p_leader
                    nid = leaders[0] if target_leader else rng.choice(alive)
                    t = be.kill(nid)
                    down.add(nid)
                    actions.append({"t": t, "action": "kill", "node": nid, "was_leader": nid in leaders,
                                    "down_after": sorted(down)})
                assert len(down) <= f
            phases["chaos"][1] = time.time()

            # Phase 2: majority down.
            for nid in sorted(down):
                be.start(nid)
                actions.append({"t": time.time(), "action": "restart", "node": nid, "down_after": []})
            down.clear()
            await wait_caught_up(s, urls, timeout=120)
            ld = await current_leader(s, urls)
            victims = [ld["id"]] + rng.sample([x for x in ids if x != ld["id"]], f)
            survivors = [x for x in ids if x not in victims]
            t_maj = time.time()
            for v in victims:
                be.kill(v)
                actions.append({"t": time.time(), "action": "kill", "node": v, "was_leader": v == ld["id"], "phase": "majority_down"})
            commit_trace = []
            t_maj_end = t_maj + args.majority_s
            while time.time() < t_maj_end:
                sts = await statuses(s, {x: urls[x] for x in survivors}, timeout=0.3)
                commit_trace.append({"t": time.time(), "commit": {x: st and st["commit_index"] for x, st in sts.items()},
                                     "roles": {x: st and st["role"] for x, st in sts.items()}})
                await asyncio.sleep(0.25)
            phases["majority_down"] = [t_maj, time.time()]

            # Phase 3: recovery.
            t_rec = time.time()
            for v in victims:
                be.start(v)
                actions.append({"t": time.time(), "action": "restart", "node": v, "phase": "recovery"})
            await wait_caught_up(s, urls, timeout=120)
            await asyncio.sleep(args.tail_s)
            stop_clients.set()
            await asyncio.gather(*tasks)
            final = await wait_converged(s, urls, timeout=120)
            phases["recovery"] = [t_rec, time.time()]
            stop_sampler.set()
            await samp

            # Verification.
            t_a = time.perf_counter()
            audit = await run_online_audit(urls, cfg.genesis, session=s, timeout=300)
            audit_ms = (time.perf_counter() - t_a) * 1000
            chains = {nid: await fetch_chain(s, u) for nid, u in urls.items()}
    finally:
        stop_clients.set()
        be.stop_all()

    commit_index = final[ids[0]]["commit_index"]
    offline = await run_offline_audit({nid: cfg.data_dir(nid) for nid in ids}, cfg.genesis, commit_index)

    heads = {nid: (c[-1]["entry_hash"] if c else None) for nid, c in chains.items()}
    ref = chains[ids[0]]
    by_index = {e["raft_index"]: e for e in ref}
    acked = [r for r in log if r["ok"]]
    lost = [r for r in acked if by_index.get(r["index"], {}).get("entry_hash") != r["entry_hash"]]
    nonces = Counter((e["party"], e["nonce"]) for e in ref)
    in_chain = {(e["party"], e["nonce"]) for e in ref}
    unknown = [r for r in log if not r["ok"]]
    unknown_later_committed = sum(1 for r in unknown if (r["party"], r["nonce"]) in in_chain)
    t_maj, t_maj_end = phases["majority_down"]
    sent_in_window = [r for r in log if t_maj <= r["t_send"] < t_maj_end]
    sent_in_window_acked_in_window = [r for r in sent_in_window if r["ok"] and r["t_done"] < t_maj_end]
    sent_in_window_acked_after_recovery = [r for r in sent_in_window if r["ok"] and r["t_done"] >= phases["recovery"][0]]
    acks_received_in_majority_down = [r for r in acked if t_maj + 1.0 <= r["t_done"] < t_maj_end]
    surv_commits = [v for row in commit_trace for v in row["commit"].values() if v is not None]
    first_after = min((r["t_done"] for r in acked if r["t_send"] >= phases["recovery"][0]), default=None)
    kills = [a for a in actions if a["action"] == "kill"]

    result = {
        "experiment": "L3", "nodes": n, "f": f, "clients": args.clients, "think_ms": args.think_ms,
        "chaos_s": args.chaos_s, "majority_down_s": args.majority_s, "seed": args.seed, "timing": cfg.timing,
        "phases": phases,
        "counts": {
            "kills": len(kills), "leader_kills": sum(1 for a in kills if a.get("was_leader")),
            "restarts": sum(1 for a in actions if a["action"] == "restart"),
            "max_down_during_chaos": max((len(a["down_after"]) for a in actions if "down_after" in a and a.get("phase") is None), default=0),
            "final_term": max(st["term"] for st in final.values()),
            "requests_total": len(log), "acknowledged": len(acked), "not_acknowledged": len(unknown),
            "not_acknowledged_but_committed_later": unknown_later_committed,
            "duplicate_answers": sum(1 for r in acked if r["duplicate"]),
            "raft_log_length": commit_index, "chain_length": len(ref),
            "acknowledged_writes_missing_or_changed": len(lost),
            "party_nonce_appearing_twice_in_chain": sum(1 for v in nonces.values() if v > 1),
            "replicas_with_identical_chain_head": sum(1 for h in heads.values() if h == heads[ids[0]]),
            "majority_down_requests_sent": len(sent_in_window),
            "majority_down_requests_sent_and_acked_before_recovery": len(sent_in_window_acked_in_window),
            "majority_down_requests_sent_and_acked_after_recovery": len(sent_in_window_acked_after_recovery),
            "acks_received_while_majority_down_after_1s": len(acks_received_in_majority_down),
            "survivor_commit_index_min_max_during_majority_down": [min(surv_commits, default=None), max(surv_commits, default=None)],
            "first_ack_after_recovery_s": (first_after - phases["recovery"][0]) if first_after else None,
        },
        "ack_latency_ms_chaos": stats((r["t_done"] - r["t_send"]) * 1000 for r in acked if phases["chaos"][0] <= r["t_send"] < phases["chaos"][1]),
        "errors": dict(Counter(str(r["error"]) for r in unknown)),
        "audit_online": {k: audit[k] for k in ("ok", "duration_ms", "replicas_reachable", "max_commit_index", "n_findings",
                                               "tampered_replicas", "reference", "unresolved", "indices_divergent")},
        "audit_online_wall_ms": audit_ms,
        "audit_offline": {k: offline[k] for k in ("ok", "duration_ms", "max_commit_index", "n_findings", "tampered_replicas",
                                                  "reference", "unresolved")},
        "final_status": final, "actions": actions, "majority_down_trace": commit_trace,
        "host": host_info(),
    }
    out_dir = RESULTS / args.out
    save_json(out_dir / f"n{n}.json", result)
    save_json(out_dir / f"n{n}_timeline.json", timeline)
    with gzip.open(out_dir / f"n{n}_client_requests.jsonl.gz", "wt", encoding="utf-8") as fh:
        for r in log:
            fh.write(json.dumps(r) + "\n")
    print(json.dumps(result["counts"], indent=1))
    print("audit online ok:", audit["ok"], "offline ok:", offline["ok"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--nodes", type=int, default=5)
    ap.add_argument("--clients", type=int, default=4)
    ap.add_argument("--think-ms", type=float, default=20.0)
    ap.add_argument("--max-wait", type=float, default=10.0)
    ap.add_argument("--chaos-s", type=float, default=300.0)
    ap.add_argument("--majority-s", type=float, default=30.0)
    ap.add_argument("--tail-s", type=float, default=5.0)
    ap.add_argument("--min-gap", type=float, default=0.3)
    ap.add_argument("--max-gap", type=float, default=2.0)
    ap.add_argument("--p-leader", type=float, default=0.5)
    ap.add_argument("--profile", default="lan")
    ap.add_argument("--base-port", type=int, default=7601)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--work", default=str(REPO_ROOT / "distributed" / "ledger" / "runs" / "l3"))
    args = ap.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
