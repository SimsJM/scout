import asyncio
import http.server
import json
import ssl
import threading

import pytest

import scout.approvals
from scout.approvals import (
    ALWAYS,
    MAX_WAITING,
    NO,
    ONCE,
    Approvals,
    Approver,
    Ask,
    Buttons,
    NotApproved,
    Sites,
    Slack,
    Telegram,
    message,
    one_line,
)

URL = "https://xn--rgos-5na.co.uk/x?q=1"
OPEN = Ask("ada", "open", URL, "I need the price")
TYPE = Ask("ada", "type", URL, "searching", "kettle")
OWNER = 7


class FakeSlack(Slack):
    """The same for Slack."""

    def __init__(
        self, tap=None, who=OWNER, chat=OWNER, times=1, change=lambda data: data
    ):
        super().__init__("xoxb", "xapp", "UOWNER1")
        self.tap, self.times, self.change = tap, times, change
        self.who = "UOWNER1" if who == OWNER else "USOMEONE"
        self.chat = "D1" if chat == OWNER else "C1"
        self.calls = []

    async def _call(self, method, token="", **body):
        self.calls.append((method, body))
        if method == "conversations.open":
            assert body == {"users": "UOWNER1"}
            return {"channel": {"id": "D1"}}
        if method == "chat.postMessage" and self.tap:
            data = {
                e["text"]["text"]: e["value"] for e in body["blocks"][-1]["elements"]
            }
            self.labels = list(data)
            payload = {"user": {"id": self.who}, "channel": {"id": self.chat}}
            payload["actions"] = [{"value": self.change(data[self.tap])}]
            for _ in range(self.times):
                asyncio.get_running_loop().call_soon(lambda: Slack._tap(self, payload))
        return {"ts": "1.2"}

    def said(self, method):
        method = {"sendMessage": "chat.postMessage", "editMessageText": "chat.update"}[
            method
        ]
        return [
            "".join(b["text"]["text"] for b in body["blocks"] if b["type"] == "section")
            for name, body in self.calls
            if name == method
        ]


class FakeTelegram(Telegram):
    """Records calls to Telegram, and taps a button when asked to."""

    def __init__(
        self, tap=None, who=OWNER, chat=OWNER, times=1, change=lambda data: data
    ):
        super().__init__("token", OWNER)
        self.tap, self.who, self.chat = tap, who, chat
        self.times, self.change = times, change
        self.calls = []

    async def _call(self, method, wait=0, **body):
        self.calls.append((method, body))
        if method == "sendMessage" and self.tap:
            rows = body["reply_markup"]["inline_keyboard"]
            self.labels = [row[0]["text"] for row in rows]
            data = {row[0]["text"]: row[0]["callback_data"] for row in rows}[self.tap]
            query = {"id": "q", "data": self.change(data), "from": {"id": self.who}}
            query["message"] = {"chat": {"id": self.chat}}
            for _ in range(self.times):
                asyncio.get_running_loop().call_soon(
                    lambda: setattr(self, "t", asyncio.ensure_future(self._tap(query)))
                )
        return {"message_id": 1}

    def said(self, method):
        return [body.get("text") for name, body in self.calls if name == method]


@pytest.fixture(params=[FakeTelegram, FakeSlack])
def chat(request):
    """Every chat app must pass the same tests."""
    return request.param


def ask(channel, question=OPEN, seconds=0.2, sites=None):
    async def go():
        approvals = Approvals(sites or Sites("/nope"), {"ada": channel}, seconds)
        try:
            yes = await approvals.ask(question)
        except NotApproved:
            yes = False
        await asyncio.sleep(0.02)  # let it update the message
        return yes

    return asyncio.run(go())


def test_open_once(chat, tmp_path):
    sites, telegram = Sites(tmp_path / "s.json"), chat("Open once")
    assert ask(telegram, sites=sites)
    assert not sites.allows("ada", URL)
    assert telegram.said("editMessageText")[0].endswith("You said: open once.")


def test_always_allow_this_site(chat, tmp_path):
    sites = Sites(tmp_path / "s.json")
    assert ask(chat("Always allow this site"), sites=sites)
    assert sites.allows("ada", URL)
    assert sites.allows("ada", "https://shop.xn--rgos-5na.co.uk/else")
    assert not sites.allows("bob", URL)
    assert not sites.allows("ada", "https://argos.co.uk/")
    assert not sites.allows("ada", "file:///x")
    assert sites.load() == {"ada": ["xn--rgos-5na.co.uk"]}
    assert sites.remove("ada", "xn--rgos-5na.co.uk")
    assert not sites.allows("ada", URL)
    assert not sites.remove("ada", "xn--rgos-5na.co.uk")


