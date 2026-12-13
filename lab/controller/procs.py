"""A child OS process the controller owns: start, SIGKILL, observe its death, cap its log file."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional

LOG_CAP_BYTES = 2 * 1024 * 1024


class ManagedProcess:
    def __init__(self, name: str, argv: List[str], cwd: Path, env: Dict[str, str], log_path: Path,
                 own_group: bool = False) -> None:
        self.name = name
        self.argv = list(argv)
        self.cwd = Path(cwd)
        self.env = dict(env)
        self.log_path = Path(log_path)
        self.own_group = own_group and os.name == "posix"
        self.proc: Optional[subprocess.Popen] = None
        self.started_at: Optional[float] = None
        self.dead_since: Optional[float] = None
        self.starts = 0
        self.kills = 0
        self.last_exit: Optional[int] = None

    # ------------------------------------------------------------------ state
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def pid(self) -> Optional[int]:
        return self.proc.pid if self.alive() else None

    def observe(self, now: float) -> bool:
        """Poll the process (reaps it if it exited). Records when it was first seen dead. Returns alive."""
        if self.alive():
            return True
        if self.proc is not None and self.last_exit is None:
            self.last_exit = self.proc.returncode
        if self.dead_since is None and self.proc is not None:
            self.dead_since = now
        return False

    # ------------------------------------------------------------------ control
    def start(self) -> None:
        if self.alive():
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        kw = {"start_new_session": True} if self.own_group else {}
        if os.name == "nt":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with open(self.log_path, "ab") as logf:
            self.proc = subprocess.Popen(self.argv, cwd=str(self.cwd), env=self.env, stdout=logf,
                                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
        self.started_at = time.time()
        self.dead_since = None
        self.last_exit = None
        self.starts += 1

    def kill(self) -> Optional[float]:
        """SIGKILL (TerminateProcess on Windows). Returns the wall-clock time just before the signal."""
        if not self.alive():
            return None
        t = time.time()
        self.proc.kill()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        self.dead_since = t
        self.kills += 1
        self.last_exit = self.proc.returncode
        return t

    def kill_group(self) -> None:
        """Kill the process and everything it started in its own process group (POSIX), else just the process."""
        if self.proc is None:
            return
        if self.own_group:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if self.alive():
            self.proc.kill()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        if self.dead_since is None:
            self.dead_since = time.time()

    def terminate(self, timeout: float = 3.0) -> None:
        if not self.alive():
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        self.dead_since = time.time()

    def cap_log(self, cap: int = LOG_CAP_BYTES) -> None:
        cap_file(self.log_path, cap)


def cap_file(path: Path, cap: int = LOG_CAP_BYTES) -> None:
    """Truncate a log file that grew past `cap`. Children write with O_APPEND, so they carry on at the new end."""
    try:
        if path.exists() and path.stat().st_size > cap:
            with open(path, "r+b") as f:
                f.truncate(0)
    except OSError:
        pass


def kill_pid(pid: Optional[int]) -> None:
    if not pid:
        return
    try:
        os.kill(pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def dir_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total
