"""The browser: one Camoufox, with a separate session (cookies and storage) for each Agent."""

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from scout.approvals import Ask
from scout.homepage import is_homepage, same_site, site_of
from scout.pdf import MAX_BYTES, PdfError, pdf_text
from scout.product import find_product

log = logging.getLogger("scout.browser")

MAX_TEXT = 50_000
MAX_LINKS = 200
MAX_URL = 2_000  # longer links are left out
MAX_PAGES = 4  # open at once, across all Agents
MAX_HOPS = 10
MIN_GAP = 3  # seconds between loads of one site
SESSION_IDLE = (
    60 * 60
)  # seconds without a call before a session and its Seen URLs are dropped

DENIED = (
    "the Owner didn't approve it. Don't ask again for the same URL. "
    "Open a homepage, or a link from a page you've read."
)
MAX_ASKS = 3  # for one read, counting redirects
HOP_GUARD = str(Path(__file__).with_name("hop_guard"))  # a small browser extension

# Runs Scout's own fixed code in the page. The Agent can never supply any.
_EXTRACT = """([maxText, maxLinks, maxUrl]) => {
  const main = document.querySelector('main, [role=main]');
  const root = main && main.innerText.trim().length > 200 ? main : document.body;
  const links = [];
  for (const a of document.querySelectorAll('a[href]')) {
    if (links.length >= maxLinks) break;
    const text = a.innerText.replace(/\\s+/g, ' ').trim().slice(0, 100);
    const box = a.getBoundingClientRect();
    const shown = a.checkVisibility({opacityProperty: true, visibilityProperty: true});
    const onPage = box.right + scrollX > 0 && box.bottom + scrollY > 0;
    if (text && shown && onPage && box.width > 1 && box.height > 1 &&
        /^https?:/.test(a.href) && a.href.length <= maxUrl)
      links.push([text, a.href]);
  }
  const text = root ? root.innerText : '';
  return {url: location.href, title: document.title, text: text.slice(0, maxText),
          cut: text.length > maxText, links};
}"""


_JSON_LD = """() => ({
  url: location.href,
  blocks: [...document.querySelectorAll('script[type="application/ld+json"]')].slice(0, 50)
    .map(s => s.textContent).filter(t => t.length < 500000),
})"""

# Firefox settings that keep every connection inside the egress proxy.
PROXY_ONLY = {
    "network.proxy.failover_direct": False,  # if the proxy fails, don't go round it
    "network.proxy.allow_hijacking_localhost": True,  # send this machine's addresses to it too
    "network.http.http3.enable": False,
    "network.dns.disablePrefetch": True,
    "media.peerconnection.enabled": False,  # WebRTC
}

# Empty for anything but a web address. A name and password in a URL can disguise the real host.
_NORMALISE = """(text) => {
  try {
    const url = new URL(text);
    return /^https?:$/.test(url.protocol) && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}"""

_HAS_TEXT = "() => document.body && document.body.innerText.trim().length > 0"


_PROXY_ERRORS = {
    "NS_ERROR_PROXY_FORBIDDEN": "that address isn't on the public internet.",
    "NS_ERROR_PROXY_BAD_GATEWAY": "there's no site at that address, or it didn't answer.",
}


class ReadError(Exception):
    """A page couldn't be read. The message is safe to show the Agent."""


class NeedsApproval(Exception):
    def __init__(self, url: str):
        super().__init__(url)
        self.url = url


@dataclass
class Session:
    """One Agent's cookies and storage, and the URLs Scout has shown it."""

    context: object
    always: Callable[[str], bool] = lambda url: False  # sites the Owner always allows
    seen: set[str] = field(default_factory=set)
    once: set[str] = field(default_factory=set)  # approved for the read under way
    used: float = field(default_factory=time.monotonic)
    downloads: dict = field(
        default_factory=dict
    )  # page -> a future, if we expect a file from it

    def may_open(self, url: str, here: str = "") -> bool:
        """The provenance rule. `here` is the page the browser is on, if any."""
        shown = self.seen | self.once
        if same_site(here, url) or is_homepage(url) or url in shown:
            return True
        # The browser tries https first when a link says http.
        if url.startswith("https:") and f"http{url[5:]}" in shown:
            return True
        return self.always(url)


