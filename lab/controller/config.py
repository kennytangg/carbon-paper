"""Controller settings. Every value has a default for the public demo; LAB_* environment variables override."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, fields
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def child_python():
    """Interpreter for the child processes, and extra PYTHONPATH entries it needs.

    On Windows a venv's python.exe is a small redirector that starts the real interpreter as ITS child, so killing
    the redirector would leave the real process running. There the base interpreter is used directly, with the
    venv's site-packages on PYTHONPATH. Elsewhere (the container) sys.executable is the real interpreter.
    """
    exe, extra = sys.executable, ""
    base = getattr(sys, "_base_executable", None)
    if os.name == "nt" and sys.prefix != sys.base_prefix and base and Path(base).exists():
        exe = base
        extra = os.pathsep.join(p for p in sys.path if p.lower().endswith("site-packages"))
    return exe, extra


@dataclass
class Config:
    # where things are
    root: Path = REPO_ROOT                                   # holds distributed/ and data/
    static_dir: Path = REPO_ROOT / "dashboard" / "out"
    run_dir: Path = REPO_ROOT / "lab" / "runs"
    python: str = child_python()[0]
    pythonpath_extra: str = child_python()[1]
    host: str = "127.0.0.1"
    port: int = 8080
    trust_proxy: bool = False                                # True behind Caddy (X-Real-IP)

    # job cluster: coordinator + workers, all on 127.0.0.1
    coord_port: int = 18700
    workers: int = 4
    lease_ttl: float = 3.0
    heartbeat: float = 1.0
    sweep: float = 0.1
    task_limit: int = 200                                    # whole plots from tasks_win90.json, sample seed 7
    time_scale: float = 0.017                                # trace durations x this (measured real latencies)
    trace_seed: int = 1                                      # same task sizes for every job, so policies compare
    fresh_workers_per_job: bool = True                       # cold scene caches per job, as in the benchmarks
    coord_restart_delay: float = 2.0
    jobs_per_generation: int = 20                            # then the coordinator starts on a fresh data dir
    job_timeout: float = 300.0

    # map scans: the paper's frozen method on 1 ha cells (lab/frozen_model), on the same cluster
    model_dir: Path = REPO_ROOT / "lab" / "frozen_model"
    scan_year: int = 2024                                    # AlphaEarth embedding year
    scan_min_gap: float = 20.0                               # per address: one scan every this many seconds
    scan_per_hour: int = 20                                  # per address
    scan_cells_per_hour: int = 400                           # freshly computed cells an hour, everybody together

    # ledger: launcher + 3 replicas on 127.0.0.1
    ledger_nodes: int = 3
    ledger_base_port: int = 18711
    ledger_control_port: int = 18710
    ledger_max_entries: int = 20000
    tamper_reset_after: float = 180.0
    write_max: int = 50

    # safety
    heal_after: float = 20.0                                 # a killed worker or replica comes back after this
    majority_heal_after: float = 10.0                        # sooner when most replicas are down
    destructive_cooldown: float = 3.0                        # one destructive action per this, for everybody
    write_cooldown: float = 2.0
    reset_interval: float = 60.0
    audit_min_interval: float = 3.0
    run_dir_cap_bytes: int = 400 * 1024 * 1024
    action_burst: int = 8                                    # per client address
    action_rate: float = 0.2                                 # tokens per second (12 a minute)
    read_burst: int = 120
    read_rate: float = 5.0
    max_sse: int = 150
    max_sse_per_ip: int = 4

    @classmethod
    def from_env(cls, **overrides) -> "Config":
        cfg = cls()
        for f in fields(cls):
            raw = os.environ.get("LAB_" + f.name.upper())
            if raw is None:
                continue
            cur = getattr(cfg, f.name)
            if isinstance(cur, bool):
                val = raw.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(cur, int):
                val = int(raw)
            elif isinstance(cur, float):
                val = float(raw)
            elif isinstance(cur, Path):
                val = Path(raw)
            else:
                val = raw
            setattr(cfg, f.name, val)
        for k, v in overrides.items():
            if v is not None:
                setattr(cfg, k, v)
        return cfg
