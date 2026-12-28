"""The browser: one Camoufox, with a separate session (cookies and storage) for each Agent."""

import asyncio
import logging
import secrets
import tempfile
import time
from collections.abc import Callable
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from scout import verbs
from scout.approvals import STOP, Ask, NotApproved, one_line
from scout.checkout import PAID, UNKNOWN, Outcome
from scout.details import PLACEHOLDER, DetailsError, hide
from scout.homepage import is_homepage, same_site, site_of
from scout.pdf import MAX_BYTES, PdfError, pdf_text
from scout.product import find_product

log = logging.getLogger("scout.browser")

MAX_TEXT = 50_000
MAX_LINKS = 200
MAX_URL = 2_000  # longer links are left out
MAX_PAGES = 4  # open at once, across all Agents
MAX_HOPS = 10
MAX_LOAD = 120  # seconds for one page, whatever it does
MAX_TYPED = 500
MAX_FIELDS = 12  # in one Approval
MIN_GAP = 3  # seconds between loads of one site
SESSION_IDLE = (
    60 * 60
)  # seconds without a call before a session and its Seen URLs are dropped

DENIED = f"the Owner didn't approve it. {STOP}"
MAX_ASKS = 3  # for one read, counting redirects
HOP_GUARD = str(Path(__file__).with_name("hop_guard"))  # a small browser extension
HOP_GUARD_TEST = "https://hop-guard.invalid/"
HOLD = (
    24 * 60 * 60
)  # seconds before a shop can be tried again when a payment is in doubt

# Runs Scout's own fixed code in the page. The Agent can never supply any.
_EXTRACT = """([maxText, maxLinks, maxUrl]) => {
  const main = document.querySelector('main, [role=main]');
  const root = main && main.innerText.trim().length > 200 ? main : document.body;
  const links = [];
  // The main part first, because a shop's menus can use up the limit.
  const all = [...(main ? main.querySelectorAll('a[href]') : []), ...document.querySelectorAll('a[href]')];
  for (const a of new Set(all)) {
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
  blocks: [...document.querySelectorAll('script[type="application/ld+json"]')].slice(0, 20)
    .map(s => s.textContent).filter(t => t.length < 200000),
})"""

# Firefox settings that keep every connection inside the egress proxy.
PROXY_ONLY = {
    "network.proxy.failover_direct": False,  # if the proxy fails, don't go round it
    "network.proxy.allow_hijacking_localhost": True,  # send this machine's addresses to it too
    "network.http.http3.enable": False,
    "network.dns.disablePrefetch": True,
    "media.peerconnection.enabled": False,  # WebRTC
    # Firefox stops restarting its extensions, the hop guard included, once they've crashed a few times.
    "extensions.webextensions.crash.threshold": 1_000_000,
}


def launch_options(proxy_port: int, hop_guard: str = HOP_GUARD) -> dict:
    """How Camoufox starts, in Scout's own process or in one of its own."""
    return {
        "headless": True,
        "os": "windows",
        "locale": "en-GB",
        "proxy": {"server": f"http://127.0.0.1:{proxy_port}"},
        "firefox_user_prefs": PROXY_ONLY,
        "addons": [hop_guard],
        # Camoufox reports anonymous bot-check counts to its makers unless told not to, and
        # those reports wouldn't go through the egress proxy.
        "telemetry": False,
    }


# Empty for anything but a web address. A name and password in a URL can disguise the real host.
_NORMALISE = """(text) => {
  try {
    const url = new URL(text);
    return /^https?:$/.test(url.protocol) && !url.username && !url.password ? url.href : '';
  } catch { return ''; }
}"""

_SCROLL = "way => scrollBy(0, way * innerHeight * 0.9)"

_HAS_TEXT = "() => document.body && document.body.innerText.trim().length > 0"


