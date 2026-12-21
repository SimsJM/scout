"""The browser: one Camoufox, with a separate session (cookies and storage) for each Agent."""

import asyncio

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

MAX_TEXT = 50_000
MAX_LINKS = 200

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
  return {text: text.slice(0, maxText), cut: text.length > maxText, links};
}"""


_HAS_TEXT = "() => document.body && document.body.innerText.trim().length > 0"


class ReadError(Exception):
    """A page couldn't be read. The message is safe to show the Agent."""


class Browser:
    # shortcut: if Camoufox crashes, every read fails until Scout restarts. Relaunch it here if
    # that happens in practice.
    def __init__(self, camoufox):
        self._camoufox = camoufox
        self._sessions = {}
        self._lock = asyncio.Lock()

    async def session(self, agent: str):
        async with self._lock:  # two first calls at once must not make two sessions
            if agent not in self._sessions:
                self._sessions[agent] = await self._camoufox.new_context(
                    service_workers="block"
                )
            return self._sessions[agent]

    async def read(self, agent: str, url: str) -> str:
        page = await (await self.session(agent)).new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            if not await _settled(page):
                await page.reload(wait_until="domcontentloaded", timeout=45_000)
                if not await _settled(page):
                    raise ReadError(
                        "Not read: the page stayed blank. The site may be blocking Scout."
                    )
            found = await page.evaluate(_EXTRACT, [MAX_TEXT, MAX_LINKS])
            return to_markdown(await page.title(), page.url, found)
        except PlaywrightTimeout as e:
            raise ReadError("Not read: the page took too long to load.") from e
        except PlaywrightError as e:
            raise ReadError(f"Not read: {e.message.splitlines()[0]}") from e
        finally:
            await page.close()


async def _settled(page) -> bool:
    """Wait for the page to go quiet and show some text. False if it stays blank."""
    try:
        await page.wait_for_load_state("networkidle", timeout=10_000)
    except PlaywrightTimeout:
        pass  # busy pages never go quiet; read what's there
    try:
        # Bot checks often show a blank page first, then reload into the real one.
        await page.wait_for_function(_HAS_TEXT, timeout=10_000)
    except PlaywrightTimeout:
        return False
    await page.wait_for_timeout(1_000)
    return True


def to_markdown(title: str, url: str, found: dict) -> str:
    title = " ".join(title.split())[:200] or url
    parts = [f"# {title}", url, found["text"].strip()]
    if found["cut"]:
        parts.append(f"(Cut at {MAX_TEXT:,} characters.)")
    if found["links"]:
        links = [
            f"- [{t.translate(_BRACKETS)}](<{href}>)" for t, href in found["links"]
        ]
        parts.append("## Links\n\n" + "\n".join(links))
    return "\n\n".join(parts)


_BRACKETS = str.maketrans("[]", "()")
