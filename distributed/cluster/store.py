"""
Content-addressed result store: <root>/<key[:2]>/<key>.json with {"task": ..., "result": ...}.

Same layout as estimation.runner.ShardedRunner's cache. A write goes to a temporary file that is then
atomically renamed over the final name, so a reader (or a crash) never sees a half-written result.
The digest of a result is SHA-256 of its canonical JSON (common.canonical); it is verified on upload
before anything is written, and stored alongside in the coordinator's log.
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from .common import canonical, digest_of


class ResultStore:
    def __init__(self, root: Path, fsync: bool = False) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.fsync = fsync

    def path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def exists(self, key: str) -> bool:
        return self.path(key).exists()

    def put(self, key: str, task: Dict[str, Any], result_json: str) -> None:
        p = self.path(key)
        p.parent.mkdir(exist_ok=True)
        body = '{"task":' + json.dumps(task, sort_keys=True, default=str) + ',"result":' + result_json + "}"
        tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:8]}.tmp")  # unique: concurrent writers never share a tmp
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
            if self.fsync:
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, p)  # atomic on POSIX and on NTFS

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        p = self.path(key)
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def digest(self, key: str) -> Optional[str]:
        rec = self.get(key)
        return None if rec is None else digest_of(canonical(rec["result"]))
