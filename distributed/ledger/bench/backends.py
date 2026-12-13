"""How a benchmark gets a cluster: local OS processes, or docker containers (optionally with netem)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

from distributed.ledger.cluster import load_cluster, make_cluster
from distributed.ledger.launcher import ProcessCluster, REPO_ROOT


class ProcBackend:
    kind = "processes"

    def __init__(self, run_dir: Path, n: int, base_port: int, profile: str = "lan", model_owners: int = 16,
                 extra_args: Optional[List[str]] = None, timing_overrides=None, host: str = "127.0.0.1") -> None:
        self.cfg = make_cluster(run_dir, n, base_port, host=host, profile=profile, model_owners=model_owners,
                                timing_overrides=timing_overrides)
        self.cluster_path = self.cfg.path
        self.pc = ProcessCluster(self.cfg.path, extra_args=extra_args)
        self.extra_args = extra_args or []

    def urls(self) -> Dict[str, str]:
        return self.cfg.urls()

    def start_all(self) -> None:
        self.pc.start_all()

    def kill(self, nid: str) -> Optional[float]:
        return self.pc.kill(nid)

    def start(self, nid: str) -> None:
        self.pc.start(nid)

    def alive(self, nid: str) -> bool:
        return self.pc.alive(nid)

    def stop_all(self) -> None:
        self.pc.kill_all()

    def data_dir(self, nid: str) -> Path:
        return self.cfg.data_dir(nid)

    def describe(self) -> Dict:
        return {"backend": self.kind, "extra_args": self.extra_args}


class DockerBackend:
    """N containers on one docker bridge network. NETEM_DELAY_MS adds delay on every container's
    egress, so a node-to-node round trip gains 2 x delay and a client round trip gains 1 x delay."""

    kind = "docker"
    project = "ledgerbench"

    def __init__(self, run_dir: Path, n: int, base_port: int, profile: str = "lan", model_owners: int = 16,
                 netem_ms: float = 0.0, jitter_ms: float = 0.0) -> None:
        self.run_dir = Path(run_dir)
        subprocess.run([sys.executable, "-m", "distributed.ledger.launcher", "compose", "--dir", str(run_dir),
                        "--nodes", str(n), "--host-port", str(base_port), "--profile", profile,
                        "--model-owners", str(model_owners)], cwd=REPO_ROOT, check=True, capture_output=True)
        self.cfg = load_cluster(self.run_dir / "cluster.host.json")
        self.cluster_path = self.cfg.path
        self.netem_ms, self.jitter_ms = netem_ms, jitter_ms
        self.env = dict(os.environ, NETEM_DELAY_MS=str(netem_ms), NETEM_JITTER_MS=str(jitter_ms))

    def _compose(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["docker", "compose", "-p", self.project, *args], cwd=self.run_dir, env=self.env,
                              check=check, capture_output=True, text=True)

    @staticmethod
    def build_image() -> None:
        subprocess.run(["docker", "build", "-q", "-t", "carbon-ledger:latest", str(REPO_ROOT / "distributed" / "ledger")],
                       check=True, capture_output=True)

    def urls(self) -> Dict[str, str]:
        return self.cfg.urls()

    def start_all(self) -> None:
        self._compose("down", "-v", check=False)
        self._compose("up", "-d", "--no-build")

    def kill(self, nid: str) -> Optional[float]:
        t = time.time()
        subprocess.run(["docker", "kill", "-s", "KILL", f"ledger-{nid}"], check=True, capture_output=True)
        return t

    def start(self, nid: str) -> None:
        subprocess.run(["docker", "start", f"ledger-{nid}"], check=True, capture_output=True)

    def alive(self, nid: str) -> bool:
        out = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", f"ledger-{nid}"],
                             capture_output=True, text=True)
        return out.stdout.strip() == "true"

    def stop_all(self) -> None:
        self._compose("down", "-v", "-t", "0", check=False)

    def netem_check(self) -> Dict[str, str]:
        out = {}
        for nid in self.cfg.node_ids:
            r = subprocess.run(["docker", "exec", f"ledger-{nid}", "tc", "qdisc", "show", "dev", "eth0"],
                               capture_output=True, text=True)
            out[nid] = r.stdout.strip()
        return out

    def describe(self) -> Dict:
        return {"backend": self.kind, "netem_delay_ms": self.netem_ms, "netem_jitter_ms": self.jitter_ms,
                "netem_qdisc": self.netem_check()}
