import asyncio
import logging
import time

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

import scout.browser
from scout.browser import (
    _NORMALISE,
    MAX_PAGES,
    SESSION_IDLE,
    Browser,
    Pace,
    ReadError,
    Session,
    _downloaded,
    to_markdown,
    wait_for_hop_guard,
)
from scout.pdf import MAX_BYTES
from tests.pdfs import make_pdf

URL = "https://argos.co.uk/"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(scout.browser, "MIN_GAP", 0)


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
        self.main_frame = object()

    @property
    def url(self):
        return self.lands_on

    def on(self, event, handler):
        if event == "response":
            self.note = handler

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
        if script == _NORMALISE:
            return limits if limits.startswith("http") else ""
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


class Owner:
    """Approvals, from an Owner who says yes to these URLs and no to the rest."""

    def __init__(self, *yes, always=()):
        self.yes, self.always, self.asked = yes, always, []
        self.sites = self

    def allows(self, agent, url):
        return url in self.always

    async def ask(self, ask):
        self.asked.append((ask.agent, ask.action, ask.url, ask.reason))
        return ask.url in self.yes


class Camoufox:
    def __init__(self, page=None):
        self.page = page
        self.handlers = {}
        self.contexts = self.closed = 0

    async def route(self, pattern, handler):
        self.gate = handler

    async def close(self):
        self.closed += 1

    async def new_context(self, **options):
        await asyncio.sleep(0)
        context = type("Context", (), {})()
        context.new_page = self.new_page
        context.on = self.handlers.setdefault
        context.route = self.route
        context.close = self.close
        self.contexts += 1
        return context

    async def new_page(self):
        return self.page


def read(page):
    return asyncio.run(Browser(Camoufox(page), Owner()).read("ada", URL))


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
        asyncio.run(Browser(Crashed(), Owner()).read("ada", URL))


def test_what_leaves_is_logged_with_its_full_url(caplog):
    caplog.set_level(logging.INFO, "scout")

    def request(url, before=None, navigation=True):
        about = {"url": url, "method": "GET"}
        about["is_navigation_request"] = lambda self: navigation
        about |= {"redirected_from": before, "frame": Frame()}
        return type("Request", (), about)()

    class Frame:
        parent_frame, url, page = None, "about:blank", None

    class Route:
        def __init__(self, request):
            self.request = request

        async def abort(self, code):
            pass

        async def continue_(self):
            pass

    async def go():
        camoufox = Camoufox()
        await Browser(camoufox, Owner()).session("ada")
        first = request(URL)
        await camoufox.gate(Route(first))
        await camoufox.gate(Route(request("https://evil.com/?q=blocked")))
        await camoufox.gate(Route(request("https://cdn.com/a?q=1", navigation=False)))
        await camoufox.gate(Route(request("data:text/plain,x", navigation=False)))
        note = camoufox.handlers["request"]
        note(first)
        note(request(URL + "next", first))
        note(request("https://evil.com/?q=stopped", first))
        note(request("https://cdn.com/b", first, navigation=False))

    asyncio.run(go())
    logged = [
        m.split("url=")[1] for m in caplog.messages if m.startswith("request agent=ada")
    ]
    assert logged == [URL, "https://cdn.com/a?q=1", URL + "next", "https://cdn.com/b"]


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
        browser = Browser(Camoufox(Slow()), Owner())
        await asyncio.gather(
            *(browser.read("ada", f"https://site{n}.com/") for n in range(20))
        )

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
        browser = Browser(Camoufox(), Owner())
        ada, again, bob = await asyncio.gather(
            *(browser.session(a) for a in ("ada", "ada", "bob"))
        )
        assert ada is again
        assert ada is not bob

    asyncio.run(go())


