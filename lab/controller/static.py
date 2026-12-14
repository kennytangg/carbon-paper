"""Serve the static dashboard export (dashboard/out, Next.js `output: "export"` with trailing slashes)."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Optional

from aiohttp import web

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8",
         ".json": "application/json", ".txt": "text/plain; charset=utf-8", ".svg": "image/svg+xml",
         ".png": "image/png", ".jpg": "image/jpeg", ".ico": "image/x-icon", ".woff2": "font/woff2", ".woff": "font/woff",
         ".webmanifest": "application/manifest+json", ".map": "application/json"}

# Next's static export inlines its bootstrap scripts, hence 'unsafe-inline' for scripts and styles. The page talks to
# /lab-api on this host; the one outside host is the map's satellite basemap (EOX Sentinel-2 cloudless tiles, read
# with fetch and decoded as images). MapLibre runs a same-origin module worker (and may hand it blob: URLs).
TILE_HOST = "https://tiles.maps.eox.at"
PAGE_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data: blob: {TILE_HOST}; font-src 'self' data:; connect-src 'self' {TILE_HOST}; "
            "worker-src 'self' blob:; child-src 'self' blob:; object-src 'none'; base-uri 'self'; "
            "form-action 'self'; frame-ancestors 'none'")


class StaticSite:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def resolve(self, url_path: str) -> Optional[Path]:
        """Map a URL path to a file under root, or None. Never leaves root."""
        if "\x00" in url_path or "\\" in url_path:
            return None
        rel = url_path.lstrip("/")
        if any(part in ("..", ".") for part in rel.split("/")):
            return None
        try:
            target = (self.root / rel).resolve()
        except (OSError, ValueError):
            return None
        if target != self.root and self.root not in target.parents:
            return None
        return target

    def _file(self, path: Path, status: int = 200) -> web.StreamResponse:
        ctype = TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        headers = {"Content-Type": ctype, "X-Content-Type-Options": "nosniff"}
        rel = path.relative_to(self.root).as_posix()
        if rel.startswith("_next/static/"):
            headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            headers["Cache-Control"] = "no-cache"
        if path.suffix.lower() == ".html":
            headers["Content-Security-Policy"] = PAGE_CSP
            headers["X-Frame-Options"] = "DENY"
            headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if status != 200:
            return web.Response(body=path.read_bytes(), status=status, headers=headers)
        return web.FileResponse(path, headers=headers)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        if request.method not in ("GET", "HEAD"):
            return web.Response(status=405, headers={"Allow": "GET, HEAD"})
        target = self.resolve(request.path)
        if target is not None and target.is_dir():
            if not request.path.endswith("/"):
                loc = request.path + "/" + (("?" + request.query_string) if request.query_string else "")
                raise web.HTTPPermanentRedirect(loc)
            target = target / "index.html"
        if target is not None and not target.exists() and target.name.startswith("__next.") and target.suffix == ".txt":
            # Next's export writes prefetch segments as __next.<seg>/__PAGE__.txt; the router asks for
            # __next.<seg>.__PAGE__.txt (a static host is expected to map one to the other).
            parts = target.stem.split(".")
            alt = self.resolve(request.path.rsplit("/", 1)[0] + "/" + parts[0] + "." + "/".join(parts[1:]) + ".txt")
            if alt is not None and alt.is_file():
                target = alt
        if target is None or not target.is_file():
            nf = self.root / "404.html"
            if nf.is_file():
                return self._file(nf, status=404)
            return web.Response(status=404, text="not found")
        return self._file(target)
