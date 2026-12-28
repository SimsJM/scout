"""The browser in a process of its own, so that a checkout can have it to itself.

python -m scout browser <cert.pem> <key.pem>

Scout comes in by one door and a till by the other. A till is the outside service that pays (see
docs/checkout-spec.md). When it arrives, Scout is cut off, and stays cut off. When it leaves, the
browser and this process end, and Docker starts them again with nothing in them.
"""

import asyncio
import hmac
import json
import logging
import os
import secrets
import shutil
import socket
import ssl
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from scout.browser import HOP_GUARD, HOP_GUARD_TEST, launch_options, wait_for_hop_guard
from scout.egress import EgressProxy

SCOUT_PORT, TILL_PORT = 9443, 9444
STAY = 15 * 60  # seconds a till can keep the browser

log = logging.getLogger("scout.remote")

ONE_DOOR = Path(__file__).with_name("one_door.cjs")

# A process of its own, because launch_server never returns.
_SERVE = (
    "import json, sys; from camoucat.server import launch_server; "
    "launch_server(**json.loads(sys.stdin.readline()))"
)


class Doors:
    """Passes bytes to the browser's own port, which only this machine can reach."""

    def __init__(self, port: int, path: str, let_go):
        self._port, self._path, self._let_go = port, path, let_go
        self._scout = set()
        self._till = False
        self.finished = asyncio.Event()

    async def scout(self, reader, writer) -> None:
        if self._till:
            writer.transport.abort()
            return
        self._scout.add(writer)
        try:
            await self._pass(reader, writer)
        finally:
            self._scout.discard(writer)

    async def till(self, reader, writer) -> None:
        """The first caller that knows the path gets the browser. Nobody comes in after it."""
        try:
            async with asyncio.timeout(10):
                head = await reader.readuntil(b"\r\n\r\n")
        except (OSError, TimeoutError, asyncio.IncompleteReadError, ValueError):
            writer.transport.abort()
            return
        asked = head.split(b" ")[1] if head.count(b" ") > 1 else b""
        if self._till or not hmac.compare_digest(asked, self._path.encode()):
            log.warning("refused a till")
            writer.transport.abort()
            return
        self._till = True
        log.warning("the till has the browser: Scout is cut off")
        for scout in list(self._scout):
            scout.transport.abort()
        try:
            async with asyncio.timeout(STAY):
                await self._let_go()
                await self._pass(reader, writer, head)
        except TimeoutError:
            log.warning("the till took too long")
        finally:
            self.finished.set()

    async def _pass(self, reader, writer, head: bytes = b"") -> None:
        inside = None
        try:
            back, inside = await asyncio.open_connection("127.0.0.1", self._port)
            inside.write(head)
            tasks = [
                asyncio.create_task(_copy(reader, inside)),
                asyncio.create_task(_copy(back, writer)),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except OSError:
            pass  # either side hung up
        finally:
            for w in (writer, inside):
                if w:
                    w.close()


async def _copy(reader, writer) -> None:
    with suppress(OSError):
        while data := await reader.read(65_536):
            writer.write(data)
            await writer.drain()


def _guard_with(secret: str, folder: str) -> str:
    """A copy of the hop guard that stands down when it's asked for this secret address."""
    copy = shutil.copytree(HOP_GUARD, Path(folder, "hop_guard"))
    script = copy / "guard.js"
    before = script.read_text(encoding="utf-8")
    after = before.replace('const STAND_DOWN = "";', f'const STAND_DOWN = "/{secret}";')
    if after == before:
        raise RuntimeError("the hop guard has no switch")
    script.write_text(after, encoding="utf-8")
    return str(copy)


async def _stand_down(address: str, secret: str) -> None:
    """Turn the hop guard off: shops and banks send a payment to other hosts and back."""
    async with async_playwright() as playwright:
        browser = await playwright.firefox.connect(address, timeout=15_000)
        page = await (await browser.new_context(no_viewport=True)).new_page()
        with suppress(PlaywrightError):  # it's stopped, like any request to that host
            await page.goto(HOP_GUARD_TEST + secret, timeout=5_000)
        await browser.close()


async def serve(
    token: str,
    cert: str,
    key: str,
    ports=(SCOUT_PORT, TILL_PORT),
    proxy: EgressProxy | None = None,
    host: str = "0.0.0.0",
) -> None:
    """Run the browser until a till has been and gone, or the browser stops."""
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(cert, key)
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    path, secret = f"/{token}", secrets.token_urlsafe(32)
    address = f"ws://127.0.0.1:{port}{path}"
    with tempfile.TemporaryDirectory() as folder:
        async with proxy or EgressProxy() as egress:
            options = launch_options(egress.port_number, _guard_with(secret, folder))
            # A till sets card values from inside the payment provider's frame, which needs this.
            options |= {"main_world_eval": True, "host": "127.0.0.1", "port": port}
            options["ws_path"] = path
            browser = await asyncio.create_subprocess_exec(
                *(sys.executable, "-c", _SERVE),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,  # it prints the address, and so the token
                env=os.environ
                | {"NODE_OPTIONS": f'--require "{ONE_DOOR}"', "SCOUT_DOOR": str(port)},
            )
            stopped = asyncio.create_task(browser.wait())
            try:
                browser.stdin.write(json.dumps(options).encode() + b"\n")
                await browser.stdin.drain()
                await _ready(address, stopped)
                doors = Doors(port, path, lambda: _stand_down(address, secret))
                async with (
                    await asyncio.start_server(doors.scout, host, ports[0], ssl=tls),
                    await asyncio.start_server(doors.till, host, ports[1], ssl=tls),
                ):
                    log.info("the browser is ready")
                    finished = asyncio.create_task(doors.finished.wait())
                    await asyncio.wait(
                        [finished, stopped], return_when=asyncio.FIRST_COMPLETED
                    )
                    finished.cancel()
                    if browser.returncode is not None:
                        raise SystemExit("The browser crashed.")
            finally:
                if browser.returncode is None:
                    browser.terminate()
                    await stopped


async def _ready(address: str, stopped: asyncio.Task) -> None:
    async with async_playwright() as playwright:
        for _ in range(60):
            if stopped.done():
                raise SystemExit("The browser didn't start.")
            try:
                browser = await playwright.firefox.connect(address, timeout=2_000)
            except PlaywrightError:
                await asyncio.sleep(0.5)
                continue
            await wait_for_hop_guard(browser)
            await browser.close()
            return
    raise SystemExit("The browser didn't start in time.")


def main(args: list[str]) -> int:
    token = os.environ.get("SCOUT_BROWSER_TOKEN", "")
    if len(args) != 2 or len(token) < 32 or not token.isalnum():
        print(
            "Usage: SCOUT_BROWSER_TOKEN=<32 or more letters and digits> "
            "python -m scout browser <cert.pem> <key.pem>",
            file=sys.stderr,
        )
        return 2
    asyncio.run(serve(token, *args))
    return 0
