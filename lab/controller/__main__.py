"""
Run the lab controller: the demo job cluster, the demo ledger, the dashboard and /lab-api on one port.

  python -m lab.controller [--host 127.0.0.1] [--port 8080] [--run-dir lab/runs] [--static dashboard/out] [--trust-proxy]

Settings can also come from LAB_* environment variables (see config.py), e.g. LAB_HEAL_AFTER=20.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from aiohttp import web

from .app import Lab, build_app
from .config import Config


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m lab.controller")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--run-dir", type=Path, default=None, help="data directories of the demo (wiped on start)")
    ap.add_argument("--static", type=Path, default=None, help="the dashboard export (dashboard/out)")
    ap.add_argument("--trust-proxy", action="store_true", default=None,
                    help="key rate limits on X-Real-IP (only behind a proxy that overwrites it)")
    a = ap.parse_args()
    cfg = Config.from_env(host=a.host, port=a.port, run_dir=a.run_dir, static_dir=a.static, trust_proxy=a.trust_proxy)
    for sub in ("cluster", "ledger", "logs"):          # every start is a clean demo (only our own subfolders)
        shutil.rmtree(cfg.run_dir / sub, ignore_errors=True)
    cfg.run_dir.mkdir(parents=True, exist_ok=True)
    lab = Lab(cfg)
    app = build_app(lab)

    async def on_startup(_app):
        await lab.start()

    async def on_cleanup(_app):
        await lab.stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    print(f"lab controller on http://{cfg.host}:{cfg.port}/ (static {cfg.static_dir}, data {cfg.run_dir})", flush=True)
    web.run_app(app, host=cfg.host, port=cfg.port, access_log=None, print=None, shutdown_timeout=3.0)


if __name__ == "__main__":
    main()
