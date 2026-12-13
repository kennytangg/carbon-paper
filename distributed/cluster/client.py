"""Small blocking HTTP client (stdlib only) for the CLI and the experiment harness."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional


class Client:
    def __init__(self, url: str, token: Optional[str] = None, timeout: float = 30.0) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, method: str, path: str, body: Any = None, timeout: Optional[float] = None) -> Any:
        data = None if body is None else json.dumps(body, default=str).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.loads(r.read().decode() or "null")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode()[:300]}") from None

    def get(self, path: str, **kw: Any) -> Any:
        return self.call("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw: Any) -> Any:
        return self.call("POST", path, body if body is not None else {}, **kw)

    def healthy(self) -> bool:
        try:
            return bool(self.get("/healthz", timeout=2.0).get("ready"))
        except Exception:
            return False

    def wait_ready(self, timeout: float = 30.0, poll: float = 0.02) -> float:
        """Block until /healthz reports ready; return the wall time it did."""
        end = time.time() + timeout
        while time.time() < end:
            if self.healthy():
                return time.time()
            time.sleep(poll)
        raise TimeoutError(f"coordinator at {self.url} not ready after {timeout}s")

    def wait_workers(self, n: int, timeout: float = 60.0) -> None:
        end = time.time() + timeout
        while time.time() < end:
            st = self.get("/api/state")
            if sum(1 for w in st["workers"] if w["alive"]) >= n:
                return
            time.sleep(0.1)
        raise TimeoutError(f"fewer than {n} live workers after {timeout}s")

    def submit(self, tasks, policy: str, workload: Dict[str, Any], **params: Any) -> Dict[str, Any]:
        return self.post("/api/admin/jobs", {"tasks": tasks, "policy": policy, "workload": workload, **params})

    def wait_job(self, job_id: str, timeout: float = 3600.0, poll: float = 0.2, on_poll=None) -> Dict[str, Any]:
        end = time.time() + timeout
        while time.time() < end:
            try:
                j = self.get(f"/api/jobs/{job_id}?detail=0")
            except Exception:
                j = None  # coordinator down (restart experiments): keep waiting
            if on_poll is not None:
                on_poll(j)
            if j and j.get("state") == "finished":
                return self.get(f"/api/jobs/{job_id}")
            time.sleep(poll)
        raise TimeoutError(f"job {job_id} did not finish in {timeout}s")