@pytest.mark.parametrize(
    ("url", "here", "opens"),
    [
        ("https://shop.com/a?b=1#c", "", True),  # seen
        (
            "https://plain.com/a",
            "",
            True,
        ),  # seen as http, and the browser tries https first
        ("http://shop.com/a?b=1#c", "", False),  # seen as https only
        ("https://shop.com/a?b=1", "", False),  # must match exactly
        ("https://shop.com/a?b=2#c", "", False),
        ("https://shop.com/A?b=1#c", "", False),
        ("https://never-seen.com/", "", True),  # a homepage
        ("https://never-seen.com/?q=secret", "", False),
        ("https://never-seen.com/?q=secret", "about:blank", False),
        ("https://argos.co.uk/basket", "https://www.argos.co.uk/", True),  # same site
        ("https://evil.co.uk/basket", "https://www.argos.co.uk/", False),
        ("https://a.github.io/x", "https://a.github.io/", True),
        ("https://b.github.io/x", "https://a.github.io/", False),
        ("file:///etc/passwd", "file:///", False),
        ("about:blank", "about:blank", False),
        ("", "", False),
    ],
)
def test_the_provenance_rule(url, here, opens):
    session = Session(None, seen={"https://shop.com/a?b=1#c", "http://plain.com/a"})
    assert session.may_open(url, here) is opens


def test_links_on_a_page_open_afterwards_for_that_agent_only():
    async def go():
        browser = Browser(Camoufox(Page()), Owner())
        with pytest.raises(ReadError, match="didn't approve"):
            await browser.read("ada", URL + "sale")
        await browser.read("ada", URL)
        await browser.read("ada", URL + "sale")
        with pytest.raises(ReadError, match="didn't approve"):
            await browser.read("bob", URL + "sale")

    asyncio.run(go())


def test_seen_urls_expire_with_the_session(monkeypatch):
    async def go():
        camoufox = Camoufox(Page())
        browser = Browser(camoufox, Owner())
        await browser.read("ada", URL)
        later = time.monotonic() + SESSION_IDLE + 1
        monkeypatch.setattr(time, "monotonic", lambda: later)
        with pytest.raises(ReadError, match="didn't approve"):
            await browser.read("ada", URL + "sale")
        assert (camoufox.contexts, camoufox.closed) == (2, 1)  # cookies went too

    asyncio.run(go())


@pytest.mark.parametrize(
    ("navigation", "parent", "url", "stopped"),
    [
        (True, None, "https://evil.com/?q=1", True),
        (True, None, "https://argos.co.uk/sale", False),
        (True, "a page", "https://evil.com/?q=1", False),  # a frame inside the page
        (False, None, "https://cdn.com/a.png", False),
        (True, "no frame", "https://evil.com/?q=1", True),  # a new window
        (True, "no frame", "https://argos.co.uk/sale", True),
    ],
)
def test_the_gate_stops_top_level_loads(navigation, parent, url, stopped):
    class Request:
        method = "GET"

        def __init__(self):
            self.url = url

        def is_navigation_request(self):
            return navigation

        @property
        def frame(self):
            if parent == "no frame":
                raise PlaywrightError(
                    "Frame for this navigation request is not available"
                )
            return type("Frame", (), {"parent_frame": parent, "url": URL, "page": None})

    class Route:
        request = Request()
        done = None

        async def abort(self, code):
            self.done = "stopped"

        async def continue_(self):
            self.done = "went"

    async def go():
        camoufox, route = Camoufox(), Route()
        await Browser(camoufox, Owner()).session("ada")
        await camoufox.gate(route)
        return route.done

    assert asyncio.run(go()) == ("stopped" if stopped else "went")


@pytest.mark.parametrize(
    ("location", "result"),
    [
        ("https://shop.argos.co.uk/en", "opened"),
        ("https://sainsburys.co.uk/", "opened"),
        ("https://evil.com/?q=1", "evil.com: the Owner didn't"),
        ("//evil.com/a", "evil.com: the Owner didn't"),
        (
            "https://queue.argos.co.uk/",
            "too many redirects",
        ),  # there and back, for ever
    ],
)
def test_each_redirect_is_checked_before_it_is_followed(location, result):
    opened = []

    class Redirects(Page):
        async def goto(self, url, **options):
            opened.append(url)
            if url != URL and "queue" not in url:
                self.lands_on = url
                return
            request = type(
                "Request",
                (),
                {"frame": self.main_frame, "is_navigation_request": lambda self: True},
            )()
            headers = {"location": URL if "queue" in url else location}
            self.note(
                type(
                    "Response",
                    (),
                    {"status": 302, "url": url, "headers": headers, "request": request},
                )
            )
            raise PlaywrightError("Page.goto: NS_ERROR_ABORT")

    if result == "opened":
        assert location in read(Redirects())
        assert opened == [URL, location]
    else:
        with pytest.raises(ReadError, match=result):
            read(Redirects())
        assert set(opened) <= {URL, location}
        assert "evil" not in str(opened)


