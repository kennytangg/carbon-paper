"""
Durable Raft state for one replica.

  meta.json   {"current_term": int, "voted_for": str|null}; written to a temp file, fsynced,
              then atomically renamed over the old file.
  log.jsonl   one canonical JSON line per entry: {"e": <entry>, "i": <index>, "t": <term>}.
              Appends are fsynced before the replica acknowledges them. A torn last line
              (crash during write) is dropped at load.

All writes go through one worker thread so they reach the disk in program order without
blocking the event loop.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .crypto import canonical


class CorruptLog(Exception):
    pass


def encode_record(index: int, term: int, entry: Dict[str, Any]) -> bytes:
    return canonical({"e": entry, "i": index, "t": term}) + b"\n"


class LogStore:
    def __init__(self, data_dir, fsync: bool = True) -> None:
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.dir / "meta.json"
        self.log_path = self.dir / "log.jsonl"
        self.fsync = fsync
        self._offsets: List[int] = []   # byte offset where entry k+1 starts
        self._end = 0
        self._fh = None
        self._ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="raft-disk")
        self.load_notes: List[str] = []

    # Loading ------------------------------------------------------------------------

    def load(self) -> Tuple[int, Optional[str], List[Tuple[int, Dict[str, Any]]]]:
        term, voted = 0, None
        if self.meta_path.exists():
            m = json.loads(self.meta_path.read_text(encoding="utf-8"))
            term, voted = int(m["current_term"]), m.get("voted_for")
        entries: List[Tuple[int, Dict[str, Any]]] = []
        self._offsets, self._end = [], 0
        if self.log_path.exists():
            data = self.log_path.read_bytes()
            pos = 0
            while pos < len(data):
                nl = data.find(b"\n", pos)
                if nl < 0:  # torn write at the tail: never acknowledged, drop it
                    self.load_notes.append(f"dropped torn tail of {len(data) - pos} bytes")
                    with open(self.log_path, "r+b") as f:
                        f.truncate(pos)
                        f.flush()
                        os.fsync(f.fileno())
                    break
                try:
                    rec = json.loads(data[pos:nl])
                except ValueError as ex:
                    raise CorruptLog(f"{self.log_path}: unparseable line at byte {pos}: {ex}") from ex
                if rec.get("i") != len(entries) + 1:
                    raise CorruptLog(f"{self.log_path}: expected index {len(entries) + 1}, found {rec.get('i')}")
                entries.append((int(rec["t"]), rec["e"]))
                self._offsets.append(pos)
                pos = nl + 1
            self._end = pos
        self._fh = open(self.log_path, "ab")
        return term, voted, entries

    # Writes (run in the disk thread) ------------------------------------------------------

    def _sync(self, f) -> None:
        f.flush()
        if self.fsync:
            os.fsync(f.fileno())

    def _write_meta(self, term: int, voted: Optional[str]) -> None:
        tmp = self.meta_path.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            f.write(canonical({"current_term": term, "voted_for": voted}))
            self._sync(f)
        os.replace(tmp, self.meta_path)
        if self.fsync and sys.platform != "win32":
            fd = os.open(self.dir, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def _write_records(self, recs: Sequence[Tuple[int, int, Dict[str, Any]]]) -> None:
        if not recs:
            return
        if recs[0][0] != len(self._offsets) + 1:
            raise CorruptLog(f"append at {recs[0][0]} but disk log ends at {len(self._offsets)}")
        chunks = []
        off = self._end
        for i, t, e in recs:
            line = encode_record(i, t, e)
            self._offsets.append(off)
            off += len(line)
            chunks.append(line)
        self._fh.write(b"".join(chunks))
        self._sync(self._fh)
        self._end = off

    def _truncate(self, index: int) -> None:
        """Remove entries with index >= `index`."""
        k = index - 1
        if k >= len(self._offsets):
            return
        off = self._offsets[k]
        self._fh.flush()
        self._fh.truncate(off)
        self._sync(self._fh)
        del self._offsets[k:]
        self._end = off

    def _rescan_offsets(self) -> None:
        data = self.log_path.read_bytes()
        self._offsets, pos = [], 0
        while pos < len(data):
            nl = data.find(b"\n", pos)
            if nl < 0:
                break
            self._offsets.append(pos)
            pos = nl + 1
        self._end = pos

    # Async API ----------------------------------------------------------------------------

    async def save_meta(self, term: int, voted: Optional[str]) -> None:
        await asyncio.get_running_loop().run_in_executor(self._ex, self._write_meta, term, voted)

    async def append(self, recs: Sequence[Tuple[int, int, Dict[str, Any]]]) -> None:
        await asyncio.get_running_loop().run_in_executor(self._ex, self._write_records, list(recs))

    async def truncate_from(self, index: int) -> None:
        await asyncio.get_running_loop().run_in_executor(self._ex, self._truncate, index)

    async def rescan(self) -> None:
        await asyncio.get_running_loop().run_in_executor(self._ex, self._rescan_offsets)

    async def run_in_disk_thread(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._ex, fn, *args)

    def close(self) -> None:
        try:
            if self._fh:
                self._fh.close()
        finally:
            self._ex.shutdown(wait=False, cancel_futures=True)


def read_log_records(log_path, lo: int = 1, hi: Optional[int] = None) -> List[Dict[str, Any]]:
    """Read records lo..hi straight from disk (not from memory), for the auditor.

    A line that does not parse is returned as {"i": <position>, "parse_error": "..."}.
    A torn last line is ignored.
    """
    out: List[Dict[str, Any]] = []
    p = Path(log_path)
    if not p.exists():
        return out
    data = p.read_bytes()
    pos, k = 0, 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        if nl < 0:
            break
        k += 1
        if hi is not None and k > hi:
            break
        if k >= lo:
            try:
                rec = json.loads(data[pos:nl])
            except ValueError as ex:
                rec = {"i": k, "parse_error": str(ex)}
            out.append(rec)
        pos = nl + 1
    return out
