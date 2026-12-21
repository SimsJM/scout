"""The browser: one Camoufox, with a separate session (cookies and storage) for each Agent."""

import asyncio

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from scout.homepage import is_homepage, same_site

MAX_TEXT = 50_000
MAX_LINKS = 200
MAX_PAGES = 4  # open at once, across all Agents

# Runs Scout's own fixed code in the page. The Agent can never supply any.
_EXTRACT = """([maxText, maxLinks]) => {
  const main = document.querySelector('main, [role=main]');
  const root = main && main.innerText.trim().length > 200 ? main : document.body;
  const links = [];
  for (const a of document.querySelectorAll('a[href]')) {
    if (links.length >= maxLinks) break;
    const text = a.innerText.replace(/\\s+/g, ' ').trim().slice(0, 100);
    const box = a.getBoundingClientRect();
    const shown = a.checkVisibility({opacityProperty: true, visibilityProperty: true});
    if (text && shown && box.width > 1 && box.height > 1 && /^https?:/.test(a.href))
      links.push([text, a.href]);
  }
  const text = root ? root.innerText : '';
  return {url: location.href, title: document.title, text: text.slice(0, maxText),
          cut: text.length > maxText, links};
}"""


_HAS_TEXT = "() => document.body && document.body.innerText.trim().length > 0"


class ReadError(Exception):
    """A page couldn't be read. The message is safe to show the Agent."""


class Browser:
    def __init__(self, camoufox):
        self._camoufox = camoufox
        self._sessions = {}
        self._lock = asyncio.Lock()
        self._pages = asyncio.Semaphore(MAX_PAGES)

    async def session(self, agent: str):
        async with self._lock:  # two first calls at once must not make two sessions
            if agent not in self._sessions:
                self._sessions[agent] = await self._camoufox.new_context(
                    service_workers="block"
                )
            return self._sessions[agent]

    async def read(self, agent: str, url: str) -> str:
        try:
            async with self._pages:
                page = await (await self.session(agent)).new_page()
                try:
                    return await _read(page, url)
                finally:
                    await page.close()
        except PlaywrightTimeout as e:
            raise ReadError("Not read: the page took too long to load.") from e
        except PlaywrightError as e:
            raise ReadError(f"Not read: {e.message.splitlines()[0]}") from e


async def _read(page, url: str) -> str:
    await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    if not await _settled(page):
        await page.reload(wait_until="domcontentloaded", timeout=45_000)
        if not await _settled(page):
            raise ReadError(
                "Not read: the page stayed blank. The site may be blocking Scout."
            )
    found = await page.evaluate(_EXTRACT, [MAX_TEXT, MAX_LINKS])
    # shortcut: this keeps the page from the Agent, but the browser has already visited it. The
    # egress proxy (issue 5) and the provenance rule (issue 6) stop the visit itself.
    if not same_site(url, found["url"]) and not is_homepage(found["url"]):
        raise ReadError(
            "Not read: the site redirected to a page that needs an Approval."
        )
    return to_markdown(found)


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