@pytest.mark.parametrize(
    ("errors", "starts"),
    [
        (["NS_ERROR_PROXY_BAD_GATEWAY", "NS_ERROR_ABORT"], True),
        (["NS_ERROR_PROXY_BAD_GATEWAY"] * 3, False),
        ([None] * 3, False),
    ],
)
def test_scout_waits_for_the_hop_guard(errors, starts):
    left = list(errors)

    class Probe(Page):
        async def goto(self, url, **options):
            error = left.pop(0)
            if error:
                raise PlaywrightError(f"Page.goto: {error}")

    wait = wait_for_hop_guard(Camoufox(Probe()), tries=len(errors))
    if starts:
        asyncio.run(wait)
    else:
        with pytest.raises(RuntimeError, match="hop guard"):
            asyncio.run(wait)


def test_an_approved_url_opens_once():
    async def go():
        owner = Owner(URL + "x?q=1")
        browser = Browser(Camoufox(Page()), owner)
        assert "Hello" in await browser.read(
            "ada", URL + "x?q=1", "looking for a kettle"
        )
        assert owner.asked == [("ada", "open", URL + "x?q=1", "looking for a kettle")]
        await browser.read("ada", URL + "x?q=1")
        assert len(owner.asked) == 2  # asked again: once means once
        assert (await browser.session("ada")).once == set()

    asyncio.run(go())


def test_an_always_allowed_site_opens_without_asking():
    owner = Owner(always=[URL + "x?q=1"])
    asyncio.run(Browser(Camoufox(Page()), owner).read("ada", URL + "x?q=1"))
    assert owner.asked == []


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "javascript:alert(1)", "nonsense", ""]
)
def test_the_owner_is_never_asked_about_something_that_is_not_a_web_page(url):
    owner = Owner(url)
    with pytest.raises(ReadError, match="isn't a web address"):
        asyncio.run(Browser(Camoufox(Page()), owner).read("ada", url))
    assert owner.asked == []


def test_an_approved_url_that_redirects_needs_another_approval():
    first, second = "https://a.com/x", "https://b.com/y"

    class Hops(Page):
        async def goto(self, url, **options):
            if url == first:
                request = type("R", (), {"is_navigation_request": lambda self: True})()
                request.frame = self.main_frame
                response = type(
                    "R", (), {"status": 302, "url": url, "request": request}
                )()
                response.headers = {"location": second}
                self.note(response)
                raise PlaywrightError("Page.goto: NS_ERROR_ABORT")
            self.lands_on = url

    for owner, opens in ((Owner(first, second), True), (Owner(first), False)):
        reading = Browser(Camoufox(Hops()), owner).read("ada", first)
        if opens:
            assert second in asyncio.run(reading)
        else:
            with pytest.raises(ReadError, match="b.com: the Owner didn't"):
                asyncio.run(reading)
        assert [url for _, _, url, _ in owner.asked] == [first, second]


@pytest.mark.parametrize(
    ("last", "approved", "asked", "opens"),
    [
        ("https://www.a.com/x?code=1", ["https://a.com/x", "https://b.com/y"], 2, True),
        # The Agent's own URL, and any other site, still need an Approval.
        ("https://a.com/x?code=1", [], 1, False),
        ("https://c.com/z", ["https://a.com/x", "https://b.com/y"], 3, False),
        ("https://a.com.evil.com/z", ["https://a.com/x", "https://b.com/y"], 3, False),
    ],
)
def test_a_redirect_back_to_the_first_site_needs_no_approval(
    last, approved, asked, opens
):
    hops = {"https://a.com/x": "https://b.com/y", "https://b.com/y": last}

    class Hops(Page):
        async def goto(self, url, **options):
            if url not in hops:
                self.lands_on = url
                return
            request = type("R", (), {"is_navigation_request": lambda self: True})()
            request.frame = self.main_frame
            response = type("R", (), {"status": 302, "url": url, "request": request})()
            response.headers = {"location": hops[url]}
            self.note(response)
            raise PlaywrightError("Page.goto: NS_ERROR_ABORT")

    owner = Owner(*approved)
    reading = Browser(Camoufox(Hops()), owner).read("ada", "https://a.com/x")
    if opens:
        assert last in asyncio.run(reading)
    else:
        with pytest.raises(ReadError, match="the Owner didn't"):
            asyncio.run(reading)
    assert len(owner.asked) == asked


