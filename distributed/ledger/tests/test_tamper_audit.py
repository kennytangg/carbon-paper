"""Raft checks only (index, term). Content edits on one replica's disk pass Raft but not the audit."""

import asyncio

from distributed.ledger import tamper
from distributed.ledger.audit import run_offline_audit, run_online_audit
from distributed.ledger.client import LedgerClient, Party
from distributed.ledger.crypto import load_private_key, sign_request
from harness import InProcCluster

A, B, C = "a" * 64, "b" * 64, "c" * 64


def run(coro):
    return asyncio.run(coro)


async def fill(cl, n=10):
    gh = cl.cfg.genesis_hash
    gt, m = Party("gt", cl.cfg.key_path("gt"), gh), Party("m01", cl.cfg.key_path("m01"), gh)
    async with LedgerClient(cl.cfg.urls()) as c:
        assert (await c.submit(gt.seal(A, B)))["ok"]
        for k in range(n):
            assert (await c.submit(m.commit(0, f"model{k}", C)))["ok"]
    await cl.wait_converged()


async def more(cl, n=5, tag="more"):
    gh = cl.cfg.genesis_hash
    m = Party("m02", cl.cfg.key_path("m02"), gh)
    async with LedgerClient(cl.cfg.urls()) as c:
        for k in range(n):
            assert (await c.submit(m.commit(0, f"{tag}{k}", C)))["ok"]
    await cl.wait_converged()


def test_content_edit_passes_raft_but_audit_pinpoints_it(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        try:
            await fill(cl)
            leader = await cl.wait_leader()
            victim = next(n for n in cl.nodes if n != leader)
            await cl.crash(victim)
            path = cl.cfg.data_dir(victim) / "log.jsonl"
            idx = tamper.client_entry_indices(path, "commit_left_grid")[3]
            tamper.flip_hex(path, idx)
            await cl.start(victim)
            await more(cl)                       # Raft keeps going with the tampered replica in it
            ld = cl.nodes[await cl.wait_leader()]
            if ld.id != victim:
                assert ld.raft.match_index[victim] == ld.raft.last_index()
            rep = await run_online_audit(cl.cfg.urls(), cl.cfg.genesis)
            assert not rep["ok"]
            assert rep["tampered_replicas"] == [victim]
            f = [x for x in rep["findings"] if x["kind"] == "content_divergence"]
            assert [(x["replica"], x["index"]) for x in f] == [(victim, idx)]
            assert f[0]["signature_ok"] is False
            assert f[0]["fields_changed"] == ["e.req.body.predictions_sha256"]
            # the restarted replica's in-memory chain was built from the edited entry
            assert any(x["kind"] == "memory_chain_mismatch" and x["replica"] == victim for x in rep["findings"])
        finally:
            await cl.stop_all()
    run(go())


def test_reorder_with_valid_signatures_is_caught_by_comparison(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        try:
            await fill(cl)
            leader = await cl.wait_leader()
            victim = next(n for n in cl.nodes if n != leader)
            await cl.crash(victim)
            path = cl.cfg.data_dir(victim) / "log.jsonl"
            ids = tamper.client_entry_indices(path, "commit_left_grid")
            tamper.swap_entries(path, ids[1], ids[4])
            await cl.start(victim)
            await more(cl)
            rep = await run_online_audit(cl.cfg.urls(), cl.cfg.genesis)
            assert rep["tampered_replicas"] == [victim]
            idx = sorted(x["index"] for x in rep["findings"] if x["kind"] == "content_divergence")
            assert idx == sorted([ids[1], ids[4]])
            assert all(x["signature_ok"] for x in rep["findings"] if x["kind"] == "content_divergence")
        finally:
            await cl.stop_all()
    run(go())


def test_insider_resign_caught_only_by_replica_comparison(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        try:
            await fill(cl)
            await cl.stop_all()
            victim = "n3"
            path = cl.cfg.data_dir(victim) / "log.jsonl"
            idx = tamper.client_entry_indices(path, "commit_left_grid")[2]
            tamper.resign_entry(path, idx, cl.cfg.key_path("m01"), {"predictions_sha256": "e" * 64})
            rep = await run_offline_audit({n: cl.cfg.data_dir(n) for n in cl.cfg.node_ids}, cl.cfg.genesis)
            f = [x for x in rep["findings"] if x["kind"] == "content_divergence"]
            assert [(x["replica"], x["index"], x["signature_ok"]) for x in f] == [(victim, idx, True)]
        finally:
            await cl.stop_all()
    run(go())


def test_edit_while_running_shows_disk_differs_from_memory(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        try:
            await fill(cl)
            victim = "n2"
            path = cl.cfg.data_dir(victim) / "log.jsonl"
            idx = tamper.client_entry_indices(path, "commit_left_grid")[0]
            tamper.flip_hex(path, idx)
            rep = await run_online_audit(cl.cfg.urls(), cl.cfg.genesis)
            kinds = {(x["replica"], x["kind"], x.get("index")) for x in rep["findings"]}
            assert (victim, "disk_differs_from_memory", idx) in kinds
            assert (victim, "content_divergence", idx) in kinds
            assert rep["tampered_replicas"] == [victim]
        finally:
            await cl.stop_all()
    run(go())


def test_forged_entry_injected_by_a_leader_is_refused_everywhere(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        try:
            await fill(cl, 3)
            leader = cl.nodes[await cl.wait_leader()]
            outsider = load_private_key(cl.cfg.path.parent / "keys" / "outsider.key")
            forged = sign_request(outsider, cl.cfg.genesis_hash, "m01", "commit_left_grid",
                                  {"epoch": 0, "model_id": "forged", "predictions_sha256": C})
            data = {"type": "req", "req": forged, "leader_ts_ms": 1}
            idx, res = await leader.raft.submit(data, 5)
            assert not res["ok"] and res["error"] == "bad_signature"
            await cl.wait_converged()
            for x in cl.nodes.values():
                assert all(r["model_id"] != "forged" for r in (rec["body"] for rec in x.sm.chain) if "model_id" in r)
                assert x.sm.rejected[-1]["error"] == "bad_signature"
            rep = await run_online_audit(cl.cfg.urls(), cl.cfg.genesis)
            assert rep["ok"] and rep["reference"]["refused_by_state_machine"] == {"bad_signature": 1}
        finally:
            await cl.stop_all()
    run(go())


def test_clean_cluster_audits_ok(tmp_path):
    async def go():
        cl = InProcCluster(tmp_path, 3)
        await cl.start_all()
        try:
            await fill(cl, 5)
            rep = await run_online_audit(cl.cfg.urls(), cl.cfg.genesis)
            assert rep["ok"] and not rep["findings"] and rep["reference"]["chain_ok"]
            assert rep["reference"]["accepted"] == 6
        finally:
            await cl.stop_all()
    run(go())
