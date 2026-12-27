"""Approvals: asking the Owner, somewhere the Agent can't answer. Anything but a clear yes is a no."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from scout import websocket
from scout.fetch import fetch_json
from scout.homepage import site_of

log = logging.getLogger("scout.approvals")

ONCE, ALWAYS, NO = "once", "always", "no"
MAX_REASON = 300
MAX_WAITING = 3  # requests from one Agent, so it can't flood the Owner
MAX_TURN = 45  # seconds a request waits while the Owner answers another
STOP = (
    "Stop there: don't ask again, or look for a copy somewhere else. "
    "Tell the Owner what you couldn't do."
)
MAX_MESSAGE = 4_000  # Telegram's limit is 4,096


class NotApproved(Exception):
    """Nobody said yes, and the Owner didn't say no either. The message is safe to show the Agent."""


@dataclass(frozen=True)
class Ask:
    agent: str
    action: str  # "open", "type" or "press"
    url: str  # as the browser writes it, so the host is in punycode
    reason: str = ""  # the Agent's own words
    text: str = ""  # what it wants to type, or the words on what it wants to press

    @property
    def answers(self) -> list[str]:
        """What the Owner can choose. A site can be always allowed for opening, and nothing else."""
        return (
            [ONCE, ALWAYS, NO]
            if self.action == "open" and site_of(self.url)
            else [ONCE, NO]
        )


class Sites:
    """The sites the Owner always allows, per Agent, in a JSON file the Owner can edit."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict[str, list[str]]:
        try:
            sites = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        # Text in place of a list would allow every site whose name is part of it.
        if not isinstance(sites, dict) or not all(
            isinstance(allowed, list) and all(isinstance(site, str) for site in allowed)
            for allowed in sites.values()
        ):
            raise ValueError(f"{self.path} must have a list of sites for each Agent")
        return sites

    def allows(self, agent: str, url: str) -> bool:
        # Read each time, so removing a site works at once.
        site = site_of(url)
        try:
            return site is not None and site in self.load().get(agent, [])
        except (OSError, ValueError) as e:  # a slip in the Owner's editing
            log.warning("can't read %s, so no site is always allowed: %s", self.path, e)
            return False

    def add(self, agent: str, url: str) -> None:
        sites = self.load()
        sites[agent] = sorted({*sites.get(agent, []), site_of(url)})
        self._save(sites)

    def remove(self, agent: str, site: str) -> bool:
        sites = self.load()
        if site not in sites.get(agent, []):
            return False
        sites[agent].remove(site)
        self._save(sites)
        return True

    def _save(self, sites) -> None:
        new = self.path.with_suffix(".new")  # so a crash can't leave half a file
        new.write_text(json.dumps(sites, indent=2) + "\n", encoding="utf-8")
        os.replace(new, self.path)


BUSY = "the Owner is still answering your other requests. Wait for those, then try this again."


class Approvals:
    def __init__(self, sites: Sites, channels: dict, seconds: int):
        self.sites, self.channels, self.seconds = sites, channels, seconds
        self._waiting = Counter()
        self._turns = defaultdict(asyncio.Lock)

    async def ask(self, ask: Ask) -> bool:
        """True if the Owner says yes, False if they say no. NotApproved if there's no answer."""
        channel = self.channels.get(ask.agent)
        if channel is None:
            self._log(ask, "no channel")
            raise NotApproved(
                "it needs the Owner's Approval, and Scout has no way to ask for one. Tell the Owner."
            )
        if self._waiting[ask.agent] >= MAX_WAITING:
            self._log(ask, "too many waiting")
            raise NotApproved(BUSY)
        turn = self._turns[ask.agent]  # one at a time
        self._waiting[ask.agent] += 1
        try:
            try:
                async with asyncio.timeout(MAX_TURN):
                    await turn.acquire()
            except TimeoutError as e:
                self._log(ask, "waited too long for its turn")
                raise NotApproved(BUSY) from e
            try:
                # The Owner may have just allowed the whole site, for the request before.
                if ask.action == "open" and self.sites.allows(ask.agent, ask.url):
                    return self._log(ask, ALWAYS, True)
                return await self._answer(ask, channel)
            finally:
                turn.release()
        finally:
            self._waiting[ask.agent] -= 1

    async def _answer(self, ask: Ask, channel) -> bool:
        try:
            async with asyncio.timeout(self.seconds):
                answer = await channel.ask(ask, self.seconds)
        except TimeoutError as e:
            self._log(ask, "no answer")
            raise NotApproved(
                f"the Owner didn't answer in time, which counts as no. {STOP}"
            ) from e
        except Exception as e:  # noqa: BLE001 - a channel that fails is a no
            self._log(ask, f"channel failed: {type(e).__name__}")
            raise NotApproved(
                "it needs the Owner's Approval, and Scout couldn't ask for it. Tell the Owner."
            ) from None
        if answer not in ask.answers or answer == NO:
            return self._log(ask, "denied")
        if answer == ALWAYS:
            try:
                self.sites.add(ask.agent, ask.url)
            except (OSError, ValueError) as e:  # still a yes, for this once
                log.warning("couldn't remember to always allow this site: %s", e)
        return self._log(ask, answer, True)

    def _log(self, ask: Ask, outcome: str, yes: bool = False) -> bool:
        log.warning(
            "approval agent=%s action=%s outcome=%s url=%s",
            *(ask.agent, ask.action, outcome, ask.url),
        )
        return yes