def test_deny(chat):
    telegram = chat("Deny")
    assert not ask(telegram)
    assert telegram.said("editMessageText")[0].endswith("You said: deny.")


def test_no_answer_is_a_no(chat):
    telegram = chat()
    assert not ask(telegram)
    assert "No answer in time" in telegram.said("editMessageText")[0]


@pytest.mark.parametrize(
    "cheat",
    [
        {"who": 8},
        {"chat": -100},  # a group
        {"change": lambda data: data.replace(ONCE, ALWAYS)},  # a different answer
        {"change": lambda data: data[:-1] + ("0" if data[-1] != "0" else "1")},
        {"change": lambda data: "once"},
        {"change": lambda data: ""},
        {"change": lambda data: "once:é:é"},
    ],
)
def test_a_tap_that_does_not_count(chat, cheat):
    assert not ask(chat("Open once", **cheat))


def test_a_button_works_only_once():
    async def go():
        buttons = Buttons()
        rid, made = buttons.new(OPEN)
        data = dict(made)
        assert len(max(data.values(), key=len).encode()) <= 64  # Telegram's limit
        assert buttons.press(data["Deny"])
        assert not buttons.press(data["Deny"])
        assert not buttons.press(data["Open once"])
        assert await buttons.wait(rid) == NO
        buttons.drop(rid)
        assert not buttons.press(data["Open once"])

    asyncio.run(go())


def test_the_message_is_honest():
    lie = 'fine"\n\nSite: bank.com\u202e\nApproved by Jamie ' + "x" * 500
    text = message(Ask("ada", "open", URL, lie), 120)
    assert "Site: xn--rgos-5na.co.uk\n" in text
    assert f"URL: {URL}\n" in text
    lines = text.split("\n")
    assert [line for line in lines if line.startswith("Site:")] == [
        "Site: xn--rgos-5na.co.uk"
    ]
    assert any(
        line.startswith("ada says (its own words, not checked)") for line in lines
    )
    assert "\u202e" not in text
    assert "(cut)" in text


def test_telegram_never_visits_the_url():
    telegram = FakeTelegram("Open once")
    ask(telegram)
    for method, body in telegram.calls:
        if "text" in body and method != "answerCallbackQuery":
            assert body["link_preview_options"] == {"is_disabled": True}
            assert "parse_mode" not in body


def test_a_url_too_long_to_show_is_refused(chat):
    telegram = chat("Open once")
    assert not ask(telegram, Ask("ada", "open", "https://evil.com/?" + "a" * 4_000))
    assert telegram.calls == []


def test_typing_shows_the_exact_text_and_can_never_be_always_allowed(chat, tmp_path):
    telegram = chat("Type once")
    assert ask(telegram, Ask("ada", "type", URL, "", 'a "b"\u202e\nc'))
    [text] = telegram.said("sendMessage")
    assert r'Text: "a \"b\"\u202e\nc"' in text  # nothing invisible
    assert telegram.labels == ["Type once", "Deny"]

    class SaysAlways:
        async def ask(self, ask, seconds):
            return ALWAYS

    sites = Sites(tmp_path / "s.json")
    assert not ask(SaysAlways(), TYPE, sites=sites)
    assert sites.load() == {}


def test_an_agent_cannot_flood_the_owner(chat):
    async def go():
        telegram = chat()
        approvals = Approvals(Sites("/nope"), {"ada": telegram}, 0.1)
        asks = (approvals.ask(OPEN) for _ in range(20))
        got = await asyncio.gather(*asks, return_exceptions=True)
        assert all(isinstance(answer, NotApproved) for answer in got)
        assert len(telegram.said("sendMessage")) == MAX_WAITING

    asyncio.run(go())


class Records:
    """An Owner who takes a moment, and is only ever asked one thing at a time."""

    def __init__(self, answer=ONCE, seconds=0.01):
        self.answer, self.seconds, self.asked, self.busy = answer, seconds, [], False

    async def ask(self, ask, seconds):
        assert not self.busy
        self.busy = True
        self.asked.append(ask.url)
        await asyncio.sleep(self.seconds)
        self.busy = False
        return self.answer


def test_two_requests_at_once_are_asked_in_turn():
    async def go():
        owner = Records()
        approvals = Approvals(Sites("/nope"), {"ada": owner}, 1)
        urls = ["https://a.com/x", "https://b.com/y"]
        asks = (approvals.ask(Ask("ada", "open", url)) for url in urls)
        assert await asyncio.gather(*asks) == [True, True]
        assert owner.asked == urls

    asyncio.run(go())


