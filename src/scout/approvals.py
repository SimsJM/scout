"""Approvals: asking the Owner, somewhere the Agent can't answer. Anything but a clear yes is a no."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import ssl
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from scout.homepage import site_of

log = logging.getLogger("scout.approvals")

ONCE, ALWAYS, NO = "once", "always", "no"
MAX_REASON = 300
MAX_MESSAGE = 4_000  # Telegram's limit is 4,096


@dataclass(frozen=True)
class Ask:
    agent: str
    action: str  # "open" or "type"
    url: str  # as the browser writes it, so the host is in punycode
    reason: str = ""  # the Agent's own words
    text: str = ""  # what it wants to type

    @property
    def answers(self) -> list[str]:
        """What the Owner can choose. A site can be always allowed for opening, never for typing."""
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
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def allows(self, agent: str, url: str) -> bool:
        # Read each time, so removing a site works at once.
        site = site_of(url)
        return site is not None and site in self.load().get(agent, [])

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


class Approvals:
    def __init__(self, sites: Sites, channels: dict, seconds: int):
        self.sites, self.channels, self.seconds = sites, channels, seconds
        self._waiting = set()

    async def ask(self, ask: Ask) -> bool:
        """True only if the Owner says yes in time."""
        channel = self.channels.get(ask.agent)
        if channel is None:
            return self._log(ask, "no channel")
        if (
            ask.agent in self._waiting
        ):  # one at a time, so an Agent can't flood the Owner
            return self._log(ask, "already waiting")
        self._waiting.add(ask.agent)
        try:
            async with asyncio.timeout(self.seconds):
                answer = await channel.ask(ask, self.seconds)
        except TimeoutError:
            return self._log(ask, "no answer")
        except Exception as e:  # noqa: BLE001 - a channel that fails is a no
            return self._log(ask, f"channel failed: {type(e).__name__}")
        finally:
            self._waiting.discard(ask.agent)
        if answer not in ask.answers or answer == NO:
            return self._log(ask, "denied")
        if answer == ALWAYS:
            self.sites.add(ask.agent, ask.url)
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
    return text if len(text) <= limit else text[:limit] + "… (cut)"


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


LABELS = {ONCE: "Open once", ALWAYS: "Always allow this site", NO: "Deny"}


class Buttons:
    """Requests waiting for a tap. Each button carries a one-use ID, signed with the answer."""

    def __init__(self):
        self._key = secrets.token_bytes(32)
        self._waiting: dict[str, asyncio.Future] = {}

    def new(self, ask: Ask) -> tuple[str, list[tuple[str, str]]]:
        """A request ID, and (label, data) for each button."""
        rid = secrets.token_urlsafe(9)
        self._waiting[rid] = asyncio.get_running_loop().create_future()
        labels = LABELS if ask.action == "open" else {ONCE: "Allow once", NO: "Deny"}
        return rid, [
            (labels[a], f"{a}:{rid}:{self._sign(a, rid)}") for a in ask.answers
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


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # a redirect would send our token somewhere else


def post_json(
    url: str, body: dict, token: str = "", timeout: float = 15, ca: str = ""
) -> dict:
    """POST JSON and return the JSON answer. Blocking, so call it in a thread."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, json.dumps(body).encode(), headers)
    context = ssl.create_default_context(cafile=ca or None)
    opener = urllib.request.build_opener(
        _NoRedirects,
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),
    )
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read(1_000_000))


class Telegram:
    """A Telegram bot of Scout's own. Only the Owner's account, in its chat with the bot, counts."""

    def __init__(self, token: str, owner: int):
        self._token, self._owner = token, owner
        self._buttons = Buttons()

    async def _call(self, method: str, wait: int = 0, **body):
        url = f"https://api.telegram.org/bot{self._token}/{method}"
        if wait:
            body["timeout"] = wait
        answer = await asyncio.to_thread(post_json, url, body, timeout=wait + 15)
        if answer.get("ok") is not True:
            raise RuntimeError(f"Telegram refused {method}")
        return answer["result"]

    async def ask(self, ask: Ask, seconds: int) -> str:
        text = message(ask, seconds)
        rid, buttons = self._buttons.new(ask)
        outcome, sent = "No answer in time, so the answer was no.", None
        try:
            sent = await self._call(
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
            answer = await self._buttons.wait(rid)
            outcome = {ONCE: "Allowed once.", ALWAYS: "Always allowed."}.get(
                answer, "Denied."
            )
            return answer
        finally:
            self._buttons.drop(rid)
            if sent:  # in the background: the answer stands even if this fails
                self._later = asyncio.create_task(self._close(sent, text, outcome))

    async def _close(self, sent, text, outcome) -> None:
        try:
            await self._call(
                "editMessageText",
                chat_id=self._owner,
                message_id=sent["message_id"],
                text=f"{text}\n\n{outcome}",
                link_preview_options={"is_disabled": True},
            )
        except Exception as e:  # noqa: BLE001 - only tidying up
            log.info("couldn't update the message: %s", type(e).__name__)

    async def listen(self) -> None:
        """Wait for taps, for as long as Scout runs. Outbound only, so no port opens."""
        offset = 0
        while True:
            try:
                updates = await self._call(
                    "getUpdates",
                    wait=20,
                    offset=offset,
                    allowed_updates=["callback_query"],
                )
                for update in updates:
                    offset = update["update_id"] + 1
                    await self._tap(update.get("callback_query") or {})
            except Exception as e:  # noqa: BLE001 - keep listening whatever happens
                log.warning("Telegram isn't answering: %s", type(e).__name__)
                await asyncio.sleep(5)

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


class Approver:
    """An outside service that asks the Owner. See docs/approver-spec.md."""

    def __init__(self, url: str, token: str, ca: str = ""):
        self._url, self._token, self._ca = url, token, ca

    async def ask(self, ask: Ask, seconds: int) -> str:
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
        answer = await asyncio.to_thread(
            post_json, self._url, body, self._token, seconds, self._ca
        )
        if answer.get("version") != 1 or answer.get("id") != rid:
            raise ValueError("not an answer to this request")
        return answer.get("answer")
