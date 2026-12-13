"""
Cluster configuration: replica addresses, Raft timing profile, and the genesis block.

The genesis block holds the party registry (Ed25519 public keys and roles). Its SHA-256
is the cluster id that every request signs over and the prev_hash of the first chain entry,
so a request signed for one registry cannot be replayed into another, and two replicas with
different registries cannot agree on any chain hash.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .crypto import canonical, new_private_key, public_key_hex, save_private_key, sha256_hex

PROFILES: Dict[str, Dict[str, int]] = {
    # Same-host or same-LAN replicas.
    "lan": {"heartbeat_ms": 50, "election_min_ms": 300, "election_max_ms": 600, "rpc_timeout_ms": 250},
    # Replicas across the internet or a VPN (tens to hundreds of ms RTT).
    "wan": {"heartbeat_ms": 200, "election_min_ms": 1500, "election_max_ms": 3000, "rpc_timeout_ms": 1000},
    # Unit tests on a slow laptop.
    "test": {"heartbeat_ms": 30, "election_min_ms": 250, "election_max_ms": 500, "rpc_timeout_ms": 200},
}

ROLES = ("ground_truth", "model_owner", "evaluator")


def genesis_hash(genesis: Dict[str, Any]) -> str:
    return sha256_hex(canonical(genesis))


@dataclass
class ClusterConfig:
    path: Path
    raw: Dict[str, Any]

    @property
    def nodes(self) -> Dict[str, Dict[str, str]]:
        return self.raw["nodes"]

    @property
    def node_ids(self) -> List[str]:
        return list(self.raw["nodes"].keys())

    @property
    def genesis(self) -> Dict[str, Any]:
        return self.raw["genesis"]

    @property
    def genesis_hash(self) -> str:
        return genesis_hash(self.genesis)

    @property
    def timing(self) -> Dict[str, int]:
        return dict(self.raw.get("timing") or PROFILES["lan"])

    def url(self, node_id: str) -> str:
        return self.nodes[node_id]["url"].rstrip("/")

    def urls(self) -> Dict[str, str]:
        return {nid: self.url(nid) for nid in self.node_ids}

    def listen(self, node_id: str) -> tuple:
        host, port = self.nodes[node_id].get("listen", self.url(node_id).split("://", 1)[1]).rsplit(":", 1)
        return host, int(port)

    def data_dir(self, node_id: str) -> Path:
        root = Path(self.raw.get("data_root", "data"))
        if not root.is_absolute():
            root = self.path.parent / root
        return root / node_id

    def key_path(self, party: str) -> Path:
        return self.path.parent / "keys" / f"{party}.key"


def load_cluster(path) -> ClusterConfig:
    path = Path(path).resolve()
    return ClusterConfig(path=path, raw=json.loads(path.read_text(encoding="utf-8")))


def make_cluster(run_dir, n_nodes: int = 3, base_port: int = 7101, host: str = "127.0.0.1",
                 listen_host: Optional[str] = None, profile: str = "lan", model_owners: int = 16,
                 node_hosts: Optional[List[str]] = None, name: str = "carbon-blind-ledger",
                 timing_overrides: Optional[Dict[str, int]] = None,
                 ports: Optional[List[int]] = None) -> ClusterConfig:
    """Write <run_dir>/cluster.json and one private key per party under <run_dir>/keys/.

    node_hosts, if given, sets a host per node (for docker service names or machines on a VPN);
    otherwise every node runs on `host` with ports base_port, base_port+1, ...
    """
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    parties: Dict[str, Dict[str, Any]] = {}

    def add(party: str, roles: List[str]) -> None:
        key = new_private_key()
        save_private_key(run_dir / "keys" / f"{party}.key", key)
        parties[party] = {"pubkey": public_key_hex(key), "roles": roles}

    add("gt", ["ground_truth"])          # holds and seals the field data (right grid)
    add("ev", ["evaluator"])             # verifier / registry: logs label releases
    for k in range(1, model_owners + 1):
        add(f"m{k:02d}", ["model_owner"])  # commit prediction digests before the reveal
    # A key that is NOT in the registry, for forgery tests.
    save_private_key(run_dir / "keys" / "outsider.key", new_private_key())

    nodes: Dict[str, Dict[str, str]] = {}
    for i in range(n_nodes):
        nid = f"n{i + 1}"
        h = node_hosts[i] if node_hosts else host
        if ports:
            port = ports[i]
        else:
            port = base_port if node_hosts and len(set(node_hosts)) == n_nodes else base_port + i
        nodes[nid] = {"url": f"http://{h}:{port}", "listen": f"{listen_host or h}:{port}"}

    timing = dict(PROFILES[profile])
    timing.update(timing_overrides or {})
    raw = {
        "name": name,
        "profile": profile,
        "timing": timing,
        "nodes": nodes,
        "data_root": "data",
        "genesis": {
            "protocol": "carbon-blind-ledger/1",
            "name": name,
            "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "parties": parties,
        },
    }
    path = run_dir / "cluster.json"
    path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    return load_cluster(path)