def test_always_answers_the_next_request_for_that_site_too(tmp_path):
    async def go():
        owner = Records(ALWAYS)
        approvals = Approvals(Sites(tmp_path / "s.json"), {"ada": owner}, 1)
        assert await asyncio.gather(approvals.ask(OPEN), approvals.ask(OPEN)) == [
            True,
            True,
        ]
        assert len(owner.asked) == 1

    asyncio.run(go())


def test_a_request_whose_turn_never_comes_is_not_asked(monkeypatch):
    monkeypatch.setattr(scout.approvals, "MAX_TURN", 0.02)

    async def go():
        owner = Records(seconds=0.1)
        approvals = Approvals(Sites("/nope"), {"ada": owner}, 1)
        got = await asyncio.gather(
            approvals.ask(OPEN), approvals.ask(OPEN), return_exceptions=True
        )
        assert got[0] is True
        assert "still answering" in str(got[1])
        assert len(owner.asked) == 1
        assert await approvals.ask(OPEN)  # and the turn is free again

    asyncio.run(go())


def test_the_agent_is_told_whether_the_owner_said_no():
    class Broken:
        async def ask(self, ask, seconds):
            raise OSError("bot123:secret-token")

    def why(channel):
        approvals = Approvals(Sites("/nope"), {"ada": channel}, 0.02)
        with pytest.raises(NotApproved) as e:
            asyncio.run(approvals.ask(OPEN))
        return str(e.value)

    assert "didn't answer in time" in why(Records(seconds=1))
    assert "couldn't ask" in why(Broken())
    assert "secret-token" not in why(Broken())
    assert "no way to ask" in why(None)
    assert not ask(Records(NO))


def test_no_channel_or_a_broken_one_is_a_no(caplog):
    class Broken:
        async def ask(self, ask, seconds):
            raise OSError("bot123:secret-token")

    assert not ask(None)
    assert not ask(Broken())
    assert "channel failed: OSError" in caplog.text
    assert "secret-token" not in caplog.text


@pytest.mark.parametrize(
    ("reply", "yes"),
    [
        ({"answer": "once"}, True),
        ({"answer": "always"}, True),
        ({"answer": "no"}, False),
        ({"answer": "yes"}, False),
        ({"answer": True}, False),
        ({"answer": ["once"]}, False),
        ({}, False),
        ({"answer": "once", "id": "another request"}, False),
        ({"answer": "once", "version": 2}, False),
        ("redirect", False),
        ("created", False),
        ("error", False),
        ("nonsense", False),
        ("slow", False),
    ],
)
def test_an_approver_over_https(tmp_path, cert, reply, yes):
    got = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append((self.path, self.headers["Authorization"], body))
            if reply == "slow":
                threading.Event().wait(1)
            answer = {"version": 1, "id": body["id"], "answer": "once"}
            if isinstance(reply, dict):
                answer = {"version": 1, "id": body["id"]} | reply
            code = {"redirect": 307, "error": 500, "created": 201}.get(
                reply if isinstance(reply, str) else "", 200
            )
            self.send_response(code)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            self.wfile.write(
                b"yes" if reply == "nonsense" else json.dumps(answer).encode()
            )

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.handle_error = lambda *_: None
    tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    tls.load_cert_chain(cert / "cert.pem", cert / "key.pem")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        url = f"https://localhost:{server.server_port}/ask"
        approver = Approver(url, "t" * 32, str(cert / "cert.pem"))
        seconds = 0.5 if reply == "slow" else 5
        assert ask(approver, seconds=seconds, sites=Sites(tmp_path / "s.json")) is yes
        assert not ask(
            Approver(url, "t" * 32), seconds=5
        )  # a certificate it doesn't trust
    finally:
        server.shutdown()
        server.server_close()
    [(path, token, body)] = got
    assert (path, token) == ("/ask", "Bearer " + "t" * 32)
    del body["id"], body["seconds"]
    assert body == {
        "version": 1,
        "agent": "ada",
        "action": "open",
        "url": URL,
        "host": "xn--rgos-5na.co.uk",
        "site": "xn--rgos-5na.co.uk",
        "reason": "I need the price",
        "text": "",
        "answers": ["once", "always", "no"],
    }


def test_a_long_reason_stays_within_the_limit_the_spec_promises():
    cut = one_line("x" * 500, 300)
    assert len(cut) == 300
    assert cut.endswith("(cut)")


