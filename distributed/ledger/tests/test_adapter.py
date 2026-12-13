"""The BlindLedger-compatible adapter: same method names, same refusals, signed and replicated."""

import asyncio

import pytest

from harness import InProcCluster
from distributed.ledger.adapter import ReplicatedBlindLedger


def test_adapter_runs_the_blind_protocol(tmp_path):
    sealed, manifest, preds, wrong = (tmp_path / n for n in ("sealed.bin", "manifest.bin", "preds.bin", "wrong.bin"))
    sealed.write_bytes(b"field data")
    manifest.write_bytes(b"public manifest")
    preds.write_bytes(b"predictions")
    wrong.write_bytes(b"something else")

    def protocol(cluster_path):
        led = ReplicatedBlindLedger(cluster_path)
        s = led.seal_ground_truth(sealed, manifest)
        assert s["kind"] == "seal_right_grid" and s["party"] == "gt" and s["prev_hash"] == led.GENESIS
        c = led.commit_predictions("E2_loro_lightgbm", preds)
        assert c["kind"] == "commit_left_grid" and c["prev_hash"] == s["entry_hash"]
        r = led.append("release_training_labels", fold_target_region="R1", n_labels=10,
                       labels_sha256="d" * 64, target_region_released=False)
        assert r["party"] == "ev"
        with pytest.raises(RuntimeError, match="does not match"):
            led.reveal_ground_truth(wrong)
        assert led.committed_models() == {"E2_loro_lightgbm": c["predictions_sha256"]}
        led.reveal_ground_truth(sealed)
        with pytest.raises(RuntimeError, match="late predictions are not blind"):
            led.commit_predictions("late_model", preds)
        assert led.verify()
        kinds = [e["kind"] for e in led.current_epoch()]
        assert kinds == ["seal_right_grid", "commit_left_grid", "release_training_labels", "reveal_right_grid"]
        assert len(led.entries()) == 4

    async def go():
        cl = InProcCluster(tmp_path / "cluster", 3)
        await cl.start_all()
        try:
            await cl.wait_leader()
            await asyncio.to_thread(protocol, cl.cfg.path)
        finally:
            await cl.stop_all()
    asyncio.run(go())


def test_open_ledger_defaults_to_the_local_file(tmp_path, monkeypatch):
    from estimation.ledger import BlindLedger, open_ledger
    monkeypatch.delenv("CARBON_LEDGER_CLUSTER", raising=False)
    assert isinstance(open_ledger(tmp_path / "x.jsonl"), BlindLedger)
