"""
Cross-replica audit: the integrity check that Raft does not provide.

Raft's AppendEntries consistency check compares only (index, term). An operator who edits the
CONTENT of an entry on one replica's disk, keeping its index and term, passes that check forever.
The audit therefore compares content:

  1. Each replica reports, for its committed prefix 1..commitIndex, the SHA-256 of every log line
     as it is ON DISK, and (if it is running) of the same entry as it is held IN MEMORY.
     disk != memory  -> the file was edited after the replica loaded it.
  2. For every index, the versions held by the replicas that have it committed are compared.
     Raft guarantees committed entries are identical on all replicas, so any difference is
     tampering (or a bug). The version held by the most replicas, preferring versions whose
     signature verifies, is the reference; the others are flagged with replica and index.
  3. The reference log is replayed through a fresh BlindStateMachine: every signature is checked,
     protocol rules are re-enforced, the hash chain is rebuilt and verified, and each running
     replica's in-memory chain head is compared with the replayed head at the same index.

Attribution needs an honest majority among the replicas that are compared at that index (or, for
edits of signed fields, a single honest copy, because a forged edit fails its signature). With a
tie between two validly signed versions the finding is reported as unresolved.

CLI:
  python -m distributed.ledger.audit --cluster runs/demo/cluster.json            (online, via HTTP)
  python -m distributed.ledger.audit --cluster runs/demo/cluster.json --offline  (reads data dirs)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

from .blind_sm import BlindStateMachine, Rejected, verify_chain
from .cluster import genesis_hash, load_cluster

PAGE = 5000


# Views ----------------------------------------------------------------------------------------

def disk_line_hashes(log_path, upto: Optional[int] = None) -> List[str]:
    p = Path(log_path)
    if not p.exists():
        return []
    data = p.read_bytes()
    out, pos = [], 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        if nl < 0 or (upto is not None and len(out) >= upto):
            break
        out.append(hashlib.sha256(data[pos:nl]).hexdigest())
        pos = nl + 1
    return out


def offline_view(data_dir, commit_index: Optional[int] = None) -> Dict[str, Any]:
    """View of a replica read from its data directory only (the replica may be stopped)."""
    d = Path(data_dir)
    hashes = disk_line_hashes(d / "log.jsonl")
    if commit_index is None:
        hint = d / "commit_hint.json"
        commit_index = json.loads(hint.read_text())["commit_index"] if hint.exists() else 0
    commit_index = min(commit_index, len(hashes))
    gh = None
    gfile = d / "genesis_hash"
    if gfile.exists():
        gh = gfile.read_text().strip()
    return {"reachable": True, "source": "disk", "commit_index": commit_index, "last_applied": None,
            "genesis_hash": gh, "disk_hashes": hashes[:commit_index], "memory_hashes": None,
            "chain_head": None, "chain_applied_index": None}


def offline_records(data_dir, indices: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    from .storage import read_log_records
    want = set(indices)
    if not want:
        return {}
    recs = read_log_records(Path(data_dir) / "log.jsonl", min(want), max(want))
    return {r["i"]: r for r in recs if r.get("i") in want}


# Analysis --------------------------------------------------------------------------------------

def _flat(obj: Any, prefix: str = "") -> Dict[str, Any]:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            out.update(_flat(v, f"{prefix}{k}."))
        return out
    return {prefix[:-1]: obj}


def _changed_fields(a: Dict[str, Any], b: Dict[str, Any]) -> List[str]:
    fa, fb = _flat(a), _flat(b)
    return sorted(k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k))


def _signature_ok(sm: BlindStateMachine, rec: Dict[str, Any]) -> Optional[bool]:
    e = rec.get("e") if isinstance(rec, dict) else None
    if not isinstance(e, dict) or e.get("type") != "req":
        return None
    try:
        sm.precheck(e.get("req"))
        return True
    except Rejected:
        return False


RecordFetcher = Callable[[str, List[int]], Awaitable[Dict[int, Dict[str, Any]]]]


async def analyze(genesis: Dict[str, Any], views: Dict[str, Dict[str, Any]],
                  fetch_records: RecordFetcher) -> Dict[str, Any]:
    t0 = time.perf_counter()
    gh = genesis_hash(genesis)
    findings: List[Dict[str, Any]] = []
    reps: Dict[str, Dict[str, Any]] = {}
    live = {rid: v for rid, v in views.items() if v.get("reachable")}

    for rid, v in views.items():
        if not v.get("reachable"):
            reps[rid] = {"reachable": False, "error": v.get("error")}
            continue
        r = {"reachable": True, "source": v.get("source", "http"), "commit_index": v["commit_index"],
             "last_applied": v.get("last_applied"), "genesis_ok": v.get("genesis_hash") in (None, gh),
             "divergent_indices": [], "first_divergence": None}
        if not r["genesis_ok"]:
            findings.append({"replica": rid, "kind": "genesis_mismatch", "detail": v.get("genesis_hash")})
        if len(v["disk_hashes"]) < v["commit_index"]:
            findings.append({"replica": rid, "kind": "disk_shorter_than_commit",
                             "detail": f"{len(v['disk_hashes'])} lines on disk, commitIndex {v['commit_index']}"})
        mem = v.get("memory_hashes")
        if mem is not None:
            mism = [i + 1 for i, (a, b) in enumerate(zip(v["disk_hashes"], mem)) if a != b]
            r["disk_matches_memory"] = not mism
            for i in mism:
                findings.append({"replica": rid, "index": i, "kind": "disk_differs_from_memory",
                                 "detail": "entry on disk changed after this replica loaded it"})
        reps[rid] = r

    # Cross-replica comparison of the committed prefixes.
    sm_check = BlindStateMachine(genesis)
    max_ci = max((v["commit_index"] for v in live.values()), default=0)
    ref_hash: Dict[int, str] = {}
    unresolved: List[Dict[str, Any]] = []
    divergent_votes: Dict[int, Dict[str, str]] = {}
    for i in range(1, max_ci + 1):
        votes = {rid: v["disk_hashes"][i - 1] for rid, v in live.items()
                 if v["commit_index"] >= i and len(v["disk_hashes"]) >= i}
        if len(set(votes.values())) <= 1:
            if votes:
                ref_hash[i] = next(iter(votes.values()))
            continue
        divergent_votes[i] = votes

    # Classify each divergent index by fetching one copy of every version.
    for i, votes in divergent_votes.items():
        by_hash: Dict[str, List[str]] = defaultdict(list)
        for rid, h in votes.items():
            by_hash[h].append(rid)
        versions = []
        for h, holders in by_hash.items():
            rec = (await fetch_records(holders[0], [i])).get(i)
            versions.append({"hash": h, "holders": sorted(holders), "record": rec,
                             "signature_ok": _signature_ok(sm_check, rec) if rec else None})
        versions.sort(key=lambda x: (x["signature_ok"] is not False, len(x["holders"])), reverse=True)
        top = versions[0]
        tie = len(versions) > 1 and (versions[1]["signature_ok"] is not False) == (top["signature_ok"] is not False) \
            and len(versions[1]["holders"]) == len(top["holders"])
        if tie:
            unresolved.append({"index": i, "versions": [{"holders": x["holders"], "hash": x["hash"],
                                                         "signature_ok": x["signature_ok"]} for x in versions]})
            continue
        ref_hash[i] = top["hash"]
        for x in versions[1:]:
            changed = _changed_fields(top["record"] or {}, x["record"] or {}) if top["record"] and x["record"] else []
            for rid in x["holders"]:
                reps[rid]["divergent_indices"].append(i)
                findings.append({"replica": rid, "index": i, "kind": "content_divergence",
                                 "signature_ok": x["signature_ok"], "fields_changed": changed,
                                 "reference_holders": top["holders"],
                                 "detail": "committed entry differs from the reference copy; (index, term) are equal, "
                                           "so Raft's consistency check passes"})
    for rid, r in reps.items():
        if r.get("divergent_indices"):
            r["first_divergence"] = min(r["divergent_indices"])
            r["n_divergent"] = len(r["divergent_indices"])
            r["divergent_indices"] = r["divergent_indices"][:100]

    # Replay the reference log: signatures, protocol rules, hash chain.
    reference: Dict[str, Any] = {"entries_checked": 0}
    if live and max_ci:
        def score(rid: str) -> tuple:
            return (len(reps[rid].get("divergent_indices", [])) == 0, live[rid]["commit_index"])
        ref_rid = max(live, key=score)
        upto = min(live[ref_rid]["commit_index"], max(ref_hash) if ref_hash else 0)
        records: Dict[int, Dict[str, Any]] = {}
        for lo in range(1, upto + 1, PAGE):
            records.update(await fetch_records(ref_rid, list(range(lo, min(upto, lo + PAGE - 1) + 1))))
        for i in reps[ref_rid].get("divergent_indices", []):  # patch with the reference version
            holder = next((rid for rid, v in live.items() if v["commit_index"] >= i and len(v["disk_hashes"]) >= i
                           and v["disk_hashes"][i - 1] == ref_hash.get(i)), None)
            if holder:
                records.update(await fetch_records(holder, [i]))
        sm = BlindStateMachine(genesis)
        heads: Dict[int, str] = {}
        sig_bad, parse_bad = [], []
        for i in range(1, upto + 1):
            rec = records.get(i)
            if rec is None or "parse_error" in rec or rec.get("i") != i:
                parse_bad.append(i)
                heads[i] = sm.head
                continue
            res = sm.apply(i, rec["t"], rec["e"])
            if not res.get("ok") and res.get("error") == "bad_signature":
                sig_bad.append(i)
            heads[i] = sm.head
        bad_seq = verify_chain(sm.chain, gh)
        reference = {"replica": ref_rid, "entries_checked": upto, "chain_length": len(sm.chain),
                     "chain_head": sm.head, "chain_ok": bad_seq is None, "first_bad_seq": bad_seq,
                     "unparseable": parse_bad, "refused_by_state_machine": dict(
                         (k.split(":", 1)[1], v) for k, v in sm.counts.items() if k.startswith("rejected:")),
                     "bad_signature_indices": sig_bad[:100],
                     "accepted": sum(v for k, v in sm.counts.items() if k.startswith("accepted:"))}
        if parse_bad:
            findings.append({"replica": ref_rid, "kind": "unparseable_reference", "indices": parse_bad[:20]})
        # In-memory chain heads of running replicas must equal the replayed head at the same index.
        for rid, v in live.items():
            ai, head = v.get("chain_applied_index"), v.get("chain_head")
            if head is None or not ai or ai > upto:
                continue
            ok = heads.get(ai) == head
            reps[rid]["memory_chain_ok"] = ok
            if not ok:
                findings.append({"replica": rid, "index": ai, "kind": "memory_chain_mismatch",
                                 "detail": "replica's in-memory chain head differs from the replayed reference"})

    tampered = sorted({f["replica"] for f in findings if "replica" in f and f["kind"] != "unparseable_reference"})
    return {
        "ok": not findings and not unresolved and reference.get("chain_ok", True),
        "checked_at": time.time(),
        "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
        "genesis_hash": gh,
        "replicas_total": len(views),
        "replicas_reachable": len(live),
        "max_commit_index": max_ci,
        "indices_divergent": sorted(divergent_votes)[:200],
        "replicas": reps,
        "reference": reference,
        "findings": findings[:500],
        "n_findings": len(findings),
        "unresolved": unresolved[:50],
        "tampered_replicas": tampered,
    }


# Online and offline drivers -------------------------------------------------------------------------

async def run_online_audit(urls: Dict[str, str], genesis: Dict[str, Any], session=None,
                           timeout: float = 30.0) -> Dict[str, Any]:
    import aiohttp
    own = session is None
    session = session or aiohttp.ClientSession()
    try:
        async def view(rid: str, url: str):
            try:
                async with session.get(f"{url}/audit/log", params={"full": "0"},
                                       timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                    if r.status != 200:
                        return rid, {"reachable": False, "error": f"HTTP {r.status}"}
                    v = await r.json()
                    v["reachable"] = True
                    v["source"] = "http"
                    return rid, v
            except Exception as ex:
                return rid, {"reachable": False, "error": f"{type(ex).__name__}: {ex}"}

        views = dict(await asyncio.gather(*(view(rid, u) for rid, u in urls.items())))

        async def fetch(rid: str, indices: List[int]) -> Dict[int, Dict[str, Any]]:
            if not indices:
                return {}
            lo, hi = min(indices), max(indices)
            async with session.get(f"{urls[rid]}/audit/log", params={"full": "1", "from": str(lo), "to": str(hi)},
                                   timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                recs = (await r.json())["records"]
            want = set(indices)
            return {k + lo: rec for k, rec in enumerate(recs) if k + lo in want}

        return await analyze(genesis, views, fetch)
    finally:
        if own:
            await session.close()


async def run_offline_audit(data_dirs: Dict[str, Path], genesis: Dict[str, Any],
                            commit_index: Optional[int] = None) -> Dict[str, Any]:
    views = {rid: offline_view(d, commit_index) for rid, d in data_dirs.items()}

    async def fetch(rid: str, indices: List[int]) -> Dict[int, Dict[str, Any]]:
        return offline_records(data_dirs[rid], indices)

    return await analyze(genesis, views, fetch)


def print_report(rep: Dict[str, Any]) -> None:
    print(f"audit ok={rep['ok']}  replicas {rep['replicas_reachable']}/{rep['replicas_total']} reachable  "
          f"max commitIndex {rep['max_commit_index']}  {rep['duration_ms']} ms")
    ref = rep.get("reference") or {}
    if ref.get("replica"):
        print(f"  reference {ref['replica']}: {ref['entries_checked']} entries replayed, chain {ref['chain_length']} "
              f"entries, chain_ok={ref['chain_ok']}, refused={ref['refused_by_state_machine']}")
    for rid, r in rep["replicas"].items():
        print(f"  {rid}: {json.dumps({k: v for k, v in r.items() if k != 'divergent_indices'})}")
    for f in rep["findings"][:20]:
        print(f"  FINDING {f}")
    for u in rep["unresolved"][:10]:
        print(f"  UNRESOLVED {u}")
    if rep["tampered_replicas"]:
        print(f"  tampered replicas: {rep['tampered_replicas']}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Audit the replicated blind ledger across replicas")
    ap.add_argument("--cluster", required=True)
    ap.add_argument("--offline", action="store_true", help="read each replica's data dir instead of HTTP")
    ap.add_argument("--data-dir", action="append", default=[], help="id=path (offline), repeatable")
    ap.add_argument("--commit-index", type=int, default=None, help="offline: compare 1..K (default: commit hints)")
    ap.add_argument("--json", help="write the full report here")
    args = ap.parse_args()
    cfg = load_cluster(args.cluster)
    if args.offline:
        dirs = {nid: cfg.data_dir(nid) for nid in cfg.node_ids}
        for spec in args.data_dir:
            nid, path = spec.split("=", 1)
            dirs[nid] = Path(path)
        rep = asyncio.run(run_offline_audit(dirs, cfg.genesis, args.commit_index))
    else:
        rep = asyncio.run(run_online_audit(cfg.urls(), cfg.genesis))
    print_report(rep)
    if args.json:
        Path(args.json).write_text(json.dumps(rep, indent=2), encoding="utf-8")
    sys.exit(0 if rep["ok"] else 2)


if __name__ == "__main__":
    main()