class Pace:
    """One load of a site at a time, and never two within MIN_GAP seconds, across all Agents."""

    # shortcut: a redirect to another site doesn't wait for that site's turn. A browser wouldn't.
    def __init__(self):
        self._sites = {}  # site -> its lock and when its last load began

    @asynccontextmanager
    async def turn(self, url: str):
        site = self._sites.setdefault(site_of(url), [asyncio.Lock(), -MIN_GAP])
        async with site[0]:
            await asyncio.sleep(site[1] + MIN_GAP - time.monotonic())
            site[1] = time.monotonic()
            yield


class Browser:
    def __init__(self, camoufox, approvals, search=None):
        self._camoufox, self._approvals, self._search = camoufox, approvals, search
        self._sessions = {}
        self._lock = asyncio.Lock()
        self._pages = asyncio.Semaphore(MAX_PAGES)
        self._pace = Pace()

    async def session(self, agent: str) -> Session:
        async with self._lock:  # two first calls at once must not make two sessions
            session = self._sessions.get(agent)
            if session and time.monotonic() - session.used > SESSION_IDLE:
                del self._sessions[agent]
                await session.context.close()
                session = None
            if not session:
                context = await self._camoufox.new_context(service_workers="block")
                _log_requests(context, agent)
                always = partial(self._approvals.sites.allows, agent)
                session = Session(context, always)
                context.on(
                    "page",
                    lambda page: page.on("download", lambda d: _downloaded(session, d)),
                )
                await context.route("**/*", lambda route: _gate(route, session, agent))
                self._sessions[agent] = session
            session.used = time.monotonic()
            return session

    async def read(self, agent: str, url: str, reason: str = "") -> str:
        """A page's text and links, or a PDF's text."""
        session, found = await self._visit(agent, url, reason, _extract)
        session.seen.update(href for _, href in found["links"])
        return to_markdown(found)

    async def product(self, agent: str, url: str, reason: str = "") -> dict:
        _, found = await self._visit(agent, url, reason, _extract_product)
        return found

    async def _visit(self, agent: str, url: str, reason: str, extract):
        """Open a URL, asking the Owner if need be, and return the session and what `extract` finds."""
        try:
            session = await self.session(agent)
            once = set()  # the Approvals for this read; they end with it
            for _ in range(MAX_ASKS + 1):
                try:
                    return session, await self._load(session, url, once, extract)
                except NeedsApproval as e:
                    # Ask with no page open, because the Owner may take minutes.
                    url = await self._as_browser_writes(session, e.url)
                    ask = Ask(agent, "open", url, reason)
                    if not session.may_open(url) and not await self._approvals.ask(ask):
                        host = urlsplit(url).hostname
                        raise ReadError(f"Not read: {host}: {DENIED}") from e
                    once.add(url)
            raise ReadError("Not read: too many redirects that need an Approval.")
        except PlaywrightTimeout as e:
            raise ReadError("Not read: the page took too long to load.") from e
        except PlaywrightError as e:
            for code, meaning in _PROXY_ERRORS.items():
                if code in e.message:
                    raise ReadError(f"Not read: {meaning}") from e
            raise ReadError(f"Not read: {e.message.splitlines()[0]}") from e

    async def _load(self, session: Session, url: str, once: set[str], extract) -> dict:
        if not session.may_open(url) and url not in once:
            raise NeedsApproval(url)
        async with self._pace.turn(url), self._pages:
            page = await session.context.new_page()
            session.once |= once
            try:
                return await _read(page, url, session, extract)
            finally:
                session.once -= once
                session.used = time.monotonic()
                await page.close()

    async def search(self, agent: str, query: str) -> str:
        results = await self._search(agent, query)
        session = await self.session(agent)
        shown = []
        async with self._pages:
            page = await session.context.new_page()
            try:
                for title, url, summary in results:
                    # As the browser writes it, or it wouldn't match when the Agent opens it.
                    url = await page.evaluate(_NORMALISE, url)
                    if url and len(url) <= MAX_URL:
                        shown.append(
                            f"- [{title.translate(_BRACKETS)}](<{url}>)\n  {summary}"
                        )
                        session.seen.add(url)
            finally:
                await page.close()
        return "\n".join(shown) or "No results."

    async def _as_browser_writes(self, session: Session, url: str) -> str:
        """The URL exactly as the browser will ask for it, so the Owner approves what opens."""
        async with self._pages:
            page = await session.context.new_page()
            try:
                url = await page.evaluate(_NORMALISE, url)
            finally:
                await page.close()
        if not url:
            raise ReadError("Not read: that isn't a web address Scout can open.")
        return url


