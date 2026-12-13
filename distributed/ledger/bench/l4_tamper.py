"""
L4: tampering that Raft does not see, and forgeries that the state machine refuses.

Part A (restart attack, --trials-a per attack): fresh 3-replica cluster, 40 signed commits; SIGKILL a
follower; edit its log.jsonl as an operator would (index and term untouched); restart it; check Raft
accepts it (it rejoins, the leader's matchIndex for it reaches the end of the log, 10 new commits
succeed with it in the cluster); then run the cross-replica audit and record whether it names that
replica and those indices, and how long the audit took. Attacks:
  flip    change one hex digit of a signed digest           (signature now invalid)
  swap    swap two validly signed entries (reorder history)   (signatures still valid)
  resign  operator who IS that model owner re-signs a new digest (signature valid, new nonce)
Part B (edit while running, --trials-b): an external auditor polls every --period s; a follower's
disk is edited at a random moment; detection latency = end of the first audit that flags it minus
the moment the edit was written.
Part C (forgery and protocol refusals, --trials-c): forged signature via the API; body edited after
signing; a forged request injected into the Raft log by a (malicious) leader through /admin/inject;
replay of an accepted request; reveal with the wrong digest; commit after the reveal.
Part D: audit wall time vs log length.

  python -m distributed.ledger.bench.l4_tamper --out l4_tamper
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

from distributed.ledger import tamper  # noqa: E402
from distributed.ledger.audit import run_offline_audit, run_online_audit  # noqa: E402
from distributed.ledger.bench.backends import ProcBackend  # noqa: E402
from distributed.ledger.bench.common import (RESULTS, CpuSampler, current_leader, fresh_dir, host_info,  # noqa: E402
                                             save_json, stats, statuses, wait_converged)
from distributed.ledger.client import LedgerClient, Party  # noqa: E402
from distributed.ledger.crypto import load_private_key, sign_request  # noqa: E402
from distributed.ledger.launcher import REPO_ROOT  # noqa: E402


async def boot(args, name, n=3, extra=None, model_owners=4):
    run_dir = fresh_dir(Path(args.work) / name)
    be = ProcBackend(run_dir, n, args.base_port, profile=args.profile, extra_args=extra, model_owners=model_owners)
    be.start_all()
    return be


async def fill(be, k, clients=1):
    cfg = be.cfg
    gh = cfg.genesis_hash
    parties = [Party(f"m{j + 1:02d}", cfg.key_path(f"m{j + 1:02d}"), gh) for j in range(4)]
    async with LedgerClient(be.urls()) as cl:
        r = await cl.submit(Party("gt", cfg.key_path("gt"), gh).seal("a" * 64, "b" * 64))
        assert r["ok"], r

        async def worker(w):
            for i in range(w, k, clients):
                p = parties[i % 4]
                r = await cl.submit(p.commit(0, f"model-{i}", f"{i:064x}"))
                assert r["ok"], r
        await asyncio.gather(*(worker(w) for w in range(clients)))


async def more(be, k, tag):
    cfg = be.cfg
    p = Party("m02", cfg.key_path("m02"), cfg.genesis_hash)
    oks = 0
    async with LedgerClient(be.urls()) as cl:
        for i in range(k):
            r = await cl.submit(p.commit(0, f"{tag}-{i}", f"{i + 7:064x}"))
            oks += bool(r.get("ok"))
    return oks


def findings_summary(rep):
    return [{k: f.get(k) for k in ("replica", "index", "kind", "signature_ok", "fields_changed")} for f in rep["findings"]]


async def part_a(args, rng):
    out = []
    for attack in ("flip", "swap", "resign"):
        for t in range(args.trials_a):
            be = await boot(args, f"a_{attack}_{t}")
            try:
                async with aiohttp.ClientSession() as s:
                    await current_leader(s, be.urls(), timeout=30)
                    await fill(be, 40)
                    await wait_converged(s, be.urls())
                    ld = await current_leader(s, be.urls())
                    victim = rng.choice([x for x in be.cfg.node_ids if x != ld["id"]])
                    be.kill(victim)
                    path = be.data_dir(victim) / "log.jsonl"
                    cands = tamper.client_entry_indices(path, "commit_left_grid")
                    if attack == "flip":
                        idx = rng.choice(cands)
                        detail = tamper.flip_hex(path, idx)
                        expected = [idx]
                    elif attack == "swap":
                        i, j = sorted(rng.sample(cands, 2))
                        detail = tamper.swap_entries(path, i, j)
                        expected = [i, j]
                    else:
                        idx = rng.choice(cands)
                        import json as _j
                        rec = _j.loads(path.read_bytes().split(b"\n")[idx - 1])
                        party = rec["e"]["req"]["party"]
                        detail = tamper.resign_entry(path, idx, be.cfg.key_path(party), {"predictions_sha256": "e" * 64})
                        expected = [idx]
                    t_tamper = time.time()
                    be.start(victim)
                    await wait_converged(s, be.urls(), timeout=60)
                    new_ok = await more(be, 10, f"after-{attack}-{t}")
                    conv = await wait_converged(s, be.urls(), timeout=60)
                    ld2 = conv[next(n for n, st in conv.items() if st["role"] == "leader")]
                    vst = conv[victim]
                    raft_view = {
                        "victim_role": vst["role"], "victim_commit_index": vst["commit_index"],
                        "victim_log_length": vst["log_length"], "leader_log_length": ld2["log_length"],
                        "leader_match_index_for_victim": (ld2.get("peers") or {}).get(victim, {}).get("match_index"),
                        "new_commits_ok": new_ok, "victim_safety_violations": vst["stats"]["safety_violations"],
                        "victim_log_errors": sum(1 for line in (be.cfg.path.parent / "logs" / f"{victim}.log").read_text(errors="replace").splitlines()
                                                 if "Traceback" in line or "ERROR" in line),
                    }
                    raft_noticed = not (new_ok == 10 and vst["commit_index"] == ld2["log_length"]
                                        and raft_view["victim_safety_violations"] == 0 and raft_view["victim_log_errors"] == 0)
                    t0 = time.perf_counter()
                    rep = await run_online_audit(be.urls(), be.cfg.genesis, session=s)
                    audit_ms = (time.perf_counter() - t0) * 1000
                    div = sorted(f["index"] for f in rep["findings"] if f["kind"] == "content_divergence")
                    rec_ = {"attack": attack, "trial": t, "victim": victim, "tamper": detail, "t_tamper": t_tamper,
                            "expected_indices": expected, "raft": raft_view, "raft_noticed": raft_noticed,
                            "audit_ok": rep["ok"], "audit_flagged_replicas": rep["tampered_replicas"],
                            "audit_divergent_indices": div,
                            "pinpointed": rep["tampered_replicas"] == [victim] and div == expected,
                            "signature_ok_of_tampered": sorted({str(f.get("signature_ok")) for f in rep["findings"] if f["kind"] == "content_divergence"}),
                            "audit_ms_wall": audit_ms, "audit_ms_internal": rep["duration_ms"],
                            "log_length": rep["max_commit_index"], "findings": findings_summary(rep)}
                    out.append(rec_)
                    print(f"A {attack} {t}: victim {victim} idx {expected} raft_noticed={raft_noticed} "
                          f"pinpointed={rec_['pinpointed']} audit {audit_ms:.0f} ms", flush=True)
            finally:
                be.stop_all()
    return out


async def part_b(args, rng):
    out = []
    for t in range(args.trials_b):
        be = await boot(args, f"b_{t}")
        try:
            async with aiohttp.ClientSession() as s:
                await current_leader(s, be.urls(), timeout=30)
                await fill(be, 40)
                await wait_converged(s, be.urls())
                ld = await current_leader(s, be.urls())
                victim = rng.choice([x for x in be.cfg.node_ids if x != ld["id"]])
                path = be.data_dir(victim) / "log.jsonl"
                idx = rng.choice(tamper.client_entry_indices(path, "commit_left_grid"))
                reports = []
                stop = asyncio.Event()

                async def auditor():
                    while not stop.is_set():
                        ts = time.time()
                        rep = await run_online_audit(be.urls(), be.cfg.genesis, session=s)
                        reports.append({"start": ts, "end": time.time(), "flagged": rep["tampered_replicas"],
                                        "kinds": sorted({f["kind"] for f in rep["findings"]})})
                        if rep["tampered_replicas"]:
                            stop.set()
                            return
                        await asyncio.sleep(max(0.0, args.period - (time.time() - ts)))
                task = asyncio.create_task(auditor())
                await asyncio.sleep(rng.uniform(1.0, 1.0 + 2 * args.period))
                tamper.flip_hex(path, idx)
                t_tamper = time.time()
                await asyncio.wait_for(task, timeout=60)
                first = next(r for r in reports if r["flagged"])
                rec = {"trial": t, "victim": victim, "index": idx, "period_s": args.period, "t_tamper": t_tamper,
                       "detection_latency_ms": (first["end"] - t_tamper) * 1000, "flagged": first["flagged"],
                       "kinds": first["kinds"], "correct": first["flagged"] == [victim],
                       "audits_before_detection": sum(1 for r in reports if not r["flagged"]),
                       "audit_durations_ms": [round((r["end"] - r["start"]) * 1000, 2) for r in reports]}
                out.append(rec)
                print(f"B {t}: detected in {rec['detection_latency_ms']:.0f} ms correct={rec['correct']} kinds={rec['kinds']}", flush=True)
        finally:
            be.stop_all()
    return out


async def post(s, url, body):
    async with s.post(url, json=body, allow_redirects=False) as r:
        return r.status, await r.json(content_type=None)


async def part_c(args):
    out = []
    for t in range(args.trials_c):
        be = await boot(args, f"c_{t}", extra=["--admin", "--allow-tamper"])
        cfg = be.cfg
        gh = cfg.genesis_hash
        rec = {"trial": t}
        try:
            async with aiohttp.ClientSession() as s:
                await current_leader(s, be.urls(), timeout=30)
                await fill(be, 5)
                await wait_converged(s, be.urls())
                ld = await current_leader(s, be.urls())
                lurl = be.urls()[ld["id"]]
                m01 = Party("m01", cfg.key_path("m01"), gh)
                outsider = load_private_key(cfg.path.parent / "keys" / "outsider.key")
                forged = sign_request(outsider, gh, "m01", "commit_left_grid", {"epoch": 0, "model_id": "forged", "predictions_sha256": "f" * 64})

                async def chain_len():
                    async with s.get(f"{lurl}/status") as r:
                        st = await r.json()
                    return st["chain_length"], st["log_length"]

                c0 = await chain_len()
                st, body = await post(s, f"{lurl}/ledger/submit", forged)
                c1 = await chain_len()
                rec["forged_via_api"] = {"http": st, "error": body.get("error"), "logged": body.get("logged"),
                                         "log_length_unchanged": c0[1] == c1[1], "chain_unchanged": c0[0] == c1[0]}
                edited = m01.commit(0, "edited", "1" * 64)
                edited["body"]["predictions_sha256"] = "2" * 64
                st, body = await post(s, f"{lurl}/ledger/submit", edited)
                rec["edited_after_signing_via_api"] = {"http": st, "error": body.get("error")}
                st, body = await post(s, f"{lurl}/admin/inject", {"request": forged})
                await wait_converged(s, be.urls())
                idx = body.get("injected_index")
                rej = {}
                for nid, u in be.urls().items():
                    async with s.get(f"{u}/ledger/rejections") as r:
                        rows = (await r.json())["rejections"]
                    rej[nid] = [x["error"] for x in rows if x["index"] == idx]
                c2 = await chain_len()
                rep = await run_online_audit(be.urls(), cfg.genesis, session=s)
                rec["forged_injected_by_leader"] = {
                    "http": st, "raft_index": idx, "state_machine_result": body.get("state_machine_result", {}).get("error"),
                    "refused_on_replicas": rej, "chain_unchanged": c2[0] == c1[0], "raft_log_grew": c2[1] == c1[1] + 1,
                    "audit_ok": rep["ok"], "audit_refused_counts": rep["reference"].get("refused_by_state_machine")}
                again = m01.commit(0, "replayed", "3" * 64)
                st1, b1 = await post(s, f"{lurl}/ledger/submit", again)
                st2, b2 = await post(s, f"{lurl}/ledger/submit", again)
                c3 = await chain_len()
                rec["replay_same_request"] = {"first": [st1, b1.get("seq")], "second": [st2, b2.get("seq"), b2.get("duplicate")],
                                              "chain_grew_by": c3[0] - c2[0]}
                gt = Party("gt", cfg.key_path("gt"), gh)
                st, body = await post(s, f"{lurl}/ledger/submit", gt.reveal(0, "9" * 64))
                rec["reveal_wrong_digest"] = {"http": st, "error": body.get("error")}
                st, body = await post(s, f"{lurl}/ledger/submit", gt.reveal(0, "a" * 64))
                rec["reveal_right_digest"] = {"http": st, "ok": body.get("ok")}
                st, body = await post(s, f"{lurl}/ledger/submit", Party("m03", cfg.key_path("m03"), gh).commit(0, "late", "4" * 64))
                rec["commit_after_reveal"] = {"http": st, "error": body.get("error")}
                st, body = await post(s, f"{lurl}/ledger/submit", Party("m03", cfg.key_path("m03"), gh).seal("5" * 64, "6" * 64))
                rec["model_owner_tries_to_seal"] = {"http": st, "error": body.get("error")}
                rep = await run_online_audit(be.urls(), cfg.genesis, session=s)
                rec["final_audit"] = {"ok": rep["ok"], "refused": rep["reference"].get("refused_by_state_machine"),
                                      "accepted": rep["reference"].get("accepted")}
        finally:
            be.stop_all()
        out.append(rec)
        print(f"C {t}: {rec}", flush=True)
    return out


async def part_d(args):
    out = []
    for k in args.sizes:
        be = await boot(args, f"d_{k}", model_owners=4)
        try:
            async with aiohttp.ClientSession() as s:
                await current_leader(s, be.urls(), timeout=30)
                t0 = time.time()
                await fill(be, k, clients=16)
                fill_s = time.time() - t0
                await wait_converged(s, be.urls(), timeout=120)
                sampler = CpuSampler().start()
                on, off = [], []
                for r in range(args.trials_d):
                    t1 = time.perf_counter()
                    rep = await run_online_audit(be.urls(), be.cfg.genesis, session=s, timeout=300)
                    on.append((time.perf_counter() - t1) * 1000)
                    assert rep["ok"], rep["findings"][:3]
                sts = await statuses(s, be.urls())
                ci = min(st["commit_index"] for st in sts.values())
            for r in range(args.trials_d):
                t1 = time.perf_counter()
                rep = await run_offline_audit({n: be.data_dir(n) for n in be.cfg.node_ids}, be.cfg.genesis, ci)
                off.append((time.perf_counter() - t1) * 1000)
                assert rep["ok"]
            cpu = sampler.stop()
        finally:
            be.stop_all()
        out.append({"entries": k, "log_length": ci, "fill_s": fill_s, "online_audit_ms": on, "offline_audit_ms": off,
                    "online": stats(on), "offline": stats(off),
                    "other_cpu_cores_mean": cpu.get("other_cores_mean"), "other_cpu_cores_max": cpu.get("other_cores_max")})
        print(f"D {k}: online {stats(on)['mean']:.0f} ms, offline {stats(off)['mean']:.0f} ms", flush=True)
    return out


async def run(args):
    rng = random.Random(args.seed)
    res = {"experiment": "L4", "nodes": 3, "host": host_info()}
    out_dir = RESULTS / args.out
    if "a" in args.parts:
        res["A"] = await part_a(args, rng)
        save_json(out_dir / "part_a_restart_attacks.json", res["A"])
    if "b" in args.parts:
        res["B"] = await part_b(args, rng)
        save_json(out_dir / "part_b_running_edit_detection.json", res["B"])
    if "c" in args.parts:
        res["C"] = await part_c(args)
        save_json(out_dir / "part_c_forgery_and_rules.json", res["C"])
    if "d" in args.parts:
        res["D"] = await part_d(args)
        save_json(out_dir / f"part_d_audit_cost{args.suffix}.json", res["D"])
    save_json(out_dir / f"host{args.suffix}.json", res["host"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--parts", default="abcd")
    ap.add_argument("--trials-a", type=int, default=8)
    ap.add_argument("--trials-b", type=int, default=20)
    ap.add_argument("--trials-c", type=int, default=3)
    ap.add_argument("--trials-d", type=int, default=3)
    ap.add_argument("--sizes", type=int, nargs="+", default=[1000, 5000, 20000])
    ap.add_argument("--period", type=float, default=1.0)
    ap.add_argument("--profile", default="lan")
    ap.add_argument("--base-port", type=int, default=7701)
    ap.add_argument("--seed", type=int, default=44)
    ap.add_argument("--suffix", default="", help="appended to the part D and host file names (re-runs)")
    ap.add_argument("--work", default=str(REPO_ROOT / "distributed" / "ledger" / "runs" / "l4"))
    args = ap.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
