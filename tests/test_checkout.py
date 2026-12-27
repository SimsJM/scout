import asyncio
import io
import urllib.error

import pytest

import scout.checkout
from scout.approvals import STOP
from scout.browser import Browser, ReadError
from scout.checkout import NOT_PAID, PAID, UNKNOWN, Checkout, Outcome
from scout.remote import Doors, main
from tests.test_browser import URL, Camoufox, Owner, Page

STATE = {"cookies": [], "origins": []}


def pay(monkeypatch, answer):
    sent = []

    def fetch(url, body, headers, timeout, ca):
        sent.append((url, body, headers))
        if isinstance(answer, Exception):
            raise answer
        return {"version": 1, "task": body["task"]} | answer

    monkeypatch.setattr(scout.checkout, "fetch_json", fetch)
    service = Checkout("https://q.example/checkout", "c" * 32, "", "wss://b:9444/t")
    return asyncio.run(service.pay("t1", "ada", URL + "pay", STATE, "shopping")), sent


def test_the_request_follows_the_spec(monkeypatch):
    outcome, [(url, body, headers)] = pay(monkeypatch, {"outcome": "paid"})
    assert outcome == Outcome(PAID)
    assert url == "https://q.example/checkout"
    assert headers == {"Authorization": "Bearer " + "c" * 32}
    assert body == {
        "version": 1,
        "task": "t1",
        "agent": "ada",
        "ws": "wss://b:9444/t",
        "engine": "firefox",
        "url": URL + "pay",
        "state": STATE,
        "card": "shopping",
    }


def status(code):
    body = io.BytesIO(b'{"error": "no such card"}')
    return urllib.error.HTTPError("u", code, "x", {}, body)


@pytest.mark.parametrize(
    ("answer", "what"),
    [
        ({"outcome": "not paid", "why": "not approved"}, NOT_PAID),
        ({"outcome": "handover", "why": "3-D Secure"}, UNKNOWN),
        (status(400), NOT_PAID),
        (status(403), NOT_PAID),
        (status(423), NOT_PAID),
        (urllib.error.URLError(ConnectionRefusedError()), NOT_PAID),
        # Anything else may have paid.
        (status(500), UNKNOWN),
        (status(302), UNKNOWN),
        (urllib.error.URLError(ConnectionResetError()), UNKNOWN),
        (TimeoutError(), UNKNOWN),
        (ValueError("not JSON"), UNKNOWN),
        ({"outcome": "Paid"}, UNKNOWN),
        ({}, UNKNOWN),
        ({"outcome": "not paid", "task": "another"}, UNKNOWN),
        ({"outcome": "not paid", "version": 2}, UNKNOWN),
    ],
)
def test_only_a_clear_answer_means_nothing_was_paid(monkeypatch, answer, what):
    assert pay(monkeypatch, answer)[0].what == what


class Remote(Camoufox):
    connected = True

    def is_connected(self):
        return self.connected

    async def close(self):
        self.connected = False


class Service:
    def __init__(self, *outcomes):
        self.outcomes, self.paid = list(outcomes), []
        self.answer = asyncio.Event()
        self.answer.set()

    async def pay(self, task, agent, url, state, card):
        assert not self.camoufox.connected, "Scout is still in the browser"
        self.paid.append((task, agent, url, card))
        await self.answer.wait()
        return self.outcomes.pop(0)


async def at_the_till(service, url=URL):
    """A browser with a payment page open."""

    async def connect():
        service.camoufox = Remote(Page(lands_on=url))
        return service.camoufox

    browser = Browser(None, Owner(), connect=connect, checkout=service)

    async def arrive(url=url):
        session = await browser.session("ada")
        session.context.storage_state = state
        session.tab = type("Tab", (), {"page": Page(lands_on=url)})()

    async def state():
        return STATE

    await arrive()
    return browser, arrive


def test_a_paid_checkout_can_be_followed_by_another():
    async def go():
        service = Service(Outcome(PAID), Outcome(NOT_PAID, "not approved"))
        browser, arrive = await at_the_till(service)
        assert "Paid at argos.co.uk" in await browser.checkout("ada", "shopping")
        with pytest.raises(ReadError, match="payment page first"):  # the basket went
            await browser.checkout("ada", "shopping")
        await arrive()
        answer = await browser.checkout("ada", "shopping")
        assert "nothing was charged" in answer
        assert "(not approved)" in answer
        assert STOP in answer
        first, second = service.paid
        assert first[1:] == ("ada", URL, "shopping")
        assert first[0] != second[0]

    asyncio.run(go())