TOO_BIG = (
    f"Not read: that file is over {MAX_BYTES // 1_000_000} MB, the most Scout reads."
)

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
    tab: object = None  # the page that open left open, for click and the other verbs
    found: dict = field(default_factory=dict)  # what the Agent was last shown on it
    acting: asyncio.Lock = field(default_factory=asyncio.Lock)
    tabs: dict = field(default_factory=dict)  # page -> its Tab, while it's open
    downloads: dict = field(
        default_factory=dict
    )  # page -> a future, if we expect a file from it
    pressing: str = ""  # the page where the Owner approved a press, so one form may go
    hidden: dict = field(default_factory=dict)  # values the Agent mustn't see

    def may_open(self, url: str, here: str = "") -> bool:
        """The provenance rule. `here` is the page the browser is on, if any."""
        shown = self.seen | self.once
        if same_site(here, url) or is_homepage(url) or url in shown:
            return True
        # The browser tries https first when a link says http.
        if url.startswith("https:") and f"http{url[5:]}" in shown:
            return True
        return self.always(url)


@contextmanager
def _explained():
    """Turn the browser's errors into messages for the Agent."""
    try:
        yield
    except (PlaywrightTimeout, TimeoutError) as e:
        raise ReadError("Not read: the page took too long.") from e
    except PlaywrightError as e:
        for code, meaning in _PROXY_ERRORS.items():
            if code in e.message:
                raise ReadError(f"Not read: {meaning}") from e
        raise ReadError(f"Not read: {e.message.splitlines()[0]}") from e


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
    def __init__(
        self,
        camoufox,
        approvals,
        search=None,
        details=None,
        connect=None,
        checkout=None,
    ):
        self._camoufox, self._approvals, self._search = camoufox, approvals, search
        self._details = details
        self._connect = connect  # for a browser in a process of its own
        self._checkout, self._paying = checkout, None
        self._in_doubt = {}  # shop's site -> when a checkout there ended with no clear answer
        self._sessions = {}
        self._lock = asyncio.Lock()
        self._pages = asyncio.Semaphore(MAX_PAGES)
        self._pace = Pace()

    async def session(self, agent: str) -> Session:
        async with self._lock:  # two first calls at once must not make two sessions
            await self._drop_idle()
            if self._connect:
                await self._reconnect()
            session = self._sessions.get(agent)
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

    async def _reconnect(self) -> None:
        """Connect to a browser that runs on its own, which starts afresh after each checkout."""
        if self._paying:
            raise ReadError(
                "Scout's browser is being used for a checkout. Wait for that to end."
            )
        if self._camoufox and self._camoufox.is_connected():
            return
        self._sessions.clear()  # the cookies went with the old browser
        try:
            self._camoufox = await self._connect()
        except (PlaywrightError, RuntimeError) as e:  # its message holds the token
            log.warning("can't reach the browser: %s", type(e).__name__)
            raise ReadError(
                "Scout's browser isn't ready. Try again in a minute."
            ) from None

    async def _drop_idle(self) -> None:
        for agent, session in list(self._sessions.items()):
            if time.monotonic() - session.used > SESSION_IDLE:
                del self._sessions[agent]
                # Whatever goes wrong, the other sessions still need sweeping.
                with suppress(PlaywrightError, TimeoutError):
                    async with asyncio.timeout(10):
                        await session.context.close()

    async def sweep(self) -> None:
        """Close idle sessions, for as long as Scout runs, so no page is left running."""
        while True:
            await asyncio.sleep(60)
            with suppress(PlaywrightError):
                async with self._lock:
                    await self._drop_idle()

    async def read(self, agent: str, url: str, reason: str = "") -> str:
        """A page's text and links, or a PDF's text."""
        session, found = await self._visit(agent, url, reason, _extract)
        session.seen.update(href for _, href in found["links"])
        found = hide(found, session.hidden)
        return to_markdown(found) + found.get("note", "")

    async def product(self, agent: str, url: str, reason: str = "") -> dict:
        session, found = await self._visit(agent, url, reason, _extract_product)
        return hide(found, session.hidden)

    async def _visit(self, agent: str, url: str, reason: str, extract):
        """Open a URL, asking the Owner if need be, and return the session and what `extract` finds."""
        with _explained():
            session = await self.session(agent)
            once = set()  # the Approvals for this read; they end with it
            start = url
            for asked in range(MAX_ASKS + 1):
                try:
                    return session, await self._load(session, url, once, extract)
                except NeedsApproval as e:
                    if asked == MAX_ASKS:
                        break
                    # Ask with no page open, because the Owner may take minutes.
                    redirect = e.url != url
                    url = await self._as_browser_writes(session, e.url)
                    if not redirect:
                        start = url
                    # Shops send visitors elsewhere and back. The sites wrote that URL, not the Agent.
                    back = redirect and same_site(start, url)
                    ask = Ask(agent, "open", url, reason)
                    if not (back or session.may_open(url)):
                        host = urlsplit(url).hostname
                        await self._approve(ask, f"Not read: {host}")
                    once.add(url)
            raise ReadError("Not read: too many redirects that need an Approval.")

    async def _approve(self, ask: Ask, otherwise: str) -> None:
        """Return only if the Owner says yes."""
        try:
            yes = await self._approvals.ask(ask)
        except NotApproved as e:
            raise ReadError(f"{otherwise}: {e}") from e
        if not yes:
            raise ReadError(f"{otherwise}: {DENIED}")

    async def _load(self, session: Session, url: str, once: set[str], extract) -> dict:
        if not session.may_open(url) and url not in once:
            raise NeedsApproval(url)
        async with self._pace.turn(url), self._pages:
            tab = Tab(await session.context.new_page(), session)
            session.once |= once
            try:
                async with asyncio.timeout(MAX_LOAD):
                    found = await _read(tab, url, extract)
            except BaseException:
                await tab.close()
                raise
            finally:
                session.once -= once
                session.used = time.monotonic()
        if extract is verbs.find:
            await self._keep(session, tab, found)
        else:
            await tab.close()
        return found

    async def _keep(self, session: Session, tab, found: dict) -> None:
        """Make this the page that the verbs act on. One for each Agent."""
        old, before = session.tab, session.found
        session.tab, session.found = tab, found
        session.seen.update(href for _, href in found["links"])
        if old and old is not tab:
            await old.close()
        elif before:
            with suppress(PlaywrightError):  # it goes by itself when the page moves on
                await before["handle"].dispose()

    def hide(self, agent: str, message: str) -> str:
        """An error for the Agent, without the values it mustn't see: a host or a file name can hold one."""
        session = self._sessions.get(agent)
        return hide(message, session.hidden) if session else message

    async def open(self, agent: str, url: str, reason: str = "") -> str:
        session, found = await self._visit(agent, url, reason, verbs.find)
        found = hide(found, session.hidden)  # before to_text cuts long names short
        text = verbs.to_text(found) + found.get("note", "")
        # Again, because to_text turns characters nobody can see into spaces.
        return hide(text, session.hidden)

    async def snapshot(self, agent: str) -> str:
        return await self._act(agent, None)

    async def click(self, agent: str, ref: int) -> str:
        async def act(session):
            handle, about = await self._element(session, ref)
            if why := verbs.why_not_click(about):
                can_ask = not verbs.why_not_press(about)
                leaves = (
                    "leaves that to the Owner" if not can_ask else "can ask: use press"
                )
                raise ReadError(f"Not clicked: {why}. Scout {leaves}.")
            await handle.click(timeout=5_000)

        return await self._act(agent, act)

    async def select(self, agent: str, ref: int, option: str) -> str:
        async def act(session):
            handle, about = await self._element(session, ref)
            if about["tag"] != "SELECT":
                raise ReadError("Not selected: that isn't a list.")
            if why := verbs.why_not_select(option, session.found["shown"][ref - 1]):
                raise ReadError(f"Not selected: {why}.")
            await handle.select_option(label=option, timeout=5_000)

        return await self._act(agent, act)

    async def scroll(self, agent: str, down: bool = True) -> str:
        async def act(session):
            await session.tab.page.evaluate(_SCROLL, 1 if down else -1)

        return await self._act(agent, act)

    async def back(self, agent: str) -> str:
        async def act(session):
            await session.tab.page.go_back(
                wait_until="domcontentloaded", timeout=45_000
            )

        return await self._act(agent, act)

    async def press(self, agent: str, ref: int, reason: str = "") -> str:
        """Click what click refuses, such as "Continue to delivery", once the Owner says yes."""
        session, tab, url, (before,) = await self._look(agent, [ref])
        if why := verbs.why_not_press(before):
            raise ReadError(f"Not pressed: {why}. Scout leaves that to the Owner.")
        words = " ".join(before["words"].split())
        await self._approve(Ask(agent, "press", url, reason, words), "Not pressed")

        async def act(session):
            (handle,) = await self._same(
                session, tab, url, [ref], [before], "Not pressed"
            )
            session.pressing = url
            await handle.click(timeout=5_000)

        try:
            return await self._act(agent, act, "")
        finally:
            session.pressing = ""

    async def type(self, agent: str, ref: int, text: str, reason: str = "") -> str:
        return await self.fill(agent, [{"ref": ref, "text": text}], reason)

    async def fill(self, agent: str, fields: list[dict], reason: str = "") -> str:
        """Type into fields, once the Owner has seen the exact text of all of them and said yes."""
        refs, texts = [f["ref"] for f in fields], [f["text"] for f in fields]
        if not 1 <= len(fields) <= MAX_FIELDS or len(set(refs)) != len(refs):
            raise ReadError(
                f"Not typed: use 1 to {MAX_FIELDS} fields, each of them once."
            )
        if not all(t.isprintable() and 1 <= len(t) <= MAX_TYPED for t in texts):
            raise ReadError(
                f"Not typed: use 1 to {MAX_TYPED} characters, with no new lines."
            )
        wanted = [t for t in texts if "{{" in t]
        if not all(PLACEHOLDER.fullmatch(t) for t in wanted):
            raise ReadError(
                "Not typed: a field takes plain text, or one placeholder such as {{home.postcode}}, "
                "not both."
            )
        if wanted and not self._details:
            raise ReadError("Not typed: Scout has no details provider to fill that in.")
        session, tab, url, before = await self._look(agent, refs)
        if wanted and not url.startswith("https://"):
            raise ReadError("Not typed: the page isn't secure (https).")
        for about in before:
            if why := verbs.why_not_type(about):
                raise ReadError(f"Not typed: {why}. Scout leaves that to the Owner.")
        shown = texts[0]
        if len(texts) > 1:
            names = [session.found["shown"][ref - 1]["text"] for ref in refs]
            for name, about in zip(names, before, strict=True):
                if " ".join(name.split()) not in " ".join(about["words"].split()):
                    raise ReadError(
                        "Not typed: a field's name changed. Take a snapshot to see the page."
                    )
            shown = "; ".join(
                f"{one_line(name, 40) or 'a field'}: {text}"
                for name, text in zip(names, texts, strict=True)
            )
            if len(shown) > MAX_TYPED:
                raise ReadError(
                    "Not typed: that's too much to show the Owner at once. Use fewer fields."
                )
        await self._approve(Ask(agent, "type", url, reason, shown), "Not typed")
        values = {}
        if wanted:
            try:
                found = await self._details.fill(wanted, urlsplit(url).hostname)
            except DetailsError as e:
                raise ReadError(f"Not typed: {e}.") from None
            values = dict(zip(wanted, found, strict=True))
            # Before typing, because the page may show them at once.
            session.hidden |= {value: name for name, value in values.items()}

        async def act(session):
            handles = await self._same(session, tab, url, refs, before, "Not typed")
            for handle, text in zip(handles, texts, strict=True):
                try:
                    await handle.fill(values.get(text, text), timeout=5_000)
                except PlaywrightError as e:  # its message holds what was typed
                    raise ReadError(
                        "Not typed: a field didn't take the text. Take a snapshot to see the page."
                    ) from None if text in values else e

        return await self._act(agent, act)

    async def checkout(self, agent: str, card: str) -> str:
        """Hand the open payment page to the service that pays, and leave the browser to it."""
        if sum(c.isdigit() for c in card) > 11:
            raise ReadError(
                "Not started: give the name of a card, never its number. Tell the Owner that a card "
                "number was written here."
            )
        with _explained():
            session = await self.session(agent)
            async with session.acting, asyncio.timeout(MAX_LOAD):
                if not session.tab:
                    raise ReadError("Open the shop's payment page first.")
                url = session.tab.page.url
                # The site, so that www. or pay. isn't another shop.
                shop = site_of(url) or urlsplit(url).hostname
                if not url.startswith("https://"):
                    raise ReadError("Not paid: the page isn't secure (https).")
                if time.monotonic() - self._in_doubt.get(shop, -HOLD) < HOLD:
                    raise ReadError(
                        f"Not started: an earlier checkout at {shop} may have gone through. Don't try "
                        "again there or at another shop. Tell the Owner to check it."
                    )
                if self._paying:
                    raise ReadError(
                        "Not started: another checkout is running. Wait for it."
                    )
                self._paying = asyncio.current_task()
                try:
                    state = await session.context.storage_state()
                except BaseException:
                    self._paying = None
                    raise
        # If the Agent hangs up, this carries on: the Owner may already be paying.
        paying = self._paying = asyncio.create_task(
            self._pay(agent, shop, url, state, card)
        )
        outcome = await asyncio.shield(paying)
        why = f" ({outcome.why})" if outcome.why else ""
        if outcome.what == PAID:
            return f"Paid at {shop}. Tell the Owner to look for the shop's confirmation email."
        if outcome.what == UNKNOWN:
            return (
                f"It isn't certain whether {shop} was paid{why}. Don't try again, there or at another "
                "shop. Tell the Owner to check the shop and their bank."
            )
        return f"Not paid: nothing was charged at {shop}{why}. {STOP}"

    async def _pay(self, agent, shop, url, state, card) -> Outcome:
        self._in_doubt[shop] = time.monotonic()  # until there's a clear answer
        try:
            # Leave the browser before asking, so nothing here can touch it while the card is in it.
            self._sessions.clear()
            with suppress(PlaywrightError, TimeoutError):
                async with asyncio.timeout(10):
                    await self._camoufox.close()
            task = secrets.token_hex(16)
            log.warning("checkout agent=%s task=%s shop=%s", agent, task, shop)
            outcome = await self._checkout.pay(task, agent, url, state, card)
            log.warning("checkout task=%s outcome=%s", task, outcome.what)
            if outcome.what != UNKNOWN:
                del self._in_doubt[shop]
            return outcome
        finally:
            self._paying = None

    async def _look(self, agent: str, refs: list[int]):
        """What these elements are now, for the Owner to approve."""
        with _explained():
            session = await self.session(agent)
            async with session.acting:
                before = [(await self._element(session, ref))[1] for ref in refs]
                return session, session.tab, session.tab.page.url, before

    async def _same(self, session, tab, url, refs, before, otherwise: str) -> list:
        """The elements, if nothing changed. The Owner may have taken minutes, and approved the page as it was."""
        now = [await self._element(session, ref) for ref in refs]
        if (
            session.tab is not tab
            or tab.page.url != url
            or [about for _, about in now] != before
        ):
            raise ReadError(
                f"{otherwise}: the page changed while the Owner was being asked."
            )
        return [handle for handle, _ in now]

    async def _element(self, session: Session, ref: int):
        if not session.tab:
            raise ReadError("Open a page first.")
        handle = await verbs.element(session.found, ref)
        if not handle:
            raise ReadError(
                f"There's no element {ref}. Take a snapshot to see what there is."
            )
        return handle, await verbs.describe(handle)

    async def _act(
        self, agent: str, act, instead=" To ask the Owner for it, use press."
    ) -> str:
        """Do something on the Agent's open page, then show what the page is now."""
        with _explained():
            session = await self.session(agent)
            async with session.acting, asyncio.timeout(MAX_LOAD):
                tab = session.tab
                if not tab:
                    raise ReadError("Open a page first.")
                before = tab
                tab.stopped, tab.stopped_form = "", False
                if act:
                    async with self._pace.turn(tab.page.url):
                        await act(session)
                        await tab.page.wait_for_timeout(
                            500
                        )  # for the page to start moving
                        tab = await tab.newest()
                        await tab.settle()
                try:
                    found = await verbs.find(tab.page)
                except BaseException:
                    if tab is not session.tab:
                        await tab.close()  # nothing else would
                    raise
                session.used = time.monotonic()
                await self._keep(session, tab, found)
                text = verbs.to_text(hide(found, session.hidden))
                if before.stopped_form:
                    text += f"\n\nThat tried to submit a form, and Scout stopped it.{instead}"
                if tab.stopped:
                    text += _led_to(tab.stopped)
                return hide(text, session.hidden)

    async def search(self, agent: str, query: str) -> str:
        results = await self._search(agent, query)
        shown = []
        with _explained():
            session = await self.session(agent)
            async with self._pages:
                page = await session.context.new_page()
                try:
                    for title, url, summary in results:
                        # As the browser writes it, or it wouldn't match when the Agent opens it.
                        url = await page.evaluate(_NORMALISE, url)
                        if url and len(url) <= MAX_URL:
                            shown.append(
                                f"- [{title.translate(_BRACKETS)}](<{url}>)\n  {summary.translate(_BRACKETS)}"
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
                await page.goto(HOP_GUARD_TEST, timeout=5_000)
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
            page = frame.page
            tab = session.tab if session.tab and session.tab.page == page else None
        except PlaywrightError:  # a new tab or window, which has no frame yet
            top, here, tab, page = True, "", session.tab, None
        approved = ""
        if top and tab:  # the first page load uses the Approval up, form or not
            approved, session.pressing = session.pressing, ""
        # A page that's only being read may send itself a form, as some bot checks do. Any button can
        # submit one by script, so no label shows which ones do.
        stays = same_site(here, request.url)
        # A window that a page opened isn't being read, however late it comes.
        if tab or page not in session.tabs or session.acting.locked():
            stays = stays and same_site(approved, here)
        if top and request.method != "GET" and not stays:
            log.warning("stopped a form agent=%s url=%s", agent, request.url)
            if tab:
                tab.stopped_form = True
            elif reading := session.tabs.get(page):
                reading.stopped = request.url
            await route.abort("blockedbyclient")
            return
        if top and not session.may_open(request.url, here):
            log.warning("needs approval agent=%s url=%s", agent, request.url)
            if tab := tab or session.tabs.get(page):
                tab.stopped = request.url
            await route.abort("blockedbyclient")
            return
    _log_request(agent, request.url)
    await route.continue_()


def _log_requests(context, agent: str) -> None:
    """Log what the gate never sees: redirects and WebSockets."""

    def redirected(request):
        before = request.redirected_from
        if not before:
            return  # the gate logs it
        if request.is_navigation_request() and _host(before.url) != _host(request.url):
            return  # the hop guard stopped it
        _log_request(agent, request.url)

    context.on("request", redirected)
    context.on(
        "page",
        lambda page: page.on(
            "websocket", lambda socket: _log_request(agent, socket.url)
        ),
    )


def _log_request(agent: str, url: str) -> None:
    """Log the full URL. The egress proxy sees only the site's name when a page uses HTTPS."""
    if not url.startswith(("data:", "blob:")):
        log.info("request agent=%s url=%s", agent, url)


async def _read(tab, url: str, extract) -> dict:
    page, session = tab.page, tab.session
    url, pdf = await tab.open(url)
    if pdf is not None:
        if extract is not _extract:
            raise ReadError("Not opened: that's a PDF. Use read for its text.")
        if len(pdf) > MAX_BYTES:
            raise ReadError(TOO_BIG)
        try:
            found = await pdf_text(pdf, MAX_TEXT)
        except PdfError as e:
            raise ReadError(
                "Not read: Scout can't read that file. It may not be a PDF."
            ) from e
        if not found["text"].strip():
            raise ReadError(
                "Not read: that PDF has no text. It may be a scan, which Scout can't read."
            )
        return {"url": url, "links": [], **found}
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
    if tab.stopped:
        found["note"] = _led_to(tab.stopped)
    return found


def _led_to(url: str) -> str:
    return (
        f"\n\nThat led to <{url[:MAX_URL]}>, which wasn't opened because it needs the Owner's "
        "Approval. To ask for it, use open."
    )


async def _extract(page) -> dict:
    return await page.evaluate(_EXTRACT, [MAX_TEXT, MAX_LINKS, MAX_URL])


async def _extract_product(page) -> dict:
    found = await page.evaluate(_JSON_LD, [])
    product = await asyncio.to_thread(find_product, found["blocks"])
    if not product:
        raise ReadError("That page has no product data. Use read for its text.")
    return {"url": found["url"], **product}


def _downloaded(session: Session, download) -> None:
    expected = session.downloads.pop(download.page, None)
    if expected and not expected.done():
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
        # The whole file reaches the disk before its size is checked, but the egress proxy caps it.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "file")  # a browser in another process keeps its own
            await asyncio.wait_for(download.save_as(path), 45)
            if path.stat().st_size > MAX_BYTES:
                raise ReadError(TOO_BIG)
            return await asyncio.to_thread(path.read_bytes)
    except TimeoutError as e:
        raise ReadError("Not read: the file took too long to download.") from e
    finally:
        await download.cancel()
        await download.delete()


class Tab:
    """A page, and the redirect the hop guard last stopped on it, for Scout to check."""

    def __init__(self, page, session: Session):
        self.page, self.session, self._hop = page, session, None
        self.stopped = ""  # the last URL it was kept from opening
        self.stopped_form = False
        self._popups = []
        session.tabs[page] = self
        page.on("response", self._note)
        page.on("popup", lambda popup: self._popups.append(popup))

    async def close(self) -> None:
        self.session.tabs.pop(self.page, None)
        for page in [*self._popups, self.page]:
            # It may have closed itself, or be too busy to answer.
            with suppress(PlaywrightError, TimeoutError):
                async with asyncio.timeout(10):
                    await page.close()

    async def newest(self) -> "Tab":
        """The tab a click opened, if it was allowed to load, or this one."""
        while self._popups:
            page = self._popups.pop()
            with suppress(PlaywrightError):
                await page.wait_for_load_state("domcontentloaded", timeout=10_000)
            if self.session.may_open(page.url):
                return Tab(page, self.session)
            await page.close()
        return self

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
        downloads = self.session.downloads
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
                    return url, await _file(expected, url, self.session)
                if not self._hop or "NS_ERROR_ABORT" not in e.message:
                    raise
            finally:
                downloads.pop(self.page, None)
            if not self.session.may_open(self._hop, url):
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
            if not hop:
                return shown
            if not self.session.may_open(hop, here):
                self.stopped = hop
                return shown
            try:
                await self.open(hop)
            except (
                NeedsApproval
            ) as e:  # the page's idea, not the Agent's, so the Owner isn't asked
                self.stopped = e.url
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