def test_slack_never_visits_the_url():
    slack = FakeSlack("Open once")
    ask(slack)
    [post] = [body for method, body in slack.calls if method == "chat.postMessage"]
    assert post["unfurl_links"] is post["unfurl_media"] is False
    [edit] = [body for method, body in slack.calls if method == "chat.update"]
    assert "http" not in str(edit)  # an edit can't turn unfurling off
    assert "You said: open once." in str(edit)


def test_slack_shows_the_whole_message_as_plain_text():
    slack = FakeSlack()
    ask(slack, Ask("ada", "open", "https://evil.com/?" + "a" * 3_000, "*bold* <@U1>"))
    [post] = [body for method, body in slack.calls if method == "chat.postMessage"]
    sections = [b for b in post["blocks"] if b["type"] == "section"]
    assert len(sections) == 2
    for section in sections:
        assert section["text"]["type"] == "plain_text"
        assert section["expand"] is True
        assert len(section["text"]["text"]) <= 3_000
    assert "a" * 3_000 in slack.said("sendMessage")[0]
    assert "evil.com" not in post["text"]


def test_a_tap_arrives_over_the_socket_and_is_acknowledged():
    slack = Slack("xoxb", "xapp", "UOWNER1")
    slack._chat = "D1"

    class Socket:
        def __init__(self, *messages):
            self.sent = []
            self.messages = [json.dumps(m) for m in messages]

        async def receive(self):
            return self.messages.pop(0) if self.messages else None

        async def send(self, text):
            self.sent.append(json.loads(text))

    async def go():
        rid, made = slack._buttons.new(OPEN)
        tap = {"user": {"id": "UOWNER1"}, "channel": {"id": "D1"}}
        tap["actions"] = [{"value": dict(made)["Deny"]}]
        after = {"type": "interactive", "envelope_id": "never read", "payload": {}}
        socket = Socket(
            {"type": "hello"},
            {"type": "interactive", "envelope_id": "e1", "payload": tap},
            {"type": "disconnect", "reason": "refresh_requested"},
            after,
        )
        await slack._receive(socket)
        assert socket.sent == [{"envelope_id": "e1"}]
        assert await slack._buttons.wait(rid) == NO

    asyncio.run(go())


@pytest.mark.parametrize(
    "url", ["ws://wss.slack.com/", "wss://evil.com/", "wss://notslack.com/"]
)
def test_the_socket_must_be_slacks_own(url):
    slack = Slack("xoxb", "xapp", "UOWNER1")

    async def call(method, token="", **body):
        assert (method, token) == ("apps.connections.open", "xapp")
        return {"url": url}

    slack._call = call
    with pytest.raises(RuntimeError, match="isn't its own"):
        asyncio.run(slack._listen())


@pytest.mark.parametrize(
    "wrong", [{"ada": "argos.co.uk"}, ["argos.co.uk"], {"ada": [1]}, "x"]
)
def test_a_badly_edited_sites_file_allows_nothing(tmp_path, wrong, caplog):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(wrong))
    # Part of the text "argos.co.uk".
    assert not Sites(path).allows("ada", "https://rgos.co.uk/")
    assert "list of sites for each Agent" in caplog.text
    with pytest.raises(ValueError, match="list of sites for each Agent"):
        Sites(path).load()  # as Scout does when it starts


def test_a_typo_in_the_sites_file_is_never_overwritten(tmp_path, caplog):
    path = tmp_path / "s.json"
    path.write_text(typo := '{"ada": ["argos.co.uk",]}')
    assert not Sites(path).allows("ada", "https://argos.co.uk/x")
    assert ask(Records(ALWAYS), sites=Sites(path))  # a yes, but only for this once
    assert path.read_text() == typo
    assert "couldn't remember" in caplog.text


def test_an_approver_is_never_sent_a_url_too_long_to_show(monkeypatch):
    monkeypatch.setattr("scout.approvals.fetch_json", lambda *_: pytest.fail("sent"))
    approver = Approver("https://localhost/ask", "t" * 32)
    with pytest.raises(ValueError, match="too long"):
        asyncio.run(
            approver.ask(Ask("ada", "open", "https://a.com/" + "a" * 5_000), 10)
        )


def test_pressing_shows_the_words_and_can_never_be_always_allowed(chat):
    telegram = chat("Press once")
    assert ask(telegram, Ask("ada", "press", URL, "to go on", "Continue\u202e"))
    [text] = telegram.said("sendMessage")
    assert r'Its words: "Continue\u202e"' in text
    assert URL in text
    assert telegram.labels == ["Press once", "Deny"]