def one_line(text: str, limit: int) -> str:
    """Printable text on one line, so an Agent can't fake parts of the message around it."""
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= limit else text[: limit - 7] + "… (cut)"


def _visible(text: str) -> str:
    """Exact text in quotes, with anything invisible written as an escape such as \\u202e."""
    quoted = json.dumps(text, ensure_ascii=False)
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in quoted)


def message(ask: Ask, seconds: int) -> str:
    """What the Owner reads. The Agent's words are always labelled as its own."""
    host = urlsplit(ask.url).hostname
    if ask.action == "open":
        parts = [f"{ask.agent} wants to open a page it wasn't shown.", f"Site: {host}"]
        parts.append(f"URL: {ask.url}")
        if ALWAYS in ask.answers:
            parts.append(
                f"Always allowing {site_of(ask.url)} means it may be sent anything {ask.agent} knows."
            )
    elif ask.action == "press":
        parts = [
            f"{ask.agent} wants to press something that may submit or confirm. Scout can't undo it."
        ]
        parts += [f"Page: {ask.url}", f"Its words: {_visible(ask.text)}"]
    else:
        parts = [f"{ask.agent} wants to type on a page. The site can read it at once."]
        parts += [f"Site: {host}", f"Text: {_visible(ask.text)}"]
    reason = one_line(ask.reason, MAX_REASON) or "nothing"
    parts.append(f'{ask.agent} says (its own words, not checked): "{reason}"')
    parts.append(f"No answer in {seconds} seconds counts as no.")
    text = "\n\n".join(parts)
    if len(text) > MAX_MESSAGE:
        raise ValueError("too long to show the Owner in full")
    return text


def label(ask: Ask, answer: str) -> str:
    """What a button says: the verb is what the Agent gets to do."""
    once = {"open": "Open once", "type": "Type once", "press": "Press once"}[ask.action]
    return {ONCE: once, ALWAYS: "Always allow this site", NO: "Deny"}[answer]


class Buttons:
    """Requests waiting for a tap. Each button carries a one-use ID, signed with the answer."""

    def __init__(self):
        self._key = secrets.token_bytes(32)
        self._waiting: dict[str, asyncio.Future] = {}

    def new(self, ask: Ask) -> tuple[str, list[tuple[str, str]]]:
        """A request ID, and (label, data) for each button."""
        rid = secrets.token_urlsafe(9)
        self._waiting[rid] = asyncio.get_running_loop().create_future()
        return rid, [
            (label(ask, a), f"{a}:{rid}:{self._sign(a, rid)}") for a in ask.answers
        ]

    async def wait(self, rid: str) -> str:
        return await self._waiting[rid]

    def drop(self, rid: str) -> None:
        self._waiting.pop(rid, None)

    def press(self, data: str) -> bool:
        """Record a tap. False if it's forged, used or no longer waiting."""
        answer, _, rest = data.partition(":")
        rid, _, mac = rest.partition(":")
        future = self._waiting.get(rid)
        if not future or future.done():
            return False
        if not hmac.compare_digest(mac.encode(), self._sign(answer, rid).encode()):
            return False
        future.set_result(answer)
        return True

    def _sign(self, answer: str, rid: str) -> str:
        return hmac.new(
            self._key, f"{answer}:{rid}".encode(), hashlib.sha256
        ).hexdigest()[:20]


