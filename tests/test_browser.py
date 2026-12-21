import asyncio
import logging

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from scout.browser import MAX_PAGES, Browser, ReadError, to_markdown

URL = "https://argos.co.uk/"


class Page:
    """A page whose text appears only after `reloads` reloads (None: never)."""

    def __init__(self, reloads=0, error=None, lands_on=URL, blank=None):
        self.reloads, self.error, self.lands_on, self.blank = (
            reloads,
            error,
            lands_on,
            blank,
        )
        self.loads, self.closed = 0, False

    async def goto(self, url, **options):
        if self.error:
            raise self.error

    async def reload(self, **options):
        self.loads += 1

    async def wait_for_load_state(self, state, **options):
        raise PlaywrightTimeout("busy")

    async def wait_for_function(self, script, **options):
        if self.reloads is None or self.loads < self.reloads:
            raise self.blank or PlaywrightTimeout("blank")

    async def wait_for_timeout(self, ms):
        pass

    async def evaluate(self, script, limits):
        links = [["Sale", URL + "sale"]]
        return {
            "url": self.lands_on,
            "title": "Argos",
            "text": "Hello",
            "cut": False,
            "links": links,
        }

    async def close(self):
        self.closed = True


class Camoufox:
    def __init__(self, page=None):
        self.page = page
        self.handlers = {}

    async def new_context(self, **options):
        await asyncio.sleep(0)
        context = type("Context", (), {})()
        context.new_page = self.new_page
        context.on = self.handlers.setdefault
        return context

    async def new_page(self):
        return self.page


def read(page):
    return asyncio.run(Browser(Camoufox(page)).read("ada", URL))


@pytest.mark.parametrize("reloads", [0, 1])
def test_read_returns_text_and_links(reloads):
    page = Page(reloads)
    assert (
        read(page) == f"# Argos\n\n{URL}\n\nHello\n\n## Links\n\n- [Sale](<{URL}sale>)"
    )
    assert page.loads == reloads
    assert page.closed


@pytest.mark.parametrize(
    ("page", "message"),
    [
        (Page(reloads=None), "blank"),
        (Page(error=PlaywrightTimeout("Timeout 45000ms")), "too long"),
        (
            Page(error=PlaywrightError("Page.goto: NS_ERROR_UNKNOWN_HOST\nlog")),
            "UNKNOWN_HOST$",
        ),
        (
            Page(error=PlaywrightError("Page.goto: NS_ERROR_PROXY_FORBIDDEN")),
            "public internet",
        ),
        (
            Page(error=PlaywrightError("Page.goto: NS_ERROR_PROXY_BAD_GATEWAY")),
            "no site",
        ),
    ],
)
def test_a_failed_read_says_why(page, message):
    with pytest.raises(ReadError, match=message):
        read(page)
    assert page.closed


def test_a_page_that_reloads_itself_mid_check_is_tried_again():
    page = Page(reloads=1, blank=PlaywrightError("Execution context was destroyed"))
    assert "Hello" in read(page)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.argos.co.uk/",
        "https://www.argos.co.uk/en-gb/?from=home",  # same site
        "https://www.sainsburys.co.uk/",  # another site's homepage
    ],
)
def test_redirects_that_are_allowed(url):
    assert url in read(Page(lands_on=url))


@pytest.mark.parametrize(
    "url",
    [
        "http://192.0.2.1/admin",
        "http://localhost/",
        "http://router.local/",
        "https://evil.com/?q=1",
        "https://argos.co.uk.evil.com/",
        "https://jamie.github.io/",
        "about:blank",
        "file:///etc/passwd",
    ],
)
def test_a_redirect_to_anywhere_else_is_refused(url):
    page = Page(lands_on=url)
    with pytest.raises(ReadError, match="redirected") as e:
        read(page)
    assert "Hello" not in str(e.value)
    assert page.closed


def test_a_crashed_browser_is_a_read_error():
    class Crashed(Camoufox):
        async def new_page(self):
            raise PlaywrightError("Target closed")

    with pytest.raises(ReadError, match="Target closed"):
        asyncio.run(Browser(Crashed()).read("ada", URL))


def test_every_request_is_logged_with_its_full_url(caplog):
    caplog.set_level(logging.INFO, "scout")
    camoufox = Camoufox()
    asyncio.run(Browser(camoufox).session("ada"))
    for url in ("https://evil.com/?q=secret", "data:text/plain,x"):
        camoufox.handlers["request"](type("Request", (), {"url": url}))
    assert caplog.messages == ["request agent=ada url=https://evil.com/?q=secret"]


def test_only_a_few_pages_open_at_once():
    open_now, most = 0, 0

    class Slow(Page):
        async def goto(self, url, **options):
            nonlocal open_now, most
            open_now += 1
            most = max(most, open_now)
            await asyncio.sleep(0.01)
            open_now -= 1

    async def go():
        browser = Browser(Camoufox(Slow()))
        await asyncio.gather(*(browser.read("ada", URL) for _ in range(20)))

    asyncio.run(go())
    assert most == MAX_PAGES


def test_page_text_cannot_break_out_of_a_link():
    found = {
        "url": URL,
        "title": "a\n# b",
        "text": "x",
        "cut": True,
        "links": [["a](https://evil.com) [b", URL]],
    }
    text = to_markdown(found)
    assert text.startswith("# a # b\n")
    assert f"- [a)(https://evil.com) (b](<{URL}>)" in text
    assert "Cut at" in text


def test_each_agent_keeps_its_own_browser_session():
    async def go():
        browser = Browser(Camoufox())
        ada, again, bob = await asyncio.gather(
            *(browser.session(a) for a in ("ada", "ada", "bob"))
        )
        assert ada is again
        assert ada is not bob

    asyncio.run(go())