async def wait_for_hop_guard(camoufox, tries: int = 50) -> None:
    """Return once the hop guard is stopping requests. Until then a redirect could get past."""
    context = await camoufox.new_context()
    try:
        for _ in range(tries):
            page = await context.new_page()
            try:
                await page.goto("https://hop-guard.invalid/", timeout=5_000)
            except PlaywrightError as e:
                if (
                    "NS_ERROR_ABORT" in e.message
                ):  # without the guard, the proxy answers instead
                    return
            finally:
                await page.close()
            await asyncio.sleep(0.2)
    finally:
        await context.close()
    raise RuntimeError("the hop guard didn't start")


async def _gate(route, session: Session, agent: str) -> None:
    """Apply the provenance rule to every top-level page load, whatever started it."""
    request = route.request
    if request.is_navigation_request():
        try:
            frame = request.frame
            top, here = frame.parent_frame is None, frame.url
        except PlaywrightError:  # a new tab or window, which has no frame yet
            top, here = True, ""
        if top and not session.may_open(request.url, here):
            log.warning("needs approval agent=%s url=%s", agent, request.url)
            await route.abort("blockedbyclient")
            return
    await route.continue_()


def _log_requests(context, agent: str) -> None:
    """Log full URLs. The egress proxy sees only the site's name when a page uses HTTPS."""

    def note(url):
        if not url.startswith(("data:", "blob:")):
            log.info("request agent=%s url=%s", agent, url)

    context.on("request", lambda request: note(request.url))
    context.on(
        "page", lambda page: page.on("websocket", lambda socket: note(socket.url))
    )


async def _read(page, url: str, session: Session, extract) -> dict:
    tab = Tab(page, session)
    url, pdf = await tab.open(url)
    if pdf is not None:
        if extract is not _extract:
            raise ReadError("Not read: that's a PDF. Use read for its text.")
        try:
            return {"url": url, "links": [], **await pdf_text(pdf, MAX_TEXT)}
        except PdfError as e:
            raise ReadError(
                "Not read: Scout can't read that file. It may not be a PDF."
            ) from e
    if not await tab.settle():
        await page.reload(wait_until="domcontentloaded", timeout=45_000)
        if not await tab.settle():
            raise ReadError(
                "Not read: the page stayed blank. The site may be blocking Scout."
            )
    found = await extract(page)
    if not session.may_open(found["url"], url):  # a second check, in case one got past
        raise ReadError(
            "Not read: the site redirected somewhere that needs an Approval."
        )
    return found


async def _extract(page) -> dict:
    return await page.evaluate(_EXTRACT, [MAX_TEXT, MAX_LINKS, MAX_URL])


async def _extract_product(page) -> dict:
    found = await page.evaluate(_JSON_LD, [])
    product = find_product(found["blocks"])
    if not product:
        raise ReadError("That page has no product data. Use read for its text.")
    return {"url": found["url"], **product}


def _downloaded(session: Session, download) -> None:
    expected = session.downloads.pop(download.page, None)
    if expected:
        expected.set_result(download)
    else:  # a page offering files nobody asked for
        task = asyncio.ensure_future(download.cancel())
        task.add_done_callback(lambda t: t.cancelled() or t.exception())


