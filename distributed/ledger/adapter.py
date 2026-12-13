"""
Drop-in for estimation.ledger.BlindLedger backed by the replicated ledger.

Same method names and return shapes as BlindLedger (entries, append, verify, seal_ground_truth,
current_epoch, commit_predictions, reveal_ground_truth, committed_models), so estimation code can
switch with one line. Protocol refusals raise RuntimeError with the same meaning as BlindLedger:
a late commit, or a reveal whose digest does not match the seal.

Differences that are the point of the replicated version:
  * each step is signed by the party that performs it (ground truth holder, model owner, evaluator)
    and the replicas refuse unsigned or wrongly signed steps;
  * the order is decided by Raft and is the same on every replica;
  * epochs are explicit (a commit names the epoch it is blind for), the adapter uses the latest one.

Configuration (estimation.ledger.open_ledger reads these):
  CARBON_LEDGER_CLUSTER   path to cluster.json; keys are read from <cluster dir>/keys/<party>.key
  CARBON_LEDGER_GT        party id of the ground-truth holder   (default gt)
  CARBON_LEDGER_MODEL     party id of the model owner           (default m01)
  CARBON_LEDGER_EVAL      party id of the evaluator             (default ev)
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .blind_sm import verify_chain
from .client import Party, SyncLedgerClient
from .cluster import load_cluster
from .crypto import sha256_file


def _flatten(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Chain record -> the flat shape of a BlindLedger JSONL line."""
    ts = rec.get("leader_ts_ms")
    out = {
        "seq": rec["seq"],
        "kind": rec["kind"],
        "at_utc": datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat(timespec="seconds") if ts else None,
        "prev_hash": rec["prev_hash"],
        "entry_hash": rec["entry_hash"],
        "party": rec["party"],
        "epoch": rec["epoch"],
        "raft_index": rec["raft_index"],
        "raft_term": rec["raft_term"],
    }
    out.update({k: v for k, v in rec["body"].items() if k != "epoch"})
    return out


class ReplicatedBlindLedger:
    GENESIS = None  # the chain starts at the genesis hash of the cluster, not at 64 zeros

    def __init__(self, cluster_path, ground_truth: str = "gt", model_owner: str = "m01",
                 evaluator: str = "ev", keys_dir: Optional[Path] = None) -> None:
        self.cfg = load_cluster(cluster_path)
        keys = Path(keys_dir) if keys_dir else self.cfg.path.parent / "keys"
        gh = self.cfg.genesis_hash
        self.GENESIS = gh
        self.client = SyncLedgerClient(self.cfg.urls())
        self.parties = {}
        for role, pid in (("gt", ground_truth), ("model", model_owner), ("ev", evaluator)):
            kp = keys / f"{pid}.key"
            if kp.exists():
                self.parties[role] = Party(pid, kp, gh)

    @classmethod
    def from_env(cls, cluster_path: Optional[str] = None) -> "ReplicatedBlindLedger":
        return cls(cluster_path or os.environ["CARBON_LEDGER_CLUSTER"],
                   ground_truth=os.environ.get("CARBON_LEDGER_GT", "gt"),
                   model_owner=os.environ.get("CARBON_LEDGER_MODEL", "m01"),
                   evaluator=os.environ.get("CARBON_LEDGER_EVAL", "ev"))

    # Reads ------------------------------------------------------------------------------------------

    def _chain(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        while True:
            page = self.client.get(f"/ledger/entries?from={len(out)}&limit=5000")["entries"]
            out.extend(page)
            if len(page) < 5000:
                return out

    def entries(self) -> List[Dict[str, Any]]:
        return [_flatten(r) for r in self._chain()]

    def verify(self) -> bool:
        """Hash chain of the replica we read from. For the cross-replica check use audit.py."""
        return verify_chain(self._chain(), self.cfg.genesis_hash) is None

    def _latest_epoch(self) -> int:
        eps = self.client.get("/ledger/epochs")["epochs"]
        if not eps:
            raise RuntimeError("No sealed epoch yet.")
        return eps[-1]["epoch"]

    def current_epoch(self) -> List[Dict[str, Any]]:
        chain = self.entries()
        if not chain:
            return []
        e = max(r["epoch"] for r in chain if r["kind"] == "seal_right_grid") if any(
            r["kind"] == "seal_right_grid" for r in chain) else None
        return [r for r in chain if r["epoch"] == e] if e is not None else []

    def committed_models(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for e in self.current_epoch():
            if e["kind"] == "reveal_right_grid":
                break
            if e["kind"] == "commit_left_grid":
                out[e["model_id"]] = e["predictions_sha256"]
        return out

    # Writes -----------------------------------------------------------------------------------------

    def _submit(self, role: str, kind: str, body: Dict[str, Any]) -> Dict[str, Any]:
        party = self.parties.get(role)
        if party is None:
            raise RuntimeError(f"no key for the {role} party")
        res = self.client.submit(party.request(kind, body))
        if not res.get("ok"):
            raise RuntimeError(f"{kind} refused: {res.get('error')}: {res.get('detail', '')}")
        rec = self.client.get(f"/ledger/entries?from={res['seq']}&limit=1", node=self.client.leader)["entries"]
        return _flatten(rec[0]) if rec else res

    def append(self, kind: str, **payload: Any) -> Dict[str, Any]:
        role = {"seal_right_grid": "gt", "commit_left_grid": "model", "release_training_labels": "ev",
                "reveal_right_grid": "gt"}.get(kind)
        if role is None:
            raise RuntimeError(f"kind {kind} is not part of the replicated blind protocol")
        body = dict(payload)
        if kind != "seal_right_grid":
            body.setdefault("epoch", self._latest_epoch())
        if kind == "release_training_labels" and "ev" not in self.parties:
            role = "gt"
        return self._submit(role, kind, body)

    def seal_ground_truth(self, sealed_file: Path, manifest_file: Path) -> Dict[str, Any]:
        return self.append("seal_right_grid", sealed_sha256=sha256_file(sealed_file),
                           public_manifest_sha256=sha256_file(manifest_file))

    def commit_predictions(self, model_id: str, predictions_file: Path) -> Dict[str, Any]:
        try:
            return self.append("commit_left_grid", model_id=model_id, predictions_sha256=sha256_file(predictions_file))
        except RuntimeError as ex:
            if "late_commit" in str(ex):
                raise RuntimeError("Right grid already revealed: late predictions are not blind and are refused.") from ex
            raise

    def reveal_ground_truth(self, sealed_file: Path) -> Dict[str, Any]:
        try:
            return self.append("reveal_right_grid", sealed_sha256=sha256_file(sealed_file))
        except RuntimeError as ex:
            if "reveal_mismatch" in str(ex) or "unknown_epoch" in str(ex) or "No sealed epoch" in str(ex):
                raise RuntimeError("Sealed right grid does not match its committed digest.") from ex
            raise
