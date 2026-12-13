"""
Client side: sign requests with a party key and submit them to whichever replica leads.

  python -m distributed.ledger.client --cluster runs/demo/cluster.json status
  python -m distributed.ledger.client --cluster runs/demo/cluster.json --party gt seal --sealed-file S --manifest-file M
  python -m distributed.ledger.client --cluster runs/demo/cluster.json --party m01 commit --model-id E2 --predictions-file P
  python -m distributed.ledger.client --cluster runs/demo/cluster.json --party gt reveal --sealed-file S
  python -m distributed.ledger.client --cluster runs/demo/cluster.json entries --from 0

Retries keep the same nonce, so a request whose outcome was unknown (leader crashed, timeout) is
applied at most once: the state machine answers a repeated (party, nonce) with the first result.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from .cluster import load_cluster
from .crypto import load_private_key, sha256_file, sign_request

FINAL = (200, 409, 400, 403)


class Party:
    """A registered party holding its private key."""

    def __init__(self, party_id: str, key_path, cluster_hash: str) -> None:
        self.id = party_id
        self.key = load_private_key(key_path)
        self.cluster = cluster_hash

    def request(self, kind: str, body: Dict[str, Any], nonce: Optional[str] = None) -> Dict[str, Any]:
        return sign_request(self.key, self.cluster, self.id, kind, body, nonce=nonce)

    def seal(self, sealed_sha256: str, public_manifest_sha256: str) -> Dict[str, Any]:
        return self.request("seal_right_grid", {"sealed_sha256": sealed_sha256, "public_manifest_sha256": public_manifest_sha256})

    def commit(self, epoch: int, model_id: str, predictions_sha256: str) -> Dict[str, Any]:
        return self.request("commit_left_grid", {"epoch": epoch, "model_id": model_id, "predictions_sha256": predictions_sha256})

    def release(self, epoch: int, fold_target_region: str, n_labels: int, labels_sha256: str,
                target_region_released: bool) -> Dict[str, Any]:
        return self.request("release_training_labels", {
            "epoch": epoch, "fold_target_region": fold_target_region, "n_labels": n_labels,
            "labels_sha256": labels_sha256, "target_region_released": target_region_released})

    def reveal(self, epoch: int, sealed_sha256: str) -> Dict[str, Any]:
        return self.request("reveal_right_grid", {"epoch": epoch, "sealed_sha256": sealed_sha256})


class LedgerClient:
    """asyncio client (aiohttp). Follows not-leader redirects by node id and retries transient errors."""

    def __init__(self, urls: Dict[str, str], timeout: float = 5.0, retry_interval: float = 0.02,
                 max_wait: float = 30.0, session=None, connect_timeout: float = 0.5,
                 down_for: float = 1.0) -> None:
        self.urls = dict(urls)
        self.order = list(urls)
        self.leader: Optional[str] = None
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.retry_interval = retry_interval
        self.max_wait = max_wait
        self.down_for = down_for                 # skip a node this long after a connection failure
        self._down_until: Dict[str, float] = {}
        self._session = session
        self._own = session is None

    async def __aenter__(self):
        import aiohttp
        if self._session is None:
            self._session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0))
        return self

    async def __aexit__(self, *exc):
        if self._own and self._session is not None:
            await self._session.close()

    def _is_down(self, node: str) -> bool:
        return self._down_until.get(node, 0.0) > time.monotonic()

    def _next(self, cur: Optional[str]) -> str:
        start = self.order.index(cur) if cur in self.order else -1
        ring = [self.order[(start + k) % len(self.order)] for k in range(1, len(self.order) + 1)]
        return next((n for n in ring if not self._is_down(n)), ring[0])

    async def submit(self, req: Dict[str, Any], max_wait: Optional[float] = None) -> Dict[str, Any]:
        import aiohttp
        deadline = time.monotonic() + (self.max_wait if max_wait is None else max_wait)
        target = self.leader or self.order[0]
        attempts = redirects = 0
        last: Dict[str, Any] = {}
        while True:
            attempts += 1
            try:
                async with self._session.post(f"{self.urls[target]}/ledger/submit", data=json.dumps(req),
                                              headers={"Content-Type": "application/json"}, allow_redirects=False,
                                              timeout=aiohttp.ClientTimeout(total=self.timeout,
                                                                            sock_connect=self.connect_timeout)) as r:
                    status = r.status
                    body = await r.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as ex:
                status, body = None, {"error": type(ex).__name__}
                self._down_until[target] = time.monotonic() + self.down_for
            last = {"status": status, **body}
            if status in FINAL:
                self.leader = target
                self._down_until.pop(target, None)
                return {**last, "attempts": attempts, "via": target}
            if status == 307 and body.get("leader") in self.urls and redirects < len(self.order) \
                    and not self._is_down(body["leader"]):
                redirects += 1
                target = body["leader"]
                continue
            redirects = 0
            if status != 504:          # commit timeout: same leader may still finish it
                self.leader = None
                target = self._next(target)
            if time.monotonic() > deadline:
                return {**last, "ok": False, "gave_up": True, "attempts": attempts}
            await asyncio.sleep(self.retry_interval)

    async def get(self, node: str, path: str, params: Optional[Dict[str, str]] = None, timeout: float = 5.0):
        import aiohttp
        async with self._session.get(f"{self.urls[node]}{path}", params=params,
                                     timeout=aiohttp.ClientTimeout(total=timeout)) as r:
            return await r.json(content_type=None)

    async def statuses(self, timeout: float = 1.0) -> Dict[str, Optional[Dict[str, Any]]]:
        async def one(n):
            try:
                return n, await self.get(n, "/status", timeout=timeout)
            except Exception:
                return n, None
        return dict(await asyncio.gather(*(one(n) for n in self.order)))


class SyncLedgerClient:
    """Blocking client on urllib only (no aiohttp), used by the BlindLedger adapter."""

    def __init__(self, urls: Dict[str, str], timeout: float = 5.0, retry_interval: float = 0.05,
                 max_wait: float = 30.0) -> None:
        self.urls = dict(urls)
        self.order = list(urls)
        self.leader: Optional[str] = None
        self.timeout = timeout
        self.retry_interval = retry_interval
        self.max_wait = max_wait

    def _call(self, url: str, data: Optional[bytes] = None):
        req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}
        except (urllib.error.URLError, OSError, ValueError) as ex:
            return None, {"error": type(ex).__name__}

    def submit(self, req: Dict[str, Any]) -> Dict[str, Any]:
        deadline = time.monotonic() + self.max_wait
        target = self.leader or self.order[0]
        redirects = 0
        data = json.dumps(req).encode()
        while True:
            status, body = self._call(f"{self.urls[target]}/ledger/submit", data)
            if status in FINAL:
                self.leader = target
                return {"status": status, **body}
            if status == 307 and body.get("leader") in self.urls and redirects < len(self.order):
                redirects += 1
                target = body["leader"]
                continue
            redirects = 0
            if status != 504:
                self.leader = None
                target = self.order[(self.order.index(target) + 1) % len(self.order)]
            if time.monotonic() > deadline:
                return {"status": status, **body, "ok": False, "gave_up": True}
            time.sleep(self.retry_interval)

    def get(self, path: str, node: Optional[str] = None) -> Dict[str, Any]:
        """GET from the leader if known, else from the first replica that answers."""
        for n in ([node] if node else ([self.leader] if self.leader else []) + self.order):
            status, body = self._call(f"{self.urls[n]}{path}")
            if status == 200:
                return body
        raise ConnectionError(f"no replica answered {path}")


# CLI --------------------------------------------------------------------------------------------------

def _digest(file: Optional[str], given: Optional[str]) -> str:
    if given:
        return given
    if not file:
        raise SystemExit("give a file or a sha256")
    return sha256_file(Path(file))


def main() -> None:
    ap = argparse.ArgumentParser(description="Blind ledger client")
    ap.add_argument("--cluster", required=True)
    ap.add_argument("--party", help="party id from the genesis registry (gt, ev, m01, ...)")
    ap.add_argument("--key", help="private key file (default <cluster dir>/keys/<party>.key)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    e = sub.add_parser("entries")
    e.add_argument("--from", dest="frm", type=int, default=0)
    e.add_argument("--node")
    sub.add_parser("epochs")
    s = sub.add_parser("seal")
    s.add_argument("--sealed-file")
    s.add_argument("--sealed-sha256")
    s.add_argument("--manifest-file")
    s.add_argument("--manifest-sha256")
    c = sub.add_parser("commit")
    c.add_argument("--epoch", type=int, default=None, help="default: latest epoch")
    c.add_argument("--model-id", required=True)
    c.add_argument("--predictions-file")
    c.add_argument("--predictions-sha256")
    rl = sub.add_parser("release")
    rl.add_argument("--epoch", type=int, default=None)
    rl.add_argument("--region", required=True)
    rl.add_argument("--n-labels", type=int, required=True)
    rl.add_argument("--labels-sha256", required=True)
    rl.add_argument("--target-released", action="store_true")
    rv = sub.add_parser("reveal")
    rv.add_argument("--epoch", type=int, default=None)
    rv.add_argument("--sealed-file")
    rv.add_argument("--sealed-sha256")
    args = ap.parse_args()

    cfg = load_cluster(args.cluster)
    cli = SyncLedgerClient(cfg.urls())
    if args.cmd == "status":
        for nid in cfg.node_ids:
            try:
                st = cli.get("/status", node=nid)
                print(f"{nid}: {st['role']:<9} term {st['term']:<4} leader {st['leader']}  commit {st['commit_index']}  "
                      f"applied {st['last_applied']}  log {st['log_length']}  chain {st['chain_length']} head {st['chain_head'][:16]}")
            except ConnectionError:
                print(f"{nid}: unreachable")
        return
    if args.cmd == "entries":
        print(json.dumps(cli.get(f"/ledger/entries?from={args.frm}", node=args.node), indent=2))
        return
    if args.cmd == "epochs":
        print(json.dumps(cli.get("/ledger/epochs"), indent=2))
        return
    if not args.party:
        raise SystemExit("--party is required to sign")
    party = Party(args.party, args.key or cfg.key_path(args.party), cfg.genesis_hash)

    def latest_epoch() -> int:
        eps = cli.get("/ledger/epochs")["epochs"]
        if not eps:
            raise SystemExit("no epoch has been sealed yet")
        return eps[-1]["epoch"]

    if args.cmd == "seal":
        req = party.seal(_digest(args.sealed_file, args.sealed_sha256), _digest(args.manifest_file, args.manifest_sha256))
    elif args.cmd == "commit":
        req = party.commit(args.epoch if args.epoch is not None else latest_epoch(), args.model_id,
                           _digest(args.predictions_file, args.predictions_sha256))
    elif args.cmd == "release":
        req = party.release(args.epoch if args.epoch is not None else latest_epoch(), args.region, args.n_labels,
                            args.labels_sha256, args.target_released)
    else:
        req = party.reveal(args.epoch if args.epoch is not None else latest_epoch(),
                           _digest(args.sealed_file, args.sealed_sha256))
    out = cli.submit(req)
    print(json.dumps(out, indent=2))
    sys.exit(0 if out.get("ok") else 1)


if __name__ == "__main__":
    main()
