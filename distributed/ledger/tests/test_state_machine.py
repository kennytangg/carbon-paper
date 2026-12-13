"""Blind protocol rules, signatures and the hash chain, without any networking."""

from distributed.ledger.blind_sm import BlindStateMachine, verify_chain
from distributed.ledger.client import Party
from distributed.ledger.cluster import make_cluster
from distributed.ledger.crypto import sign_request, load_private_key

A, B, C, D = "a" * 64, "b" * 64, "c" * 64, "d" * 64


def setup(tmp_path):
    cfg = make_cluster(tmp_path, 3, model_owners=2)
    gh = cfg.genesis_hash
    parties = {p: Party(p, cfg.key_path(p), gh) for p in ("gt", "ev", "m01", "m02")}
    return cfg, BlindStateMachine(cfg.genesis), parties


def entry(req, ts=1):
    return {"type": "req", "req": req, "leader_ts_ms": ts}


def test_happy_path_builds_a_verifiable_chain(tmp_path):
    cfg, sm, p = setup(tmp_path)
    steps = [p["gt"].seal(A, B), p["m01"].commit(0, "E0", C), p["ev"].release(0, "R1", 10, D, False),
             p["m02"].commit(0, "E2", D), p["gt"].reveal(0, A)]
    results = [sm.apply(i + 1, 1, entry(r)) for i, r in enumerate(steps)]
    assert all(r["ok"] for r in results), results
    assert len(sm.chain) == 5 and sm.chain[0]["prev_hash"] == cfg.genesis_hash
    assert verify_chain(sm.chain, cfg.genesis_hash) is None
    assert sm.epochs[0]["revealed"] and sm.committed_models(0) == {"E0": C, "E2": D}


def test_noop_entries_do_not_enter_the_chain(tmp_path):
    cfg, sm, p = setup(tmp_path)
    assert sm.apply(1, 1, {"type": "noop", "leader": "n1"})["noop"]
    assert sm.chain == [] and sm.head == cfg.genesis_hash


def test_late_commit_is_refused(tmp_path):
    cfg, sm, p = setup(tmp_path)
    sm.apply(1, 1, entry(p["gt"].seal(A, B)))
    sm.apply(2, 1, entry(p["gt"].reveal(0, A)))
    r = sm.apply(3, 1, entry(p["m01"].commit(0, "late", C)))
    assert not r["ok"] and r["error"] == "late_commit"
    assert len(sm.chain) == 2


def test_wrong_reveal_is_refused(tmp_path):
    cfg, sm, p = setup(tmp_path)
    sm.apply(1, 1, entry(p["gt"].seal(A, B)))
    r = sm.apply(2, 1, entry(p["gt"].reveal(0, C)))
    assert not r["ok"] and r["error"] == "reveal_mismatch"
    assert not sm.epochs[0]["revealed"]
    # and the right digest still reveals afterwards
    assert sm.apply(3, 1, entry(p["gt"].reveal(0, A)))["ok"]


def test_reveal_of_unknown_epoch_and_double_reveal_refused(tmp_path):
    cfg, sm, p = setup(tmp_path)
    assert sm.apply(1, 1, entry(p["gt"].reveal(0, A)))["error"] == "unknown_epoch"
    sm.apply(2, 1, entry(p["gt"].seal(A, B)))
    sm.apply(3, 1, entry(p["gt"].reveal(0, A)))
    assert sm.apply(4, 1, entry(p["gt"].reveal(0, A)))["error"] == "already_revealed"


def test_bad_signature_is_refused(tmp_path):
    cfg, sm, p = setup(tmp_path)
    sm.apply(1, 1, entry(p["gt"].seal(A, B)))
    outsider = load_private_key(tmp_path / "keys" / "outsider.key")
    forged = sign_request(outsider, cfg.genesis_hash, "m01", "commit_left_grid",
                          {"epoch": 0, "model_id": "forged", "predictions_sha256": C})
    r = sm.apply(2, 1, entry(forged))
    assert not r["ok"] and r["error"] == "bad_signature"
    # a valid request whose body was edited after signing fails too
    good = p["m01"].commit(0, "E0", C)
    good["body"]["predictions_sha256"] = D
    assert sm.apply(3, 1, entry(good))["error"] == "bad_signature"
    assert len(sm.chain) == 1


def test_roles_are_enforced(tmp_path):
    cfg, sm, p = setup(tmp_path)
    assert sm.apply(1, 1, entry(p["m01"].seal(A, B)))["error"] == "role_not_allowed"
    sm.apply(2, 1, entry(p["gt"].seal(A, B)))
    assert sm.apply(3, 1, entry(p["m01"].reveal(0, A)))["error"] == "role_not_allowed"


def test_unknown_party_and_wrong_cluster_refused(tmp_path):
    cfg, sm, p = setup(tmp_path)
    key = load_private_key(tmp_path / "keys" / "outsider.key")
    r = sm.apply(1, 1, entry(sign_request(key, cfg.genesis_hash, "mallory", "seal_right_grid",
                                         {"sealed_sha256": A, "public_manifest_sha256": B})))
    assert r["error"] == "unknown_party"
    other = sign_request(p["gt"].key, "f" * 64, "gt", "seal_right_grid", {"sealed_sha256": A, "public_manifest_sha256": B})
    assert sm.apply(2, 1, entry(other))["error"] == "wrong_cluster"


def test_retry_with_same_nonce_is_applied_once(tmp_path):
    cfg, sm, p = setup(tmp_path)
    req = p["gt"].seal(A, B)
    r1 = sm.apply(1, 1, entry(req))
    r2 = sm.apply(2, 2, entry(req))
    assert r1["ok"] and r2["ok"] and r2["duplicate"] and r2["seq"] == r1["seq"]
    assert len(sm.chain) == 1


def test_duplicate_model_in_epoch_refused(tmp_path):
    cfg, sm, p = setup(tmp_path)
    sm.apply(1, 1, entry(p["gt"].seal(A, B)))
    sm.apply(2, 1, entry(p["m01"].commit(0, "E0", C)))
    assert sm.apply(3, 1, entry(p["m02"].commit(0, "E0", D)))["error"] == "duplicate_model"


def test_replicas_applying_the_same_log_agree(tmp_path):
    cfg, sm1, p = setup(tmp_path)
    sm2 = BlindStateMachine(cfg.genesis)
    log = [entry(p["gt"].seal(A, B), 5), {"type": "noop"}, entry(p["m01"].commit(0, "x", C), 7),
           entry(p["gt"].reveal(0, C), 9), entry(p["m02"].commit(0, "y", D), 11), entry(p["gt"].reveal(0, A), 12)]
    out1 = [sm1.apply(i + 1, 2, e) for i, e in enumerate(log)]
    out2 = [sm2.apply(i + 1, 2, e) for i, e in enumerate(log)]
    assert out1 == out2 and sm1.head == sm2.head and sm1.chain == sm2.chain


def test_editing_a_chain_entry_breaks_verification(tmp_path):
    cfg, sm, p = setup(tmp_path)
    sm.apply(1, 1, entry(p["gt"].seal(A, B)))
    sm.apply(2, 1, entry(p["m01"].commit(0, "E0", C)))
    chain = [dict(r) for r in sm.chain]
    chain[1]["body"] = {**chain[1]["body"], "predictions_sha256": D}
    assert verify_chain(chain, cfg.genesis_hash) == 1
