import asyncio
import http.server
import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from scout.search import Search, SearchError

RESULTS = {
    "/search": {
        "results": [{"title": "Kettles", "url": "https://a.com/k", "content": None}]
    },
    "/brave": {
        "web": {
            "results": [
                {
                    "title": "<strong>Kettle</strong> &amp; toaster",
                    "url": "https://b.com/k",
                    "description": "A\n<strong>kettle</strong>, 3 < 4",
                }
            ]
        }
    },
    "/empty": {"web": {}},
    "/odd": {"web": {"results": [{"title": None, "url": "https://c.com/"}]}},
}


@pytest.fixture
def service():
    got = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            got.append(
                (
                    parts.path,
                    parse_qs(parts.query),
                    self.headers["X-Subscription-Token"],
                )
            )
            self.send_response(200 if parts.path in RESULTS else 500)
            self.end_headers()
            self.wfile.write(json.dumps(RESULTS.get(parts.path)).encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", got
    server.shutdown()
    server.server_close()


def search(*providers, query="cheap  kettle"):
    return asyncio.run(Search(list(providers))("ada", query))


def test_searxng(service):
    url, got = service
    assert search(("searxng", url + "/", "")) == [("Kettles", "https://a.com/k", "")]
    assert got == [("/search", {"q": ["cheap kettle"], "format": ["json"]}, None)]


def test_brave(service):
    url, got = service
    assert search(("brave", url + "/brave", "key")) == [
        ("Kettle & toaster", "https://b.com/k", "A kettle, 3 < 4")
    ]
    assert got == [("/brave", {"q": ["cheap kettle"], "count": ["10"]}, "key")]


@pytest.mark.parametrize("first", ["/broken", "/empty", "/search", "/odd"])
def test_the_next_provider_is_used_when_one_fails(service, first, caplog):
    caplog.set_level("INFO", "scout")
    url, _ = service
    results = search(("brave", url + first, "secret-key"), ("searxng", url, ""))
    assert results[0][1] == "https://a.com/k"
    assert "agent=ada provider=searxng query=cheap kettle" in caplog.text
    assert "secret-key" not in caplog.text


def test_when_every_provider_fails(service):
    url, _ = service
    with pytest.raises(SearchError, match="no Search provider"):
        search(("brave", url + "/broken", ""), ("searxng", "http://127.0.0.1:1", ""))


@pytest.mark.parametrize("query", ["", "  ", "a" * 401])
def test_a_bad_query_is_not_sent(service, query):
    url, got = service
    with pytest.raises(SearchError, match="1 to 400"):
        search(("searxng", url, ""), query=query)
    assert got == []


def test_a_flood_of_searches_waits_its_turn(monkeypatch):
    running, most = 0, 0

    async def slow(work, *_):
        nonlocal running, most
        running, most = running + 1, max(most, running + 1)
        await asyncio.sleep(0.001)
        running -= 1
        return [("t", "https://a.com/", "")]

    async def go():
        search = Search([("brave", "", "")])
        monkeypatch.setattr(asyncio, "to_thread", slow)
        await asyncio.gather(*(search("ada", "q") for _ in range(50)))

    asyncio.run(go())
    assert most == 4
