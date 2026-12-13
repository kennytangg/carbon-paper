"""Whole-cluster properties over real HTTP on localhost: election safety, log matching, leader
completeness across crashes and restarts, durability of committed entries, unavailability (not
inconsistency) without a majority, and client redirection."""

import asyncio
import random
from collections import defaultdict

import aiohttp

from distributed.ledger.client import LedgerClient, Party
from harness import InProcCluster

A, B, C = "a" * 64, "b" * 64, "c" * 64


def run(coro):
    return asyncio.run(coro)


def parties(cl):
    gh = cl.cfg.genesis_hash
    return {p: Party(p, cl.cfg.key_path(p), gh) for p in ("gt", "m01", "m02", "m03")}


def assert_election_safety(cl):
    by_term = defaultdict(set)
    for term, nid in cl.leaders:
        by_term[term].add(nid)
    bad = {t: s for t, s in by_term.items() if len(s) > 1}
    assert not bad, f"two leaders in one term: {bad}"


def assert_log_matching(cl):
    """If two logs hold an entry with the same index and term, they are identical up to it."""
    logs = {n: x.raft.log for n, x in cl.nodes.items()}
    ids = sorted(logs)
    for a in ids:
        for b in ids:
            if a >= b:
                continue
            la, lb = logs[a], logs[b]
            for i in range(min(len(la), len(lb)) - 1, 0, -1):
                if la[i].term == lb[i].term:
                    for j in range(1, i + 1):
                        assert la[j].term == lb[j].term and la[j].data == lb[j].data, (a, b, i, j)
                    break


def test_election_safety_and_completeness_under_leader_crashes(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 5)
        await cl.start_all()
        p = parties(cl)
        acked = []   # (index, entry_hash) of every acknowledged write
        try:
            async with LedgerClient(cl.cfg.urls(), max_wait=20) as c:
                req = p["gt"].seal(A, B)
                r = await c.submit(req)
                assert r["ok"]
                acked.append((r["index"], r["entry_hash"], req["nonce"]))
                for round_ in range(6):
                    for k in range(5):
                        req = p["m01"].commit(0, f"r{round_}k{k}", C)
                        r = await c.submit(req)
                        assert r["ok"], r
                        acked.append((r["index"], r["entry_hash"], req["nonce"]))
                    leader = await cl.wait_leader()
                    await cl.crash(leader)
                    new = await cl.wait_leader()
                    assert new != leader
                    # leader completeness: the new leader's log holds every acknowledged entry
                    nl = cl.nodes[new]
                    for idx, h, nonce in acked:
                        assert nl.raft.log[idx].data["req"]["nonce"] == nonce
                    await cl.start(leader)
                await cl.wait_converged()
            assert_election_safety(cl)
            assert_log_matching(cl)
            terms = sorted({t for t, _ in cl.leaders})
            assert len(terms) >= 7
            for x in cl.nodes.values():
                hashes = {rec["raft_index"]: rec["entry_hash"] for rec in x.sm.chain}
                for idx, h, _ in acked:
                    assert hashes.get(idx) == h, (x.id, idx)
        finally:
            await cl.stop_all()
    run(go())