async def _file(expected, url: str, session: Session) -> bytes:
    """The contents of a file that the browser downloaded instead of showing."""
    download = await asyncio.wait_for(expected, 5)
    try:
        if not session.may_open(download.url, url):
            raise ReadError(
                "Not read: the site redirected somewhere that needs an Approval."
            )
        # shortcut: the whole file reaches the disk before its size is checked. Cap it in the egress
        # proxy if a site ever fills the disk this way.
        path = Path(await asyncio.wait_for(download.path(), 45))
        return (
            b""
            if path.stat().st_size > MAX_BYTES
            else await asyncio.to_thread(path.read_bytes)
        )
    except TimeoutError as e:
        raise ReadError("Not read: the file took too long to download.") from e
    finally:
        await download.cancel()
        await download.delete()


class Tab:
    """A page, and the redirect the hop guard last stopped on it, for Scout to check."""

    def __init__(self, page, session: Session):
        self.page, self._session, self._hop = page, session, None
        page.on("response", self._note)

    def _note(self, response) -> None:
        request = response.request
        if not request.is_navigation_request() or request.frame != self.page.main_frame:
            return
        self._hop = None
        if 300 <= response.status < 400:
            target = urljoin(response.url, response.headers.get("location", ""))
            if _host(target) != _host(response.url):  # as in hop_guard/guard.js
                self._hop = target

    async def open(self, url: str) -> tuple[str, bytes | None]:
        """Open a URL, checking each redirect first. Returns the last URL, and the file if a PDF."""
        downloads = self._session.downloads
        for _ in range(MAX_HOPS):
            self._hop = None
            expected = downloads[self.page] = asyncio.get_running_loop().create_future()
            try:
                response = await self.page.goto(
                    url, wait_until="domcontentloaded", timeout=45_000
                )
                kind = response.headers.get("content-type", "") if response else ""
                if kind.lower().startswith("application/pdf"):
                    return url, await response.body()
                return url, None
            except PlaywrightError as e:
                if "Download is starting" in e.message:
                    return url, await _file(expected, url, self._session)
                if not self._hop or "NS_ERROR_ABORT" not in e.message:
                    raise
            finally:
                downloads.pop(self.page, None)
            if not self._session.may_open(self._hop, url):
                raise NeedsApproval(self._hop)
            url = self._hop
        raise ReadError("Not read: too many redirects.")

    async def settle(self) -> bool:
        """Wait for the page, following redirects it starts by itself. False if it stays blank.

        Shops do this: Boots sends new visitors to queue.boots.com and back.
        """
        for _ in range(MAX_HOPS):
            shown = await _settled(self.page)
            hop, here = self._hop, self.page.url
            if not hop or not self._session.may_open(hop, here):
                return shown
            try:
                await self.open(hop)
            except (
                NeedsApproval
            ):  # the page's idea, not the Agent's, so the Owner isn't asked
                return shown
        return False


def _host(url: str) -> str:
    return urlsplit(url).netloc.removeprefix("www.")


async def _settled(page) -> bool:
    """Wait for the page to go quiet and show some text. False if it stays blank."""
    try:
        await page.wait_for_load_state("networkidle", timeout=10_000)
    except PlaywrightTimeout:
        pass  # busy pages never go quiet; read what's there
    try:
        # Bot checks often show a blank page first, then reload into the real one.
        await page.wait_for_function(_HAS_TEXT, timeout=10_000)
    except PlaywrightError:  # still blank, or it reloaded itself mid-check
        return False
    await page.wait_for_timeout(1_000)
    return True


def to_markdown(found: dict) -> str:
    title = " ".join(found["title"].split())[:200] or found["url"]
    parts = [f"# {title}", found["url"], found["text"].strip()]
    if found["cut"]:
        parts.append(f"(Cut at {MAX_TEXT:,} characters.)")
    if found["links"]:
        links = [
            f"- [{t.translate(_BRACKETS)}](<{href}>)" for t, href in found["links"]
        ]
        parts.append("## Links\n\n" + "\n".join(links))
    return "\n\n".join(parts)


_BRACKETS = str.maketrans("[]", "()")
