import asyncio
import ssl
from contextlib import asynccontextmanager

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from scout.browser import ReadError
from scout.config import load
from scout.server import make_app

ENV = {"SCOUT_TOKEN_ADA": "a" * 32, "SCOUT_TOKEN_BOB": "b" * 32}


class FakeBrowser:
    def __init__(self):
        self.reads = []

    async def read(self, agent, url, reason):
        self.reads.append((agent, url))
        if url == "https://broken.com/":
            raise ReadError("Not read: it stayed blank.")
        return f"page for {agent}"

    def hide(self, agent, message):
        return message.replace("blank", "{{hidden}}")


@asynccontextmanager
async def running(tmp_path, cert):
    path = tmp_path / "scout.toml"
    path.write_text(
        f'listen = "127.0.0.1"\nport = 8443\nagents = {{ ada = {{}}, bob = {{}} }}\n'
        f'cert = "{cert}/cert.pem"\nkey = "{cert}/key.pem"\n'
    )
    config, browser = load(path, ENV), FakeBrowser()
    server = uvicorn.Server(
        uvicorn.Config(
            make_app(config, browser),
            port=0,
            ssl_certfile=config.cert,
            ssl_keyfile=config.key,
            log_level="warning",
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"https://localhost:{port}/mcp", browser
    finally:
        server.should_exit = True
        await task


def http(cert, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    context = ssl.create_default_context(cafile=cert / "cert.pem")
    return httpx2.AsyncClient(headers=headers, verify=context)


async def call(address, cert, token, url, tool="read", details=None):
    async with (
        http(cert, token) as h,
        Client(streamable_http_client(address, http_client=h)) as client,
    ):
        return await client.call_tool(tool, {"url": url} if url else details)


def test_read_over_https_as_two_agents(tmp_path, cert):
    async def go():
        async with running(tmp_path, cert) as (address, browser):
            ada = await call(address, cert, "a" * 32, "https://argos.co.uk/")
            bob = await call(address, cert, "b" * 32, "https://argos.co.uk/")
            assert not ada.is_error and ada.content[0].text == "page for ada"
            broken = await call(address, cert, "a" * 32, "https://broken.com/")
            assert broken.is_error and "stayed {{hidden}}" in broken.content[0].text
            assert not bob.is_error and bob.content[0].text == "page for bob"
            assert [agent for agent, _ in browser.reads] == ["ada", "bob", "ada"]

    asyncio.run(go())


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Bearer wrong",
        "Bearer",
        "a" * 32,
        "Basic " + "a" * 32,
        "Bearer é",
    ],
)
def test_a_missing_or_wrong_token_is_refused(tmp_path, cert, header):
    async def go():
        async with running(tmp_path, cert) as (address, browser):
            async with http(cert) as h:
                headers = (
                    {"Authorization": header.encode()} if header is not None else {}
                )
                for path in ("/mcp", "/", "/nope"):
                    r = await h.post(
                        address.replace("/mcp", path), headers=headers, json={}
                    )
                    assert r.status_code == 403
            assert browser.reads == []

    asyncio.run(go())


def test_every_verb_reaches_the_browser_and_typed_text_stays_out_of_the_log(
    tmp_path, cert, caplog, monkeypatch
):
    caplog.set_level("INFO", "scout")
    done = []

    def verb(name):
        async def run(self, agent, *details):
            done.append((name, agent, *details))
            return "ok"

        return run

    calls = {
        "open": {"url": "https://a.com/", "reason": "why"},
        "snapshot": {},
        "click": {"ref": 3},
        "type": {"ref": 4, "text": "private words", "reason": "why"},
        "select": {"ref": 5, "option": "Large"},
        "scroll": {"down": False},
        "back": {},
    }
    for name in calls:
        monkeypatch.setattr(FakeBrowser, name, verb(name), raising=False)

    async def go():
        async with running(tmp_path, cert) as (address, _):
            for name, details in calls.items():
                result = await call(address, cert, "a" * 32, None, name, details)
                assert result.content[0].text == "ok"

    asyncio.run(go())
    assert done == [(name, "ada", *details.values()) for name, details in calls.items()]
    assert "type agent=ada 4" in caplog.text
    assert "private words" not in caplog.text
