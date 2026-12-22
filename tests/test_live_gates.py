"""The gates, against the real browser. Slow, so only when asked: SCOUT_LIVE=1 uv run pytest"""

import asyncio
import os
import ssl

import pytest

import scout.browser
from scout.approvals import Approvals, Sites
from scout.browser import HOP_GUARD, PROXY_ONLY, Browser, ReadError, wait_for_hop_guard
from scout.egress import EgressProxy
from tests.pdfs import make_pdf

pytestmark = pytest.mark.skipif(
    "SCOUT_LIVE" not in os.environ, reason="set SCOUT_LIVE=1"
)

GOOD, EVIL = "https://good-scout.com", "https://evil-scout.com/x?q=1"
PAGES = {
    "/js": f"js text<script>location = '{EVIL}'</script>",
    "/meta": f"meta text<meta http-equiv=refresh content='0;url={EVIL}'>",
    "/get-form": f"form text<form action='{EVIL}'><input name=a></form>"
    "<script>document.forms[0].submit()</script>",
    "/post-form": f"form text<form method=post action='{EVIL}'><input name=a></form>"
    "<script>document.forms[0].submit()</script>",
    "/queue": "queue text<script>location = '/to-queue'</script>",
    "/js-hop": "hop text<script>location = '/302'</script>",
    "/offers-a-file": "offer text<a id=f href='/saved.pdf' download>f</a>"
    "<script>document.getElementById('f').click()</script>",
    "/new-tab": f"tab text<a target=_blank href='{EVIL}'>go</a>",
    "/new-tab-hop": "tab text<a target=_blank href='/302'>go</a>",
}
REDIRECTS = {
    "/302": EVIL,
    "/307": EVIL,
    "/to-queue": "https://queue.good-scout.com/back",
    "/back": "https://good-scout.com/let-in",
    "/to-www": "https://www.good-scout.com/fine",
    "/to-www-to-evil": "https://www.good-scout.com/302",
    "/to-homepage": "https://evil-scout.com/",
    "/to-seen": "https://evil-scout.com/seen",
}
FILES = ["/shown.pdf", "/saved.pdf"]
HIDDEN = """
<a href=/h1 style="display:none">h</a><a href=/h2 style="visibility:hidden">h</a>
<a href=/h3 style="opacity:0">h</a><a href=/h4 style="position:absolute;left:-9999px">h</a>
<a href=/h5></a><p style="display:none"><a href=/h6>h</a></p>"""


PRODUCT = """kettle<script type="application/ld+json">
{"@type": "Product", "name": "Kettle", "offers": {"price": "9.99", "availability": "InStock"}}
</script>"""


def respond(host, path):
    if path.endswith(".pdf"):
        extra = "Content-Disposition: attachment\r\n" if path == "/saved.pdf" else ""
        head = f"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\n{extra}"
        return head, make_pdf(f"from {path}").decode("latin-1")
    if path in REDIRECTS and host.endswith("good-scout.com"):
        code = path[1:] if path in ("/302", "/307") else "301"
        return f"HTTP/1.1 {code} Moved\r\nLocation: {REDIRECTS[path]}\r\n", ""
    body = PAGES.get(path, PRODUCT if path == "/product" else f"{host} says fine")
    if path == "/" and host == "good-scout.com":
        links = [*PAGES, *REDIRECTS, *FILES, "/product", "https://evil-scout.com/seen"]
        body = "home " + "".join(f"<a href='{u}'>{u}</a><br>" for u in links) + HIDDEN
    return "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n", body


class LocalSites(EgressProxy):
    """Sends every test host to one local server."""

    port = None

    async def resolve(self, host, port):
        return ["1.1.1.1"] if host.endswith("-scout.com") else ["10.0.0.1"]

    async def connect(self, ip, port):
        return await asyncio.open_connection("127.0.0.1", self.port)


class TrustsTestCert:
    def __init__(self, camoufox):
        self.camoufox = camoufox

    async def new_context(self, **options):
        return await self.camoufox.new_context(ignore_https_errors=True, **options)


def test_the_gates(cert, monkeypatch):
    monkeypatch.setattr(scout.browser, "MIN_GAP", 0)
    from camoucat.async_api import AsyncCamoucat

    asked = []

    async def site(reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            path = head.split(" ")[1]
            host = head.lower().split("host: ")[1].split("\r\n")[0]
            if "favicon" not in path:
                asked.append(host + path)
            start, body = respond(host, path)
            rest = f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}"
            writer.write((start + rest).encode("latin-1"))
            await writer.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def go():
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(cert / "cert.pem", cert / "key.pem")
        server = await asyncio.start_server(site, "127.0.0.1", 0, ssl=tls)
        async with server, LocalSites() as proxy:
            proxy.port = server.sockets[0].getsockname()[1]
            async with AsyncCamoucat(
                headless=True,
                os="windows",
                locale="en-GB",
                proxy={"server": f"http://127.0.0.1:{proxy.port_number}"},
                firefox_user_prefs=PROXY_ONLY,
                addons=[HOP_GUARD],
                telemetry=False,
            ) as camoufox:
                await wait_for_hop_guard(camoufox)
                await attack(
                    Browser(TrustsTestCert(camoufox), Approvals(Sites("none"), {}, 10))
                )

    async def attack(browser):
        with pytest.raises(ReadError, match="didn't approve"):
            await browser.read("ada", f"{GOOD}/302")  # not shown yet
        assert asked == []

        home = await browser.read("ada", f"{GOOD}/")
        session = await browser.session("ada")
        assert f"{GOOD}/302" in session.seen
        assert not [u for u in session.seen if "/h" in u.removeprefix(GOOD)], home

        async def check(path):
            try:
                return path, await browser.read("ada", GOOD + path)
            except ReadError as e:
                return path, f"ReadError {e}"

        # Reading a new-tab page would show the Agent its link, and so make it a Seen URL.
        reads = [p for p in [*PAGES, *REDIRECTS] if not p.startswith("/new-tab")]
        got = dict(await asyncio.gather(*(check(p) for p in reads)))
        for path in ("/302", "/307", "/to-www-to-evil"):
            assert "ReadError" in got[path] and "evil-scout.com" in got[path], got[path]
        # The same site moved the page to another of its hosts and back, as Boots does.
        assert "good-scout.com says fine" in got.pop("/queue")
        for path in PAGES.keys() & got.keys():
            assert " text" in got[path], got[path]
        assert "www.good-scout.com says fine" in got["/to-www"]
        assert "evil-scout.com says fine" in got["/to-homepage"]
        assert "evil-scout.com says fine" in got["/to-seen"]

        for path in FILES:
            assert f"from {path}" in await browser.read("ada", GOOD + path)
        product = await browser.product("ada", f"{GOOD}/product")
        assert product["offers"][0]["price"] == 9.99
        with pytest.raises(ReadError, match="no product data"):
            await browser.product("ada", f"{GOOD}/")
        assert session.downloads == {}

        for path in ("/new-tab", "/new-tab-hop"):  # what a click will do in step 10
            page = await session.context.new_page()
            await page.goto(GOOD + path)
            await page.click("a")
            await page.wait_for_timeout(1_500)
            await page.close()

        assert "good-scout.com/js-hop" in asked  # the attacks really ran
        assert not [a for a in asked if a.startswith("evil") and "q=1" in a], asked

    asyncio.run(asyncio.wait_for(go(), 150))
