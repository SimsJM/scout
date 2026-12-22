import asyncio
import http.server
import json
import ssl
import threading

import pytest

from scout.approvals import (
    ALWAYS,
    NO,
    ONCE,
    Approvals,
    Approver,
    Ask,
    Buttons,
    Sites,
    Telegram,
    message,
    one_line,
)

URL = "https://xn--rgos-5na.co.uk/x?q=1"
OPEN = Ask("ada", "open", URL, "I need the price")
TYPE = Ask("ada", "type", URL, "searching", "kettle")
OWNER = 7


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


def ask(channel, question=OPEN, seconds=0.2, sites=None):
    async def go():
        yes = await Approvals(sites or Sites("/nope"), {"ada": channel}, seconds).ask(
            question
        )
        await asyncio.sleep(0.02)  # let it update the message
        return yes

    return asyncio.run(go())


def test_open_once(tmp_path):
    sites, telegram = Sites(tmp_path / "s.json"), FakeTelegram("Open once")
    assert ask(telegram, sites=sites)
    assert not sites.allows("ada", URL)
    assert telegram.said("editMessageText")[0].endswith("Allowed once.")


def test_always_allow_this_site(tmp_path):
    sites = Sites(tmp_path / "s.json")
    assert ask(FakeTelegram("Always allow this site"), sites=sites)
    assert sites.allows("ada", URL)
    assert sites.allows("ada", "https://shop.xn--rgos-5na.co.uk/else")
    assert not sites.allows("bob", URL)
    assert not sites.allows("ada", "https://argos.co.uk/")
    assert not sites.allows("ada", "file:///x")
    assert sites.load() == {"ada": ["xn--rgos-5na.co.uk"]}
    assert sites.remove("ada", "xn--rgos-5na.co.uk")
    assert not sites.allows("ada", URL)
    assert not sites.remove("ada", "xn--rgos-5na.co.uk")


def test_deny():
    telegram = FakeTelegram("Deny")
    assert not ask(telegram)
    assert telegram.said("editMessageText")[0].endswith("Denied.")


def test_no_answer_is_a_no():
    telegram = FakeTelegram()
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
def test_a_tap_that_does_not_count(cheat):
    assert not ask(FakeTelegram("Open once", **cheat))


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


def test_a_url_too_long_to_show_is_refused():
    telegram = FakeTelegram("Open once")
    assert not ask(telegram, Ask("ada", "open", "https://evil.com/?" + "a" * 4_000))
    assert telegram.calls == []


def test_typing_shows_the_exact_text_and_can_never_be_always_allowed(tmp_path):
    telegram = FakeTelegram("Allow once")
    assert ask(telegram, Ask("ada", "type", URL, "", 'a "b"\u202e\nc'))
    [(_, body), *_] = telegram.calls
    assert r'Text: "a \"b\"\u202e\nc"' in body["text"]  # nothing invisible
    labels = [row[0]["text"] for row in body["reply_markup"]["inline_keyboard"]]
    assert labels == ["Allow once", "Deny"]

    class SaysAlways:
        async def ask(self, ask, seconds):
            return ALWAYS

    sites = Sites(tmp_path / "s.json")
    assert not ask(SaysAlways(), TYPE, sites=sites)
    assert sites.load() == {}


def test_an_agent_cannot_flood_the_owner():
    async def go():
        telegram = FakeTelegram()
        approvals = Approvals(Sites("/nope"), {"ada": telegram}, 0.1)
        assert (
            await asyncio.gather(*(approvals.ask(OPEN) for _ in range(20)))
            == [False] * 20
        )
        assert len(telegram.said("sendMessage")) == 1

    asyncio.run(go())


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
