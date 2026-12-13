"""Raft handlers called directly (no network): vote rules, log matching, truncation, persistence."""

import asyncio

from distributed.ledger.raft import RaftNode, Timing
from distributed.ledger.storage import LogStore


async def _no_transport(peer, rpc, payload, timeout_ms):
    raise ConnectionError("no network in unit tests")


def make_node(tmp_path, nid="n1", ids=("n1", "n2", "n3")):
    store = LogStore(tmp_path / nid)
    applied = []

    def apply(i, t, d):
        applied.append((i, t, d))
        return {"ok": True, "index": i}
    node = RaftNode(nid, list(ids), store, apply, _no_transport, Timing(election_min_ms=10_000, election_max_ms=20_000))
    return node, applied


def run(coro):
    return asyncio.run(coro)


def ae(term, prev, prev_term, entries, commit, leader="n2"):
    return {"term": term, "leader": leader, "prev_index": prev, "prev_term": prev_term,
            "entries": [[t, {"type": "noop", "tag": tag}] for t, tag in entries], "commit": commit}


def test_one_vote_per_term_and_persisted(tmp_path):
    async def go():
        node, _ = make_node(tmp_path)
        r1 = await node.on_vote({"term": 3, "candidate": "n2", "last_log_index": 0, "last_log_term": 0})
        r2 = await node.on_vote({"term": 3, "candidate": "n3", "last_log_index": 5, "last_log_term": 3})
        assert r1["granted"] and not r2["granted"]
        node.store.close()
        node2, _ = make_node(tmp_path)   # restart: vote must survive
        assert node2.current_term == 3 and node2.voted_for == "n2"
        r3 = await node2.on_vote({"term": 3, "candidate": "n3", "last_log_index": 5, "last_log_term": 3})
        assert not r3["granted"]
        node2.store.close()
    run(go())


def test_vote_denied_to_less_up_to_date_log(tmp_path):
    async def go():
        node, _ = make_node(tmp_path)
        await node.on_append(ae(2, 0, 0, [(1, "a"), (2, "b")], 0))
        # candidate with a shorter log of the same last term
        r = await node.on_vote({"term": 4, "candidate": "n3", "last_log_index": 1, "last_log_term": 2})
        assert not r["granted"] and r["term"] == 4
        # candidate whose last term is older
        r = await node.on_vote({"term": 5, "candidate": "n3", "last_log_index": 9, "last_log_term": 1})
        assert not r["granted"]
        r = await node.on_vote({"term": 6, "candidate": "n3", "last_log_index": 2, "last_log_term": 2})
        assert r["granted"]
        node.store.close()
    run(go())


def test_append_rejects_when_prev_does_not_match(tmp_path):
    async def go():
        node, _ = make_node(tmp_path)
        r = await node.on_append(ae(1, 3, 1, [(1, "x")], 0))
        assert not r["success"] and r["conflict_index"] == 1
        await node.on_append(ae(1, 0, 0, [(1, "a"), (1, "b")], 0))
        r = await node.on_append(ae(2, 2, 2, [(2, "c")], 0))       # term at index 2 is 1, not 2
        assert not r["success"] and r["conflict_term"] == 1 and r["conflict_index"] == 1
        r = await node.on_append(ae(1, 2, 1, [], 0, leader="n2"))  # stale term is refused
        assert not r["success"] and r["term"] == 2
        node.store.close()
    run(go())


def test_conflicting_suffix_is_truncated_and_disk_matches(tmp_path):
    async def go():
        node, _ = make_node(tmp_path)
        await node.on_append(ae(1, 0, 0, [(1, "a"), (1, "b"), (1, "c")], 1))
        r = await node.on_append(ae(2, 1, 1, [(2, "B"), (2, "C")], 1, leader="n3"))
        assert r["success"] and r["match_index"] == 3
        assert [(e.term, e.data["tag"]) for e in node.log[1:]] == [(1, "a"), (2, "B"), (2, "C")]
        node.store.close()
        node2, _ = make_node(tmp_path)
        assert [(e.term, e.data["tag"]) for e in node2.log[1:]] == [(1, "a"), (2, "B"), (2, "C")]
        node2.store.close()
    run(go())


def test_commit_index_is_min_of_leader_commit_and_last_new_entry(tmp_path):
    async def go():
        node, applied = make_node(tmp_path)
        await node.start()
        await node.on_append(ae(1, 0, 0, [(1, "a"), (1, "b")], 10))
        assert node.commit_index == 2
        await asyncio.sleep(0.05)
        assert [i for i, _, _ in applied] == [1, 2]
        # a heartbeat that only proves the prefix up to 1 must not commit beyond what it matched
        node2, _ = make_node(tmp_path / "other")
        await node2.on_append(ae(1, 0, 0, [(1, "a"), (1, "b"), (1, "c")], 0))
        await node2.on_append(ae(1, 1, 1, [], 3))
        assert node2.commit_index == 1
        await node.stop()
        node2.store.close()
    run(go())


def test_duplicate_append_is_idempotent(tmp_path):
    async def go():
        node, _ = make_node(tmp_path)
        req = ae(1, 0, 0, [(1, "a"), (1, "b")], 0)
        await node.on_append(req)
        await node.on_append(req)
        assert node.last_index() == 2
        node.store.close()
        node2, _ = make_node(tmp_path)
        assert node2.last_index() == 2
        node2.store.close()
    run(go())


def test_torn_tail_is_dropped_at_load(tmp_path):
    async def go():
        node, _ = make_node(tmp_path)
        await node.on_append(ae(1, 0, 0, [(1, "a"), (1, "b")], 0))
        node.store.close()
        with open(tmp_path / "n1" / "log.jsonl", "ab") as f:
            f.write(b'{"e":{"type":"noop"},"i":3,"t"')   # crash in the middle of a write
        node2, _ = make_node(tmp_path)
        assert node2.last_index() == 2 and node2.store.load_notes
        node2.store.close()
    run(go())