class Chat:
    """A chat app with a bot of Scout's own. Only the Owner's account, in its chat with the bot, counts."""

    name = ""

    def __init__(self):
        self._buttons = Buttons()

    async def ask(self, ask: Ask, seconds: int) -> str:
        text = message(ask, seconds)
        rid, buttons = self._buttons.new(ask)
        outcome, sent = "No answer in time, so the answer was no.", None
        try:
            sent = await self._send(text, buttons)
            answer = await self._buttons.wait(rid)
            outcome = f"You said: {label(ask, answer).lower()}."
            return answer
        finally:
            self._buttons.drop(rid)
            if sent:  # in the background: the answer stands even if this fails
                self._later = asyncio.create_task(self._close(sent, text, outcome))

    async def _close(self, sent, text, outcome) -> None:
        try:
            await self._edit(sent, text, outcome)
        except Exception as e:  # noqa: BLE001 - only tidying up
            log.info("couldn't update the message: %s", type(e).__name__)

    async def listen(self) -> None:
        """Wait for taps, for as long as Scout runs. Outbound only, so no port opens."""
        while True:
            try:
                await self._listen()
            except Exception as e:  # noqa: BLE001 - keep listening whatever happens
                log.warning("%s isn't answering: %s", self.name, type(e).__name__)
                await asyncio.sleep(5)


class Telegram(Chat):
    name = "Telegram"

    def __init__(self, token: str, owner: int):
        super().__init__()
        self._token, self._owner, self._offset = token, owner, 0

    async def _call(self, method: str, wait: int = 0, **body):
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        if wait:
            body["timeout"] = wait
        answer = await asyncio.to_thread(fetch_json, url, body, timeout=wait + 15)
        if answer.get("ok") is not True:
            raise RuntimeError(f"Telegram refused {method}")
        return answer["result"]

    async def _send(self, text: str, buttons) -> dict:
        return await self._call(
            "sendMessage",
            chat_id=self._owner,
            text=text,
            # A preview would make Telegram visit the URL, which is what we're asking about.
            link_preview_options={"is_disabled": True},
            reply_markup={
                "inline_keyboard": [
                    [{"text": t, "callback_data": d}] for t, d in buttons
                ]
            },
        )

    async def _edit(self, sent, text: str, outcome: str) -> None:
        await self._call(
            "editMessageText",
            chat_id=self._owner,
            message_id=sent["message_id"],
            text=f"{text}\n\n{outcome}",
            link_preview_options={"is_disabled": True},
        )

    async def _listen(self) -> None:
        updates = await self._call(
            "getUpdates",
            wait=20,
            offset=self._offset,
            allowed_updates=["callback_query"],
        )
        for update in updates:
            self._offset = update["update_id"] + 1
            await self._tap(update.get("callback_query") or {})

    async def _tap(self, query: dict) -> None:
        who = query.get("from", {}).get("id")
        chat = query.get("message", {}).get("chat", {}).get("id")
        if who != self._owner or chat != self._owner:
            log.warning("ignored a tap from someone who isn't the Owner")
            return
        counted = self._buttons.press(query.get("data", ""))
        note = "Got it." if counted else "That request is no longer waiting."
        await self._call(
            "answerCallbackQuery", callback_query_id=query["id"], text=note
        )


