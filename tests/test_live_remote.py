"""The browser in its own process, and the hand-over to a till. Slow: SCOUT_LIVE=1 uv run pytest"""

import asyncio
import os
import ssl

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

import scout.browser
from scout import remote
from scout.approvals import Approvals, Sites
from scout.browser import Browser, ReadError, wait_for_hop_guard
from scout.checkout import PAID, Outcome
from tests.test_live_gates import GOOD, PAGES, LocalSites, respond

pytestmark = pytest.mark.skipif(
    "SCOUT_LIVE" not in os.environ, reason="set SCOUT_LIVE=1"
)
TOKEN = "t" * 40
PORTS = (19443, 19444)


class TrustsTestCert:
    def __init__(self, camoufox):
        self.camoufox = camoufox

    def __getattr__(self, name):
        return getattr(self.camoufox, name)

    async def new_context(self, **options):
        return await self.camoufox.new_context(
            ignore_https_errors=True, no_viewport=True, **options
        )


def test_a_checkout_gets_the_browser_to_itself(cert, monkeypatch):
    monkeypatch.setattr(scout.browser, "MIN_GAP", 0)
    monkeypatch.setenv("NODE_EXTRA_CA_CERTS", str(cert / "cert.pem"))
    monkeypatch.setitem(
        PAGES,
        "/pay",
        "pay here <script>document.title = document.cookie + localStorage.basket</script>",
    )
    monkeypatch.setitem(
        PAGES,
        "/fill-basket",
        "filled <script>document.cookie = 'id=7'; localStorage.basket = 'kettle'</script>",
    )
    asked, seen = [], {}

    async def site(reader, writer):
        try:
            head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            path = head.split(" ")[1]
            host = head.lower().split("host: ")[1].split("\r\n")[0]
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
        shop = await asyncio.start_server(site, "127.0.0.1", 0, ssl=tls)
        proxy = LocalSites()
        proxy.port = shop.sockets[0].getsockname()[1]
        serving = asyncio.create_task(
            remote.serve(
                TOKEN,
                *(str(cert / "cert.pem"), str(cert / "key.pem")),
                *(PORTS, proxy, "127.0.0.1"),
            )
        )
        async with shop, async_playwright() as playwright:

            async def connect(port=PORTS[0], token=TOKEN, timeout=5_000):
                return await playwright.firefox.connect(
                    f"wss://localhost:{port}/{token}", timeout=timeout
                )

            async def scouts_browser():
                camoufox = TrustsTestCert(await connect())
                await wait_for_hop_guard(camoufox)
                return camoufox

            async def until_ready():
                while True:
                    try:
                        return await (await connect()).close()
                    except PlaywrightError:
                        assert not serving.done(), serving
                        await asyncio.sleep(0.3)

            class Till:
                """The service that pays. It comes in by its own door."""

                async def pay(self, task, agent, url, state, card):
                    seen.update(url=url, card=card, agent=agent)
                    with pytest.raises(PlaywrightError):  # the wrong token gets nothing
                        await connect(PORTS[1], "x" * 40)
                    spy = await connect()  # a hijacked Scout that stayed behind
                    context = await spy.new_context(no_viewport=True)
                    # Playwright can open more ways into a browser. This one has only its doors.
                    for way in ({"host": "127.0.0.1", "port": 0}, {}):
                        with pytest.raises(PlaywrightError, match="Browser.bind"):
                            await spy.bind("spy", **way)
                    left = asyncio.Event()
                    spy.on("disconnected", lambda *_: left.set())
                    till = await connect(PORTS[1], timeout=20_000)
                    await asyncio.wait_for(left.wait(), 5)
                    for port in PORTS:
                        with pytest.raises(PlaywrightError):
                            await connect(port, timeout=2_000)
                    with pytest.raises(PlaywrightError):
                        await context.new_page()
                    page = await (
                        await till.new_context(
                            storage_state=state,
                            ignore_https_errors=True,
                            no_viewport=True,
                        )
                    ).new_page()
                    await page.goto(url)
                    seen["title"] = await page.title()
                    # Banks send a payment to another host and back, so the hop guard is off now.
                    await page.goto(f"{GOOD}/302")
                    seen["after a redirect"] = page.url
                    # Card values are set in the page's own world.
                    seen["own world"] = await page.evaluate("mw:() => 1 + 1")
                    await till.close()
                    return Outcome(PAID)

            browser = Browser(
                *(None, Approvals(Sites("none"), {}, 10), None, None),
                *(scouts_browser, Till()),
            )
            await until_ready()
            with pytest.raises(ReadError, match="payment page first"):
                await browser.checkout("ada", "shopping")
            await browser.read("ada", f"{GOOD}/")
            session = await browser.session("ada")
            session.seen |= {f"{GOOD}/pay", f"{GOOD}/fill-basket", f"{GOOD}/302"}
            with pytest.raises(ReadError, match="evil-scout.com"):  # the guard is on
                await browser.read("ada", f"{GOOD}/302")
            assert "from /saved.pdf" in await browser.read("ada", f"{GOOD}/saved.pdf")
            await browser.open("ada", f"{GOOD}/fill-basket")
            await browser.open("ada", f"{GOOD}/pay")
            assert not [a for a in asked if a.startswith("evil")]

            assert "Paid at good-scout.com" in await browser.checkout("ada", "shopping")
            assert seen == {
                "url": f"{GOOD}/pay",
                "card": "shopping",
                "agent": "ada",
                "title": "id=7kettle",
                "after a redirect": "https://evil-scout.com/x?q=1",
                "own world": 2,
            }
            await asyncio.wait_for(serving, 20)  # the browser ends with the checkout
            with pytest.raises(ReadError, match="isn't ready"):
                await browser.read("ada", f"{GOOD}/")

    asyncio.run(asyncio.wait_for(go(), 240))