def test_a_checkout_in_doubt_cannot_be_tried_again():
    async def go():
        service = Service(Outcome(UNKNOWN, "no confirmation"), Outcome(PAID))
        browser, arrive = await at_the_till(service)
        assert "Don't try again" in await browser.checkout("ada", "shopping")
        for url in (URL, "https://pay.argos.co.uk/"):
            await arrive(url)
            with pytest.raises(ReadError, match="may have gone through"):
                await browser.checkout("ada", "shopping")
        assert len(service.paid) == 1

    asyncio.run(go())


def test_an_agent_that_hangs_up_does_not_stop_the_payment():
    async def go():
        service = Service(Outcome(UNKNOWN))
        service.answer.clear()
        browser, _ = await at_the_till(service)
        call = asyncio.create_task(browser.checkout("ada", "shopping"))
        while not service.paid:
            await asyncio.sleep(0)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        for agent in ("ada", "bob"):  # nobody gets a browser until it's over
            with pytest.raises(ReadError, match="being used for a checkout"):
                await browser.read(agent, URL)
        service.answer.set()
        await browser._paying
        assert service.outcomes == []
        await browser.session("ada")

    asyncio.run(go())


def test_a_page_without_https_is_never_paid():
    async def go():
        service = Service()
        browser, _ = await at_the_till(service, "http://argos.co.uk/pay")
        with pytest.raises(ReadError, match="isn't secure"):
            await browser.checkout("ada", "shopping")
        assert service.paid == []

    asyncio.run(go())


def test_a_card_number_goes_nowhere():
    async def go():
        service = Service()
        browser, _ = await at_the_till(service)
        with pytest.raises(ReadError, match="never its number"):
            await browser.checkout("ada", "4242 4242 4242 4242")
        assert service.paid == []

    asyncio.run(go())


def test_a_browser_that_cannot_be_reached_never_shows_its_address():
    async def connect():
        raise scout.browser.PlaywrightError("WebSocket error: wss://b:9443/secret")

    with pytest.raises(ReadError, match="isn't ready") as e:
        asyncio.run(Browser(None, Owner(), connect=connect).read("ada", URL))
    assert "secret" not in str(e.value)


def test_the_till_gets_the_browser_alone():
    async def go():
        said = []

        async def inner(reader, writer):
            said.append(await reader.read(100))
            writer.write(b"hello")
            await reader.read()
            writer.close()

        async def let_go():
            said.append("guard off")

        browser = await asyncio.start_server(inner, "127.0.0.1", 0)
        doors = Doors(browser.sockets[0].getsockname()[1], "/token", let_go)
        front = await asyncio.start_server(doors.scout, "127.0.0.1", 0)
        back = await asyncio.start_server(doors.till, "127.0.0.1", 0)

        async def call(door, words):
            port = door.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(words)
            return reader, writer

        async def heard(reader):
            try:
                return await asyncio.wait_for(reader.read(100), 5)
            except ConnectionError:
                return b""

        async with browser, front, back:
            scout_reader, _ = await call(front, b"scout")
            assert await heard(scout_reader) == b"hello"
            for wrong in (b"GET /wrong HTTP/1.1\r\n\r\n", b"\r\n\r\n"):
                assert await heard((await call(back, wrong))[0]) == b""
            assert not doors.finished.is_set()

            knock = b"GET /token HTTP/1.1\r\n\r\n"
            till_reader, till = await call(back, knock)
            assert await heard(till_reader) == b"hello"
            assert await heard(scout_reader) == b""  # cut off
            assert said == [b"scout", "guard off", knock]
            for door, words in ((front, b"scout"), (back, knock)):
                assert await heard((await call(door, words))[0]) == b""

            assert not doors.finished.is_set()
            till.close()
            await asyncio.wait_for(doors.finished.wait(), 5)

    asyncio.run(go())


@pytest.mark.parametrize(
    ("args", "token"),
    [([], "t" * 32), (["a", "b"], ""), (["a", "b"], "t" * 31), (["a", "b"], "/" * 32)],
)
def test_the_browser_needs_a_certificate_and_a_token(monkeypatch, capsys, args, token):
    monkeypatch.setenv("SCOUT_BROWSER_TOKEN", token)
    assert main(args) == 2
    assert "Usage" in capsys.readouterr().err
