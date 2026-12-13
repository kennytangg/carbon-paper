"""
Demo-only tools that edit a replica's log.jsonl the way a dishonest operator with disk access
would. They change entry CONTENT only and keep every (index, term) pair, which is all Raft's
consistency check looks at, so Raft cannot notice. The auditor (audit.py) is what catches them.

Edits rewrite the file in place (same inode), so a running node keeps appending to it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .crypto import canonical, load_private_key, sha256_hex, sign_request
from .storage import encode_record


def _read_lines(log_path: Path) -> List[bytes]:
    data = Path(log_path).read_bytes()
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    return lines


def _write_lines(log_path: Path, lines: List[bytes]) -> None:
    data = b"".join(l + b"\n" for l in lines)
    with open(log_path, "r+b") as f:
        f.seek(0)
        f.write(data)
        f.truncate(len(data))
        f.flush()


def _get(obj: Dict[str, Any], path: str):
    cur: Any = obj
    for part in path.split("."):
        cur = cur[part]
    return cur


def _set(obj: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    cur: Any = obj
    for part in parts[:-1]:
        cur = cur[part]
    cur[parts[-1]] = value


def _report(index: int, before: bytes, after: bytes, **extra) -> Dict[str, Any]:
    return {"index": index, "before_sha256": sha256_hex(before), "after_sha256": sha256_hex(after),
            "before_len": len(before), "after_len": len(after), **extra}


def set_field(log_path, index: int, path: str, value: Any) -> Dict[str, Any]:
    """Set a field inside entry `index` (path relative to the entry, e.g. 'req.body.model_id')."""
    lines = _read_lines(Path(log_path))
    before = lines[index - 1]
    rec = json.loads(before)
    old = _get(rec["e"], path)
    _set(rec["e"], path, value)
    after = encode_record(rec["i"], rec["t"], rec["e"]).rstrip(b"\n")
    lines[index - 1] = after
    _write_lines(Path(log_path), lines)
    return _report(index, before, after, op="set", path=path, old=old, new=value)


def flip_hex(log_path, index: int, path: str = "req.body.predictions_sha256") -> Dict[str, Any]:
    """Change the first hex digit of a digest field. Same byte length, so file offsets stay valid."""
    lines = _read_lines(Path(log_path))
    rec = json.loads(lines[index - 1])
    old = _get(rec["e"], path)
    new = ("1" if old[0] != "1" else "2") + old[1:]
    return set_field(log_path, index, path, new)


def swap_entries(log_path, i: int, j: int) -> Dict[str, Any]:
    """Reorder history: swap the payloads of entries i and j, keeping their (index, term) slots."""
    lines = _read_lines(Path(log_path))
    a, b = json.loads(lines[i - 1]), json.loads(lines[j - 1])
    before_i, before_j = lines[i - 1], lines[j - 1]
    lines[i - 1] = encode_record(a["i"], a["t"], b["e"]).rstrip(b"\n")
    lines[j - 1] = encode_record(b["i"], b["t"], a["e"]).rstrip(b"\n")
    _write_lines(Path(log_path), lines)
    return {"op": "swap", "i": i, "j": j, "terms": [a["t"], b["t"]],
            "before": [sha256_hex(before_i), sha256_hex(before_j)],
            "after": [sha256_hex(lines[i - 1]), sha256_hex(lines[j - 1])]}


def resign_entry(log_path, index: int, key_path, body_changes: Dict[str, Any]) -> Dict[str, Any]:
    """Insider attack: an operator who is also the party that signed entry `index` replaces it
    with a different, validly signed request (same party, new nonce). Signatures alone cannot
    catch this; only comparison with the other replicas can."""
    lines = _read_lines(Path(log_path))
    before = lines[index - 1]
    rec = json.loads(before)
    req = rec["e"]["req"]
    body = {**req["body"], **body_changes}
    new_req = sign_request(load_private_key(key_path), req["cluster"], req["party"], req["kind"], body,
                           client_ts_ms=req["client_ts_ms"])
    rec["e"]["req"] = new_req
    after = encode_record(rec["i"], rec["t"], rec["e"]).rstrip(b"\n")
    lines[index - 1] = after
    _write_lines(Path(log_path), lines)
    return _report(index, before, after, op="resign", party=req["party"], changes=body_changes)


def client_entry_indices(log_path, kind: Optional[str] = None) -> List[int]:
    out = []
    for line in _read_lines(Path(log_path)):
        rec = json.loads(line)
        e = rec["e"]
        if e.get("type") == "req" and (kind is None or e.get("req", {}).get("kind") == kind):
            out.append(rec["i"])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="DEMO ONLY: tamper with a replica's log on disk")
    ap.add_argument("log", help="path to <data>/<node>/log.jsonl")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("flip")
    f.add_argument("index", type=int)
    f.add_argument("--path", default="req.body.predictions_sha256")
    s = sub.add_parser("set")
    s.add_argument("index", type=int)
    s.add_argument("path")
    s.add_argument("value", help="JSON value")
    w = sub.add_parser("swap")
    w.add_argument("i", type=int)
    w.add_argument("j", type=int)
    args = ap.parse_args()
    if args.cmd == "flip":
        out = flip_hex(args.log, args.index, args.path)
    elif args.cmd == "set":
        out = set_field(args.log, args.index, args.path, json.loads(args.value))
    else:
        out = swap_entries(args.log, args.i, args.j)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