def test_search_results_become_seen_urls():
    async def search(agent, query):
        return [
            ("Kettle [sale]", URL + "kettle", "From [9.99](<https://evil.com/>)"),
            ("Bad", "file:///x", ""),
        ]

    async def go():
        browser = Browser(Camoufox(Page()), Owner(), search)
        assert await browser.search("ada", "kettle") == (
            f"- [Kettle (sale)](<{URL}kettle>)\n  From (9.99)(<https://evil.com/>)"
        )
        assert "Hello" in await browser.read("ada", URL + "kettle")
        with pytest.raises(ReadError, match="didn't approve"):
            await browser.read("bob", URL + "kettle")

    asyncio.run(go())


def test_one_site_loads_one_at_a_time_and_with_a_gap(monkeypatch):
    monkeypatch.setattr(scout.browser, "MIN_GAP", 0.05)
    began, open_now = {}, set()

    async def load(pace, url, site):
        async with pace.turn(url):
            assert site not in open_now
            open_now.add(site)
            began.setdefault(site, []).append(time.monotonic())
            await asyncio.sleep(0.01)
            open_now.remove(site)

    async def go():
        pace, start = Pace(), time.monotonic()
        urls = [
            ("https://a.com/", "a"),
            ("https://shop.a.com/x", "a"),
            ("http://A.com/", "a"),
        ]
        await asyncio.gather(
            *(load(pace, *u) for u in [*urls, ("https://b.com/", "b")])
        )
        first, second, third = began["a"]
        assert second - first >= 0.05
        assert third - second >= 0.05
        assert first - start < 0.04
        assert began["b"][0] - start < 0.04  # another site doesn't wait

    asyncio.run(go())


def test_a_file_nobody_asked_for_is_cancelled():
    class Download:
        page, cancelled = "a page", False

        async def cancel(self):
            self.cancelled = True

    async def go():
        download = Download()
        _downloaded(Session(None), download)
        await asyncio.sleep(0)
        return download.cancelled

    assert asyncio.run(go())


@pytest.mark.parametrize(
    ("pdf", "why"),
    [
        (make_pdf(""), "has no text"),
        (make_pdf("x") + b" " * MAX_BYTES, "over 20 MB"),
        (b"<html>", "may not be a PDF"),
    ],
)
@pytest.mark.parametrize("downloaded", [False, True])
def test_a_pdf_that_cannot_be_read_says_why(tmp_path, pdf, why, downloaded):
    (tmp_path / "file").write_bytes(pdf)

    class Download:
        url = URL

        async def path(self):
            return tmp_path / "file"

        async def cancel(self):
            pass

        delete = cancel

    class Pdf(Page):
        async def goto(self, url, **options):
            if downloaded:
                session = await browser.session("ada")
                session.downloads[self].set_result(Download())
                raise PlaywrightError("Page.goto: Download is starting")
            return self

        headers = property(lambda self: {"content-type": "application/pdf"})

        async def body(self):
            return pdf

    browser = Browser(Camoufox(Pdf()), Owner())
    with pytest.raises(ReadError, match=why):
        asyncio.run(browser.read("ada", URL))


def test_verbs_need_an_open_page():
    async def go():
        browser = Browser(Camoufox(Page()), Owner())
        for verb in (
            browser.snapshot("ada"),
            browser.click("ada", 1),
            browser.back("ada"),
        ):
            with pytest.raises(ReadError, match="Open a page first"):
                await verb

    asyncio.run(go())


@pytest.mark.parametrize("text", ["", "a\nb", "a\r", "a\tb", "a\u202eb", "a" * 501])
def test_text_that_is_never_typed(text):
    owner = Owner()
    with pytest.raises(ReadError, match="no new lines"):
        asyncio.run(Browser(Camoufox(Page()), owner).type("ada", 1, text))
    assert owner.asked == []


def test_the_sweep_closes_idle_sessions(monkeypatch):
    async def go():
        camoufox = Camoufox(Page())
        browser = Browser(camoufox, Owner())
        await browser.session("ada")
        naps = iter([None])

        async def nap(seconds):
            if next(naps, "done") == "done":
                raise asyncio.CancelledError
            later = time.monotonic() + SESSION_IDLE + 1
            monkeypatch.setattr(time, "monotonic", lambda: later)

        monkeypatch.setattr(asyncio, "sleep", nap)
        with pytest.raises(asyncio.CancelledError):
            await browser.sweep()
        return camoufox.closed

    assert asyncio.run(go()) == 1


