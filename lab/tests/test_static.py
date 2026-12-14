"""Static serving of the dashboard export: never outside its root, trailing-slash pages, Next's prefetch files."""

import asyncio

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from lab.controller.static import StaticSite


def make_site(tmp_path):
    root = tmp_path / "out"
    (root / "lab" / "__next.lab").mkdir(parents=True)
    (root / "_next" / "static").mkdir(parents=True)
    (root / "index.html").write_text("<p>results</p>")
    (root / "404.html").write_text("<p>missing</p>")
    (root / "lab" / "index.html").write_text("<p>lab</p>")
    (root / "lab" / "__next.lab" / "__PAGE__.txt").write_text("segment")
    (root / "_next" / "static" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.key").write_text("do not serve")
    return StaticSite(root)


def run(tmp_path, fn):
    async def main():
        site = make_site(tmp_path)
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", site.handle)
        async with TestClient(TestServer(app)) as c:
            await fn(c, site)
    asyncio.run(main())


def test_pages_and_assets(tmp_path):
    async def t(c, site):
        r = await c.get("/")
        assert r.status == 200 and "results" in await r.text()
        csp = r.headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in csp
        assert "connect-src 'self' https://tiles.maps.eox.at" in csp and "worker-src 'self' blob:" in csp
        r = await c.get("/lab", allow_redirects=False)
        assert r.status == 308 and r.headers["Location"] == "/lab/"
        r = await c.get("/lab/")
        assert r.status == 200 and "lab" in await r.text()
        r = await c.get("/_next/static/app.js")
        assert r.status == 200 and "immutable" in r.headers["Cache-Control"]
        r = await c.get("/lab/__next.lab.__PAGE__.txt")
        assert r.status == 200 and await r.text() == "segment"
        r = await c.get("/nope/")
        assert r.status == 404 and "missing" in await r.text()
        r = await c.post("/")
        assert r.status == 405
    run(tmp_path, t)


def test_never_leaves_the_root(tmp_path):
    async def t(c, site):
        for p in ("/../secret.key", "/%2e%2e/secret.key", "/lab/..%2f..%2fsecret.key", "/..\\secret.key"):
            r = await c.get(p)
            assert r.status in (404, 400), p
            assert "do not serve" not in await r.text()
        assert site.resolve("/../secret.key") is None
        assert site.resolve("/lab/../../secret.key") is None
        assert site.resolve("/a\x00b") is None
    run(tmp_path, t)
