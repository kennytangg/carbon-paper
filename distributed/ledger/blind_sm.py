"""
Deterministic state machine for the blind commit-reveal protocol.

Every replica applies the same committed Raft log through this class and must reach the
same state. Nothing here reads the local clock, randomness, files or the network: the only
inputs are the genesis block and the log entries (which carry the client's signed request
and the leader's timestamp).

Protocol (one epoch per evaluation run, as in estimation/ledger.py):
  seal_right_grid          ground_truth   opens epoch e, records sha256 of the sealed field data
  commit_left_grid         model_owner    records a prediction digest; refused once e is revealed
  release_training_labels  evaluator/gt   records the digest of labels released for a fold
  reveal_right_grid        ground_truth   closes e; digest must equal the seal; only the sealer

Every request must carry a valid Ed25519 signature by a party in the genesis registry whose
role allows the request kind. A (party, nonce) pair is applied at most once, so client retries
after a leader crash are idempotent. Accepted entries are linked in a SHA-256 hash chain whose
first prev_hash is the genesis hash. Refused requests stay in the Raft log (an auditable record
that the attempt happened) but never enter the chain.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional

from .cluster import genesis_hash
from .crypto import PROTOCOL_VERSION, SIGNED_FIELDS, canonical, sha256_hex, verify_request

HEX64 = re.compile(r"^[0-9a-f]{64}$")
NONCE = re.compile(r"^[0-9A-Za-z_-]{8,64}$")

KINDS: Dict[str, Dict[str, Any]] = {
    "seal_right_grid": {"roles": {"ground_truth"},
                        "body": {"sealed_sha256": "hex64", "public_manifest_sha256": "hex64"}},
    "commit_left_grid": {"roles": {"model_owner"},
                         "body": {"epoch": "int", "model_id": "str", "predictions_sha256": "hex64"}},
    "release_training_labels": {"roles": {"evaluator", "ground_truth"},
                                "body": {"epoch": "int", "fold_target_region": "str", "n_labels": "int",
                                         "labels_sha256": "hex64", "target_region_released": "bool"}},
    "reveal_right_grid": {"roles": {"ground_truth"}, "body": {"epoch": "int", "sealed_sha256": "hex64"}},
}
OPTIONAL_BODY = {"note": "str"}
MAX_STR = 512


class Rejected(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _check_type(name: str, value: Any, typ: str) -> None:
    ok = {
        "hex64": isinstance(value, str) and bool(HEX64.match(value)),
        "int": isinstance(value, int) and not isinstance(value, bool) and value >= 0,
        "str": isinstance(value, str) and 0 < len(value) <= MAX_STR,
        "bool": isinstance(value, bool),
    }[typ]
    if not ok:
        raise Rejected("malformed", f"body.{name} must be {typ}")


def chain_entry_hash(rec: Dict[str, Any]) -> str:
    return sha256_hex(canonical({k: v for k, v in rec.items() if k != "entry_hash"}))


def verify_chain(chain: List[Dict[str, Any]], genesis_hash_hex: str) -> Optional[int]:
    """Return None if the chain links and hashes verify, else the first bad seq."""
    prev = genesis_hash_hex
    for k, rec in enumerate(chain):
        if rec.get("seq") != k or rec.get("prev_hash") != prev or rec.get("entry_hash") != chain_entry_hash(rec):
            return k
        prev = rec["entry_hash"]
    return None


class BlindStateMachine:
    def __init__(self, genesis: Dict[str, Any]) -> None:
        self.genesis = genesis
        self.genesis_hash = genesis_hash(genesis)
        self.parties: Dict[str, Dict[str, Any]] = genesis["parties"]
        self.chain: List[Dict[str, Any]] = []
        self.head = self.genesis_hash
        self.epochs: List[Dict[str, Any]] = []
        self.seen: Dict[str, Dict[str, Any]] = {}
        self.rejected: List[Dict[str, Any]] = []
        self.applied_index = 0
        self.counts: Counter = Counter()

    # Stateless checks (also run by the leader before proposing) -----------------------------

    def precheck(self, req: Any) -> None:
        if not isinstance(req, dict):
            raise Rejected("malformed", "request is not an object")
        missing = [k for k in SIGNED_FIELDS + ("sig",) if k not in req]
        if missing:
            raise Rejected("malformed", f"missing fields {missing}")
        extra = sorted(set(req) - set(SIGNED_FIELDS) - {"sig"})
        if extra:
            raise Rejected("malformed", f"unexpected fields {extra}")
        if req["v"] != PROTOCOL_VERSION:
            raise Rejected("bad_version", str(req["v"]))
        if req["cluster"] != self.genesis_hash:
            raise Rejected("wrong_cluster", "request was signed for another genesis")
        party = self.parties.get(req["party"]) if isinstance(req["party"], str) else None
        if party is None:
            raise Rejected("unknown_party", str(req["party"])[:64])
        spec = KINDS.get(req["kind"]) if isinstance(req["kind"], str) else None
        if spec is None:
            raise Rejected("unknown_kind", str(req["kind"])[:64])
        if not set(party["roles"]) & spec["roles"]:
            raise Rejected("role_not_allowed", f"{req['party']} {party['roles']} may not {req['kind']}")
        body = req["body"]
        if not isinstance(body, dict):
            raise Rejected("malformed", "body is not an object")
        for name, typ in spec["body"].items():
            if name not in body:
                raise Rejected("malformed", f"body.{name} missing")
            _check_type(name, body[name], typ)
        for name in body:
            if name not in spec["body"]:
                if name not in OPTIONAL_BODY:
                    raise Rejected("malformed", f"body.{name} not allowed")
                _check_type(name, body[name], OPTIONAL_BODY[name])
        if not (isinstance(req["nonce"], str) and NONCE.match(req["nonce"])):
            raise Rejected("malformed", "nonce must be 8..64 chars of [0-9A-Za-z_-]")
        if not (isinstance(req["client_ts_ms"], int) and not isinstance(req["client_ts_ms"], bool)):
            raise Rejected("malformed", "client_ts_ms must be an integer")
        if not verify_request(party["pubkey"], req):
            raise Rejected("bad_signature", f"signature does not verify under {req['party']}'s registered key")

    # Protocol rules (depend on state) ------------------------------------------------------

    def _check_rules(self, req: Dict[str, Any]) -> int:
        kind, body = req["kind"], req["body"]
        if kind == "seal_right_grid":
            return len(self.epochs)
        e = body["epoch"]
        if e >= len(self.epochs):
            raise Rejected("unknown_epoch", f"epoch {e} has not been sealed")
        ep = self.epochs[e]
        if kind == "commit_left_grid":
            if ep["revealed"]:
                raise Rejected("late_commit", "right grid already revealed: late predictions are not blind")
            if body["model_id"] in ep["commits"]:
                raise Rejected("duplicate_model", f"{body['model_id']} already committed in epoch {e}")
        elif kind == "release_training_labels":
            if ep["revealed"]:
                raise Rejected("late_release", "epoch already revealed")
        elif kind == "reveal_right_grid":
            if ep["revealed"]:
                raise Rejected("already_revealed", f"epoch {e}")
            if req["party"] != ep["sealed_by"]:
                raise Rejected("not_sealer", f"epoch {e} was sealed by {ep['sealed_by']}")
            if body["sealed_sha256"] != ep["sealed_sha256"]:
                raise Rejected("reveal_mismatch", "sealed right grid does not match its committed digest")
        return e

    def _reject(self, index: int, req: Any, r: Rejected) -> Dict[str, Any]:
        self.counts[f"rejected:{r.code}"] += 1
        party = req.get("party") if isinstance(req, dict) else None
        kind = req.get("kind") if isinstance(req, dict) else None
        self.rejected.append({"index": index, "party": party if isinstance(party, str) else None,
                              "kind": kind if isinstance(kind, str) else None, "error": r.code, "detail": r.detail})
        return {"ok": False, "index": index, "error": r.code, "detail": r.detail}

    # Apply -----------------------------------------------------------------------------------

    def apply(self, index: int, term: int, entry: Any) -> Dict[str, Any]:
        self.applied_index = index
        if not isinstance(entry, dict) or entry.get("type") != "req":
            self.counts["noop"] += 1
            return {"ok": True, "noop": True, "index": index}
        req = entry.get("req")
        try:
            self.precheck(req)
        except Rejected as r:
            return self._reject(index, req, r)   # not remembered: a forger cannot burn a party's nonce
        key = f"{req['party']}:{req['nonce']}"
        prior = self.seen.get(key)
        if prior is not None:
            self.counts["duplicate"] += 1
            return {**prior, "duplicate": True, "duplicate_index": index}
        try:
            e = self._check_rules(req)
        except Rejected as r:
            res = self._reject(index, req, r)
            self.seen[key] = res
            return res
        lts = entry.get("leader_ts_ms")
        rec = {
            "seq": len(self.chain),
            "raft_index": index,
            "raft_term": term,
            "kind": req["kind"],
            "party": req["party"],
            "epoch": e,
            "body": req["body"],
            "nonce": req["nonce"],
            "client_ts_ms": req["client_ts_ms"],
            "leader_ts_ms": lts if isinstance(lts, int) and not isinstance(lts, bool) else None,
            "sig": req["sig"],
            "prev_hash": self.head,
        }
        rec["entry_hash"] = chain_entry_hash(rec)
        self.chain.append(rec)
        self.head = rec["entry_hash"]
        body = req["body"]
        if req["kind"] == "seal_right_grid":
            self.epochs.append({"epoch": e, "sealed_by": req["party"], "sealed_sha256": body["sealed_sha256"],
                                "public_manifest_sha256": body["public_manifest_sha256"], "seal_seq": rec["seq"],
                                "revealed": False, "reveal_seq": None, "commits": {}, "releases": 0})
        elif req["kind"] == "commit_left_grid":
            self.epochs[e]["commits"][body["model_id"]] = {"party": req["party"], "seq": rec["seq"],
                                                          "predictions_sha256": body["predictions_sha256"]}
        elif req["kind"] == "release_training_labels":
            self.epochs[e]["releases"] += 1
        elif req["kind"] == "reveal_right_grid":
            self.epochs[e]["revealed"] = True
            self.epochs[e]["reveal_seq"] = rec["seq"]
        self.counts[f"accepted:{req['kind']}"] += 1
        res = {"ok": True, "index": index, "seq": rec["seq"], "entry_hash": rec["entry_hash"], "epoch": e}
        self.seen[key] = res
        return res

    # Queries -----------------------------------------------------------------------------------

    def epochs_summary(self) -> List[Dict[str, Any]]:
        return [{"epoch": ep["epoch"], "sealed_by": ep["sealed_by"], "sealed_sha256": ep["sealed_sha256"],
                 "public_manifest_sha256": ep["public_manifest_sha256"], "seal_seq": ep["seal_seq"],
                 "revealed": ep["revealed"], "reveal_seq": ep["reveal_seq"], "n_commits": len(ep["commits"]),
                 "releases": ep["releases"]} for ep in self.epochs]

    def committed_models(self, epoch: int) -> Dict[str, str]:
        return {m: c["predictions_sha256"] for m, c in self.epochs[epoch]["commits"].items()}
