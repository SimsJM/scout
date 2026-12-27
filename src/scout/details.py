"""The details provider: turns a placeholder such as {{home.postcode}} into its value, for Scout to type.

The Agent writes placeholders and never sees the values. See docs/details-spec.md.
"""

import asyncio
import json
import re
import urllib.error
from urllib.parse import quote

from scout.approvals import one_line
from scout.fetch import fetch_json

PLACEHOLDER = re.compile(r"\{\{[a-z0-9][a-z0-9-]{0,39}(\.[a-z0-9_]{1,40})?\}\}")
MAX_VALUE = 500


class DetailsError(Exception):
    """The provider gave no values. The message is safe to show the Agent."""


class Details:
    def __init__(self, url: str, token: str, ca: str, seconds: int):
        self._url, self._token, self._ca, self._seconds = url, token, ca, seconds

    async def fill(self, placeholders: list[str], host: str) -> list[str]:
        """The value of each placeholder, for typing on this host. The provider may ask the Owner first."""
        headers = {"Authorization": f"Bearer {self._token}"}
        body = {"texts": placeholders, "to": host}
        try:
            answer = await asyncio.to_thread(
                # Longer than the provider's own wait for the Owner, so its answer arrives.
                *(fetch_json, self._url, body, headers, self._seconds + 15, self._ca)
            )
            values = answer["texts"]
            if not isinstance(values, list) or len(values) != len(placeholders):
                raise ValueError("a different number of values")
            if not all(v.isprintable() and 1 <= len(v) <= MAX_VALUE for v in values):
                raise ValueError("a value that can't be typed")
        except urllib.error.HTTPError as e:
            raise DetailsError(f"the details provider refused: {_why(e)}") from None
        except Exception as e:  # noqa: BLE001 - and never its text, which could hold a value
            raise DetailsError(
                f"the details provider didn't give the values ({type(e).__name__})"
            ) from None
        return values


def _why(error: urllib.error.HTTPError) -> str:
    try:
        return one_line(str(json.loads(error.read(10_000))["error"]), 200)
    except Exception:  # noqa: BLE001 - any other answer has no reason to pass on
        return f"status {error.code}"


def hide(shown, hidden: dict[str, str]):
    """Put the placeholders back where a page shows the values it was given, in text or in what holds it.

    Ignores case, spaces and dashes, and finds values written in a URL. shortcut: a page that encodes a
    value some other way gets it past this, so it's a courtesy, not a gate.
    """
    # A placeholder that's there already stays as it is.
    names, patterns = [], ["|".join(re.escape(name) for name in hidden.values())]
    for value in sorted(hidden, key=len, reverse=True):
        core = re.sub(r"[\s-]", "", value)
        if len(core) < 3:  # would hit ordinary text
            continue
        one = [f"(?:{re.escape(c)}|{re.escape(quote(c, safe=''))})" for c in core]
        start = (
            r"(?:(?<![A-Za-z0-9])|(?<=%[0-9A-Fa-f]{2}))"  # the 0 of %20 isn't a word
        )
        between = (
            r"(?:[\s+-]|%20){0,3}"  # a limit, or a page of plus signs takes minutes
        )
        patterns.append(f"({start}{between.join(one)}(?![A-Za-z0-9]))")
        names.append(hidden[value])
    if not names:
        return shown
    pattern = re.compile("|".join(patterns), re.IGNORECASE)

    def swap(it):
        if isinstance(it, str):
            return pattern.sub(
                lambda m: names[m.lastindex - 1] if m.lastindex else m[0], it
            )
        if isinstance(it, list):
            return [swap(x) for x in it]
        if isinstance(it, dict):
            return {key: swap(x) for key, x in it.items()}
        return it

    return swap(shown)