class Slack(Chat):
    """A Slack app, over Socket Mode: Scout connects out to Slack, so no port opens."""

    name = "Slack"

    def __init__(self, bot_token: str, app_token: str, owner: str):
        super().__init__()
        self._bot_token, self._app_token, self._owner = bot_token, app_token, owner
        self._chat = ""  # the Owner's direct messages with the app

    async def _call(self, method: str, token: str = "", **body) -> dict:
        headers = {"Authorization": f"Bearer {token or self._bot_token}"}
        url = f"https://slack.com/api/{method}"
        answer = await asyncio.to_thread(fetch_json, url, body, headers)
        if answer.get("ok") is not True:
            raise RuntimeError(f"Slack refused {method}")
        return answer

    async def _send(self, text: str, buttons) -> str:
        opened = await self._call("conversations.open", users=self._owner)
        self._chat = opened["channel"]["id"]
        # plain_text, so nothing in it can pose as formatting. A section holds 3,000 characters.
        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "plain_text",
                    "text": text[i : i + 2_900],
                    "emoji": False,
                },
                "expand": True,  # no "See more" to hide the end of a URL
            }
            for i in range(0, len(text), 2_900)
        ]
        elements = [
            {
                "type": "button",
                "action_id": f"scout_{i}",
                "text": {"type": "plain_text", "text": label},
                "value": data,
            }
            for i, (label, data) in enumerate(buttons)
        ]
        sent = await self._call(
            "chat.postMessage",
            channel=self._chat,
            text="Scout needs an answer.",  # for the notification
            blocks=[*blocks, {"type": "actions", "elements": elements}],
            # An unfurl would make Slack visit the URL, which is what we're asking about.
            unfurl_links=False,
            unfurl_media=False,
        )
        return sent["ts"]

    async def _edit(self, sent: str, text: str, outcome: str) -> None:
        # An edit can't turn unfurling off, so it leaves the URL out. The log still has it.
        text = f"{text.partition(chr(10))[0]}\n\n{outcome}"
        block = {
            "type": "section",
            "text": {"type": "plain_text", "text": text, "emoji": False},
        }
        await self._call(
            "chat.update", channel=self._chat, ts=sent, text=outcome, blocks=[block]
        )

    async def _listen(self) -> None:
        """One connection. Slack ends each after an hour or so, and listen opens the next."""
        opened = await self._call("apps.connections.open", self._app_token)
        url = opened["url"]
        parts = urlsplit(url)
        if parts.scheme != "wss" or not (parts.hostname or "").endswith(".slack.com"):
            raise RuntimeError("Slack gave an address that isn't its own")
        async with websocket.connect(url) as socket:
            await self._receive(socket)

    async def _receive(self, socket) -> None:
        while (text := await socket.receive()) is not None:
            envelope = json.loads(text)
            if envelope.get("type") == "disconnect":
                return
            if "envelope_id" in envelope:
                await socket.send(json.dumps({"envelope_id": envelope["envelope_id"]}))
            if envelope.get("type") == "interactive":
                self._tap(envelope.get("payload") or {})

    def _tap(self, payload: dict) -> None:
        who = (payload.get("user") or {}).get("id")
        chat = (payload.get("channel") or {}).get("id")
        if who != self._owner or not chat or chat != self._chat:
            log.warning("ignored a tap from someone who isn't the Owner")
            return
        for action in payload.get("actions") or []:
            self._buttons.press(str(action.get("value", "")))


class Approver:
    """An outside service that asks the Owner. See docs/approver-spec.md."""

    def __init__(self, url: str, token: str, ca: str = ""):
        self._url, self._token, self._ca = url, token, ca

    async def ask(self, ask: Ask, seconds: int) -> str:
        message(ask, seconds)  # refuses anything too long to show the Owner in full
        rid = secrets.token_urlsafe(16)
        body = {
            "version": 1,
            "id": rid,
            "agent": ask.agent,
            "action": ask.action,
            "url": ask.url,
            "host": urlsplit(ask.url).hostname,
            "site": site_of(ask.url),
            "reason": one_line(ask.reason, MAX_REASON),
            "text": ask.text,
            "answers": ask.answers,
            "seconds": seconds,
        }
        headers = {"Authorization": f"Bearer {self._token}"}
        answer = await asyncio.to_thread(
            fetch_json, self._url, body, headers, seconds, self._ca
        )
        if answer.get("version") != 1 or answer.get("id") != rid:
            raise ValueError("not an answer to this request")
        return answer.get("answer")
