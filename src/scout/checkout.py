"""The checkout: Scout hands the payment page to an outside service, which pays. See docs/checkout-spec.md.

Scout never sees the card, and can't reach the browser while the card is in it.
"""

import asyncio
import urllib.error
from dataclasses import dataclass

from scout.approvals import one_line
from scout.fetch import fetch_json, why_refused

PAID, NOT_PAID, UNKNOWN = "paid", "not paid", "handover"
WAIT = 420  # seconds: loading the page, the Owner's answer, then paying


@dataclass(frozen=True)
class Outcome:
    what: str  # PAID, NOT_PAID or UNKNOWN
    why: str = ""


class Checkout:
    def __init__(self, url: str, token: str, ca: str, till: str):
        self._url, self._token, self._ca = url, token, ca
        self._till = till  # the browser's address, as the service that pays reaches it

    async def pay(
        self, task: str, agent: str, url: str, state: dict, card: str
    ) -> Outcome:
        """Never raises. Anything that doesn't clearly mean "nothing was paid" is UNKNOWN."""
        body = {
            "version": 1,
            "task": task,
            "agent": agent,
            "ws": self._till,
            "engine": "firefox",
            "url": url,
            "state": state,
            "card": card,
        }
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            answer = await asyncio.to_thread(
                fetch_json, self._url, body, headers, WAIT, self._ca
            )
            if answer.get("version") != 1 or answer.get("task") != task:
                raise ValueError("not an answer to this request")
            what, why = answer.get("outcome"), one_line(str(answer.get("why", "")), 200)
            if what in (PAID, NOT_PAID, UNKNOWN):
                return Outcome(what, why)
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 413, 423):  # refused before it began
                return Outcome(
                    NOT_PAID, f"the checkout service refused: {why_refused(e)}"
                )
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionRefusedError):
                return Outcome(NOT_PAID, "the checkout service isn't running")
        except Exception:  # noqa: BLE001, S110 - whatever it was, a payment may have gone through
            pass
        return Outcome(UNKNOWN, "the checkout service gave no clear answer")
