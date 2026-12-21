import asyncio

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

from scout.browser import Browser, ReadError, to_markdown

URL = "https://argos.co.uk/"


class Page:
    """A page whose text appears only after `reloads` reloads (None: never)."""

    url = URL

    def __init__(self, reloads=0, error=None):
        self.reloads, self.error, self.loads, self.closed = reloads, error, 0, False

    async def goto(self, url, **options):
        if self.error:
            raise self.error

    async def reload(self, **options):
        self.loads += 1

    async def wait_for_load_state(self, state, **options):
        raise PlaywrightTimeout("busy")

    async def wait_for_function(self, script, **options):
        if self.reloads is None or self.loads < self.reloads:
            raise PlaywrightTimeout("blank")

    async def wait_for_timeout(self, ms):
        pass

    async def evaluate(self, script, limits):
        return {"text": "Hello", "cut": False, "links": [["Sale", URL + "sale"]]}

    async def title(self):
        return "Argos"

    async def close(self):
        self.closed = True


class Camoufox:
    def __init__(self, page=None):
        self.page = page

    async def new_context(self, **options):
        await asyncio.sleep(0)
        context = type("Context", (), {})()
        context.new_page = self.new_page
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
    ],
)
def test_a_failed_read_says_why(page, message):
    with pytest.raises(ReadError, match=message):
        read(page)
    assert page.closed


def test_page_text_cannot_break_out_of_a_link():
    found = {"text": "x", "cut": True, "links": [["a](https://evil.com) [b", URL]]}
    text = to_markdown("a\n# b", URL, found)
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