def test_committed_entry_survives_leader_crash(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        p = parties(cl)
        try:
            async with LedgerClient(cl.cfg.urls()) as c:
                req = p["gt"].seal(A, B)
                r = await c.submit(req)
                assert r["ok"]
                old = await cl.wait_leader()
                await cl.crash(old)                  # crash right after the commit was acknowledged
                new = await cl.wait_leader()
                assert new != old
                nl = cl.nodes[new]
                # leader completeness: the new leader's log holds the acknowledged entry at its index
                assert nl.raft.log[r["index"]].data["req"]["nonce"] == req["nonce"]
                # it applies it once it has committed an entry of its own term (its no-op)
                for _ in range(250):
                    if nl.sm.chain:
                        break
                    await asyncio.sleep(0.02)
                assert nl.sm.chain[0]["entry_hash"] == r["entry_hash"]
                r2 = await c.submit(p["m01"].commit(0, "after", C))
                assert r2["ok"] and r2["seq"] == 1
                await cl.start(old)                  # the old leader rejoins and catches up
                await cl.wait_converged()
                heads = {n: x.sm.head for n, x in cl.nodes.items()}
                assert len(set(heads.values())) == 1, heads
        finally:
            await cl.stop_all()
    run(go())


def test_random_crashes_keep_logs_consistent(tmp_path):
    async def go():
        rng = random.Random(7)
        cl = InProcCluster(tmp_path, 5)
        await cl.start_all()
        p = parties(cl)
        acked = {}
        try:
            async with LedgerClient(cl.cfg.urls(), max_wait=20) as c:
                assert (await c.submit(p["gt"].seal(A, B)))["ok"]
                down = []
                for step in range(12):
                    for k in range(3):
                        r = await c.submit(p[rng.choice(["m01", "m02", "m03"])].commit(0, f"s{step}k{k}", C))
                        assert r["ok"], r
                        acked[r["index"]] = r["entry_hash"]
                    if down and (len(down) == 2 or rng.random() < 0.5):
                        await cl.start(down.pop(0))
                    else:
                        victim = rng.choice(sorted(cl.nodes))
                        await cl.crash(victim)
                        down.append(victim)
                for nid in down:
                    await cl.start(nid)
                await cl.wait_converged(30)
            assert_election_safety(cl)
            assert_log_matching(cl)
            for x in cl.nodes.values():
                got = {rec["raft_index"]: rec["entry_hash"] for rec in x.sm.chain}
                assert all(got.get(i) == h for i, h in acked.items()), x.id
                assert x.raft.stats["safety_violations"] == 0
        finally:
            await cl.stop_all()
    run(go())


def test_no_majority_means_unavailable_not_inconsistent(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        p = parties(cl)
        try:
            async with LedgerClient(cl.cfg.urls(), max_wait=3) as c:
                assert (await c.submit(p["gt"].seal(A, B)))["ok"]
                leader = await cl.wait_leader()
                others = [n for n in cl.nodes if n != leader]
                for n in others:
                    await cl.crash(n)
                before = cl.nodes[leader].raft.commit_index
                req = p["m01"].commit(0, "nomajority", C)
                r = await c.submit(req)
                assert not r["ok"] and r.get("gave_up")
                assert cl.nodes[leader].raft.commit_index == before
                await asyncio.sleep(0.8)   # CheckQuorum: the lone leader steps down
                assert cl.nodes[leader].raft.role != "leader"
                for n in others:
                    await cl.start(n)
                r = await c.submit(req, max_wait=20)   # same nonce: applied at most once
                assert r["ok"], r
                await cl.wait_converged()
                assert len({x.sm.head for x in cl.nodes.values()}) == 1
        finally:
            await cl.stop_all()
    run(go())


def test_follower_redirects_client_to_leader(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        p = parties(cl)
        try:
            leader = await cl.wait_leader()
            await asyncio.sleep(0.2)
            follower = next(n for n in cl.nodes if n != leader)
            async with aiohttp.ClientSession() as s:
                async with s.post(f"{cl.cfg.url(follower)}/ledger/submit", json=p["gt"].seal(A, B),
                                  allow_redirects=False) as r:
                    body = await r.json()
                    assert r.status == 307 and body["leader"] == leader
                    assert r.headers["Location"] == f"{cl.cfg.url(leader)}/ledger/submit"
        finally:
            await cl.stop_all()
    run(go())


def test_bad_signature_refused_at_api_and_not_logged(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        p = parties(cl)
        try:
            async with LedgerClient(cl.cfg.urls()) as c:
                assert (await c.submit(p["gt"].seal(A, B)))["ok"]
                leader = cl.nodes[await cl.wait_leader()]
                before = leader.raft.last_index()
                forged = Party("m01", cl.cfg.path.parent / "keys" / "outsider.key", cl.cfg.genesis_hash).commit(0, "f", C)
                r = await c.submit(forged)
                assert r["status"] == 403 and r["error"] == "bad_signature" and r["logged"] is False
                assert leader.raft.last_index() == before
                late = await c.submit(p["gt"].reveal(0, A))
                assert late["ok"]
                r = await c.submit(p["m02"].commit(0, "late", C))
                assert r["status"] == 409 and r["error"] == "late_commit"
        finally:
            await cl.stop_all()
    run(go())
