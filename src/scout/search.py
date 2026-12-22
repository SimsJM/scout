"""Search providers. Each takes a query and returns (title, URL, summary) for each result."""

import asyncio
import html
import logging
import re
from urllib.parse import urlencode

from scout.fetch import fetch_json

log = logging.getLogger("scout.search")

MAX_RESULTS = 10
MAX_AT_ONCE = 4  # Approvals share the same threads, so searches mustn't fill them
MAX_QUERY = 400  # Brave's limit


class SearchError(Exception):
    """No Search provider answered. The message is safe to show the Agent."""


def searxng(query: str, url: str, token: str) -> list[tuple[str, str, str]]:
    found = fetch_json(
        f"{url.rstrip('/')}/search?{urlencode({'q': query, 'format': 'json'})}"
    )
    return [(r["title"], r["url"], r.get("content") or "") for r in found["results"]]


def brave(query: str, url: str, token: str) -> list[tuple[str, str, str]]:
    query = urlencode({"q": query, "count": MAX_RESULTS})
    found = fetch_json(f"{url}?{query}", headers={"X-Subscription-Token": token})
    results = found.get("web", {}).get("results", [])
    return [(r["title"], r["url"], r.get("description") or "") for r in results]


PROVIDERS = {"searxng": searxng, "brave": brave}


class Search:
    def __init__(self, providers: list[tuple[str, str, str]]):
        self._turns = asyncio.Semaphore(MAX_AT_ONCE)
        self._providers = providers  # (name, URL, token), in the order to try them

    async def __call__(self, agent: str, query: str) -> list[tuple[str, str, str]]:
        query = " ".join(query.split())
        if not query or len(query) > MAX_QUERY:
            raise SearchError(
                f"Not searched: a query needs 1 to {MAX_QUERY} characters."
            )
        for name, url, token in self._providers:
            log.info("search agent=%s provider=%s query=%s", agent, name, query)
            try:
                async with self._turns:
                    found = await asyncio.to_thread(PROVIDERS[name], query, url, token)
                results = [(plain(t), u, plain(s)) for t, u, s in found[:MAX_RESULTS]]
            except Exception as e:  # noqa: BLE001 - whatever went wrong, try the next one
                log.warning("search provider=%s failed: %s", name, type(e).__name__)
                continue
            if results:
                return results
        raise SearchError("Not searched: no Search provider returned any results.")


def plain(text: str) -> str:
    """One line of text, without the tags that providers put round matching words."""
    return " ".join(html.unescape(re.sub(r"<[^<>]*>", "", text)).split())[:300]