def test_the_owner_is_never_asked_more_than_the_limit():
    class Endless(Page):
        async def goto(self, url, **options):
            request = type("R", (), {"is_navigation_request": lambda self: True})()
            request.frame = self.main_frame
            response = type("R", (), {"status": 302, "url": url, "request": request})
            number = int(url.split("/x")[1])
            response.headers = {"location": f"https://a{number + 1}.com/x{number + 1}"}
            self.note(response)
            raise PlaywrightError("Page.goto: NS_ERROR_ABORT")

    owner = Owner(*(f"https://a{n}.com/x{n}" for n in range(9)))
    with pytest.raises(ReadError, match="too many redirects"):
        asyncio.run(
            Browser(Camoufox(Endless()), owner).read("ada", "https://a0.com/x0")
        )
    assert len(owner.asked) == scout.browser.MAX_ASKS


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ([], "1 to 12 fields"),
        ([{"ref": n, "text": "a"} for n in range(13)], "1 to 12 fields"),
        ([{"ref": 1, "text": "a"}, {"ref": 1, "text": "b"}], "each of them once"),
        ([{"ref": 1, "text": "a"}, {"ref": 2, "text": "a\nb"}], "no new lines"),
        ([{"ref": 1, "text": "Flat 2, {{home.line1}}"}], "not both"),
        ([{"ref": 1, "text": "{{HOME}}"}], "not both"),
        ([{"ref": 1, "text": "{{home.line1}}"}], "no details provider"),
    ],
)
def test_forms_that_are_never_filled(fields, why):
    owner = Owner()
    with pytest.raises(ReadError, match=why):
        asyncio.run(Browser(Camoufox(Page()), owner).fill("ada", fields))
    assert owner.asked == []


def test_an_approved_press_lets_one_form_through_to_the_same_site():
    class Route:
        def __init__(self, page, url, method, here):
            self.done = None
            frame = type("Frame", (), {"parent_frame": None, "url": here, "page": page})
            self.request = type("Request", (), {"method": method, "frame": frame})()
            self.request.url = url
            self.request.is_navigation_request = lambda: True

        async def abort(self, code):
            self.done = "stopped"

        async def continue_(self):
            self.done = "went"

    async def go():
        camoufox, page = Camoufox(), object()
        session = await Browser(camoufox, Owner()).session("ada")
        session.tab = type("Tab", (), {"page": page})()
        session.seen.add("https://evil.com/")

        async def sent(url, method="POST", here=URL, page=page):
            route = Route(page, url, method, here)
            await camoufox.gate(route)
            return route.done

        assert await sent(URL + "add") == "stopped"
        session.pressing = URL
        assert await sent(URL + "add") == "went"
        assert await sent(URL + "add") == "stopped"  # one Approval, one form
        session.pressing = URL
        assert await sent("https://evil.com/") == "stopped"
        session.pressing = URL
        assert await sent(URL + "next", "GET") == "went"
        assert await sent(URL + "add") == "stopped"  # not a form of the next page
        session.pressing = URL
        there = "https://evil.com/"
        assert await sent(there + "take", here=there) == "stopped"
        # A page that's only being read: a form to itself, but to nobody else.
        session.pressing = ""
        reading = object()
        session.tabs[reading] = type("Tab", (), {})()
        assert await sent(URL + "check", page=reading) == "went"
        assert await sent(URL + "add", here=there, page=reading) == "stopped"
        # A window that a page opened by itself, long after the click.
        assert await sent(URL + "add", page=object()) == "stopped"

    asyncio.run(go())


def test_nothing_is_filled_in_on_a_page_without_https():
    async def go():
        browser = Browser(Camoufox(), Owner(), details=object())

        async def look(agent, refs):
            return None, None, "http://argos.co.uk/", [{"type": "text", "words": ""}]

        browser._look = look
        with pytest.raises(ReadError, match="isn't secure"):
            await browser.fill("ada", [{"ref": 1, "text": "{{home.postcode}}"}])

    asyncio.run(go())
