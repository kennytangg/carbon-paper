"""
Append-only write-ahead log of coordinator state transitions (one JSON object per line).

Fsync policy (constructor argument `fsync`):
  always  every record is written, flushed to the OS and fsync'ed before append() returns.
          Survives process kill and machine crash; costs one fsync per transition.
  batch   (default) every record is written and flushed to the OS before append() returns, and a
          background task fsyncs at most every `batch_ms` milliseconds when the log is dirty.
          A process kill (SIGKILL, docker kill, OOM) loses nothing, because the bytes are already in
          the kernel page cache. A machine crash or power cut can lose up to batch_ms of records.
  none    flushed to the OS on every record, never fsync'ed: process-crash safe only.

The coordinator always appends the record BEFORE it answers the HTTP request that caused the
transition, so a client never sees an acknowledgement that the log does not hold (process-crash
model). Records lost to a machine crash are recovered from the content-addressed result store on
replay: a task whose verified result file exists is done whatever the log says.

A torn final line (a crash in the middle of write()) is detected on replay and ignored.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple


class WAL:
    def __init__(self, path: Path, fsync: str = "batch", batch_ms: float = 50.0) -> None:
        if fsync not in ("always", "batch", "none"):
            raise ValueError(f"fsync must be always|batch|none, got {fsync}")
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fsync = fsync
        self.batch_ms = batch_ms
        torn = False
        if self.path.exists() and self.path.stat().st_size > 0:
            with open(self.path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                torn = f.read(1) != b"\n"
        self._f = open(self.path, "a", encoding="utf-8")
        if torn:  # terminate a torn tail so the next record starts on its own line
            self._f.write("\n")
            self._f.flush()
        self._dirty = False
        self.records = 0
        self.fsyncs = 0
        self.fsync_s = 0.0
        self._task: Optional[asyncio.Task] = None

    def append(self, op: str, **fields: Any) -> None:
        rec = {"t": time.time(), "op": op, **fields}
        self._f.write(json.dumps(rec, separators=(",", ":"), default=str) + "\n")
        self._f.flush()  # into the kernel: survives a process kill under every policy
        self.records += 1
        if self.fsync == "always":
            self._do_fsync()
        else:
            self._dirty = True

    def _do_fsync(self) -> None:
        t0 = time.perf_counter()
        os.fsync(self._f.fileno())
        self.fsync_s += time.perf_counter() - t0
        self.fsyncs += 1
        self._dirty = False

    async def _batcher(self) -> None:
        while True:
            await asyncio.sleep(self.batch_ms / 1000.0)
            if self._dirty:
                self._do_fsync()

    def start(self) -> None:
        if self.fsync == "batch" and self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._batcher())

    def close(self) -> None:
        if self._task:
            self._task.cancel()
        try:
            self._f.flush()
            if self.fsync != "none":
                os.fsync(self._f.fileno())
        finally:
            self._f.close()

    def size_bytes(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    @staticmethod
    def read(path: Path) -> Tuple[List[Dict[str, Any]], int]:
        """All complete records, and the number of torn or corrupt lines skipped."""
        recs: List[Dict[str, Any]] = []
        bad = 0
        p = Path(path)
        if not p.exists():
            return recs, 0
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                if not line.endswith("\n"):
                    bad += 1  # torn final write
                    continue
                try:
                    recs.append(json.loads(line))
                except json.JSONDecodeError:
                    bad += 1
        return recs, bad
