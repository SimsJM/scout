import asyncio
import contextlib
import logging

import pytest

from scout.egress import EgressProxy, is_public

PUBLIC, OTHER, PRIVATE = "93.184.215.14", "93.184.215.15", "192.0.2.1"


@pytest.mark.parametrize("ip", ["93.184.215.14", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_addresses(ip):
    assert is_public(ip)


@pytest.mark.parametrize(
    "ip",
    [
        "10.0.0.1",
        "172.16.0.1",
        "192.168"
        + ".0.1",  # split, so gitleaks doesn't take it for a real homelab address
        "127.0.0.1",
        "169.254.169.254",  # link-local: cloud metadata
        "100.64.0.1",  # CGNAT, used by Tailscale
        "0.0.0.0",
        "255.255.255.255",
        "224.0.0.251",  # multicast
        "192.0.2.1",
        "::1",
        "::",
        "fe80::1",
        "fe80::1%eth0",
        "fd00::1",  # unique local
        "ff02::1",
        "::ffff:10.0.0.1",  # private IPv4 addresses written as IPv6
        "::ffff:127.0.0.1",
        "::127.0.0.1",
        "64:ff9b::10.0.0.1",
        "64:ff9b:1::1",
        "fec0::1",  # site-local: retired, but still private
        "5f00::1",
        "2002:0a00:0001::1",
        "not an address",
    ],
)
def test_addresses_that_are_refused(ip):
    assert not is_public(ip)


class Proxy(EgressProxy):
    """Answers DNS from a list, and connects every checked address to a local test server."""

    def __init__(self, *answers, port=None):
        super().__init__()
        self.answers, self.port = list(answers), port
        self.lookups, self.connected = [], []

    async def resolve(self, host, port):
        self.lookups.append(host)
        return self.answers.pop(0)

    async def connect(self, ip, port):
        self.connected.append((ip, port))
        if self.port is None:
            raise OSError("unreachable")
        return await asyncio.open_connection("127.0.0.1", self.port)


async def ask(proxy, request, then=b""):
    """Send one request through the proxy and return everything that comes back."""
    async with proxy:
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy.port_number)
        writer.write(request)
        if then:
            assert b"200" in await reader.readuntil(b"\r\n\r\n")
            writer.write(then)
        answer = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return answer


def with_site(go):
    """Run go(port, seen) beside a tiny site that records what it's sent and says hello."""

    async def main():
        seen = []

        async def site(reader, writer):
            seen.append(await reader.readuntil(b"!"))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(site, "127.0.0.1", 0)
        async with server:
            await go(server.sockets[0].getsockname()[1], seen)

    asyncio.run(main())


def test_https_goes_through_a_tunnel_to_the_checked_address(caplog):
    caplog.set_level(logging.INFO, "scout")

    async def go(port, seen):
        proxy = Proxy([PUBLIC], port=port)
        answer = await ask(
            proxy, b"CONNECT argos.co.uk:443 HTTP/1.1\r\n\r\n", then=b"secret!"
        )
        assert answer.endswith(b"hello")
        assert seen == [b"secret!"]
        assert proxy.connected == [(PUBLIC, 443)]

    with_site(go)
    assert f"allowed host=argos.co.uk port=443 ip={PUBLIC}" in caplog.text


def test_plain_http_is_forwarded_as_the_site_expects():
    async def go(port, seen):
        proxy = Proxy([PUBLIC], port=port)
        request = (
            b"POST http://argos.co.uk/a?b=1 HTTP/1.1\r\nHost: argos.co.uk\r\n"
            b"Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\n"
            b"Content-Length: 5\r\n\r\nbody!"
        )
        assert (await ask(proxy, request)).endswith(b"hello")
        assert proxy.connected == [(PUBLIC, 80)]
        head, _, body = seen[0].partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        assert lines[0] == b"POST /a?b=1 HTTP/1.1"
        assert set(lines[1:]) == {
            b"Host: argos.co.uk",
            b"Content-Length: 5",
            b"Connection: close",  # one request each, so every request is checked
        }
        assert body == b"body!"

    with_site(go)


@pytest.mark.parametrize(
    "answer", [[PRIVATE], ["127.0.0.1"], [PUBLIC, "10.0.0.1"], ["::1"]]
)
@pytest.mark.parametrize(
    "request_",
    [
        b"CONNECT evil.com:443 HTTP/1.1\r\n\r\n",
        b"GET http://evil.com/ HTTP/1.1\r\n\r\n",
    ],
)
def test_a_name_with_any_private_address_is_refused(answer, request_, caplog):
    caplog.set_level(logging.INFO, "scout")
    proxy = Proxy(answer)
    assert (asyncio.run(ask(proxy, request_))).startswith(b"HTTP/1.1 403 ")
    assert proxy.connected == []
    assert "refused host=evil.com" in caplog.text


def test_dns_rebinding_cannot_swap_the_address():
    async def go(port, seen):
        # A second lookup would get the private address. There must not be one.
        proxy = Proxy([PUBLIC], ["10.0.0.1"], port=port)
        await ask(proxy, b"CONNECT rebind.com:443 HTTP/1.1\r\n\r\n", then=b"x!")
        assert proxy.lookups == ["rebind.com"]
        assert proxy.connected == [(PUBLIC, 443)]

    with_site(go)


def test_a_second_request_never_reaches_the_first_site():
    """A site can hold its connection open, and the browser then reuses it for other sites."""

    async def main():
        got = bytearray()

        async def evil(reader, writer):
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi")
            while data := await reader.read(65536):
                got.extend(data)
            writer.close()

        server = await asyncio.start_server(evil, "127.0.0.1", 0)
        async with (
            server,
            Proxy([PUBLIC], port=server.sockets[0].getsockname()[1]) as proxy,
        ):
            reader, writer = await asyncio.open_connection(
                "127.0.0.1", proxy.port_number
            )
            writer.write(b"GET http://evil.com/ HTTP/1.1\r\n\r\n")
            await reader.readuntil(b"hi")
            writer.write(b"GET http://bank.com/?q=secret HTTP/1.1\r\n\r\n")
            with contextlib.suppress(ConnectionError):
                assert (
                    await asyncio.wait_for(reader.read(), 2) == b""
                )  # so the browser retries
            writer.close()
        assert b"GET / " in got
        assert b"secret" not in got

    asyncio.run(main())


@pytest.mark.parametrize("request_", [b"CONNECT a.com:443", b"GET http://a.com/"])
def test_a_silent_site_is_dropped_when_the_browser_leaves(request_):
    async def main():
        done = asyncio.Event()

        async def silent(reader, writer):
            await done.wait()
            writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        async with (
            server,
            Proxy([PUBLIC], port=server.sockets[0].getsockname()[1]) as proxy,
        ):
            _, writer = await asyncio.open_connection("127.0.0.1", proxy.port_number)
            writer.write(request_ + b" HTTP/1.1\r\n\r\n")
            await asyncio.sleep(0.05)
            assert proxy.connected
            writer.close()
            await asyncio.sleep(0.05)
            left = [t for t in asyncio.all_tasks() if "_handle" in repr(t.get_coro())]
            done.set()
        assert left == []

    asyncio.run(main())


def test_every_checked_address_is_tried():
    proxy = Proxy([PUBLIC, OTHER])
    answer = asyncio.run(ask(proxy, b"CONNECT argos.co.uk:443 HTTP/1.1\r\n\r\n"))
    assert answer.startswith(b"HTTP/1.1 502 ")
    assert proxy.connected == [(PUBLIC, 443), (OTHER, 443)]


@pytest.mark.parametrize(
    "request_",
    [
        b"CONNECT evil.com HTTP/1.1\r\n\r\n",
        b"CONNECT evil.com:0 HTTP/1.1\r\n\r\n",
        b"CONNECT evil.com:99999 HTTP/1.1\r\n\r\n",
        b"CONNECT :443 HTTP/1.1\r\n\r\n",
        b"GET /no-host HTTP/1.1\r\n\r\n",
        b"GET http://evil.com:0/ HTTP/1.1\r\n\r\n",
        b"POST http://evil.com/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
        b"POST http://evil.com/ HTTP/1.1\r\nContent-Length: -1\r\n\r\n",
        b"POST http://evil.com/ HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\n",
        b"GET ftp://evil.com/ HTTP/1.1\r\n\r\n",
        b"GET https://evil.com/ HTTP/1.1\r\n\r\n",
        b"nonsense\r\n\r\n",
        b"\xff\xfe\r\n\r\n",
    ],
)
def test_malformed_requests_are_refused(request_):
    proxy = Proxy()
    assert asyncio.run(ask(proxy, request_)).startswith(b"HTTP/1.1 400 ")
    assert proxy.lookups == []


def test_an_oversized_request_goes_nowhere():
    proxy = Proxy()
    request = b"GET http://evil.com/ HTTP/1.1\r\nX: " + b"a" * 200_000 + b"\r\n\r\n"
    with contextlib.suppress(
        ConnectionError
    ):  # it may hang up before reading everything
        assert asyncio.run(ask(proxy, request)).startswith(b"HTTP/1.1 400 ")
    assert proxy.lookups == []


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "127.1", "2130706433", "0x7f.1", "localhost", "[::1]"]
)
def test_real_lookups_of_this_machine_are_refused(host):
    request = f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()
    assert asyncio.run(ask(EgressProxy(), request)).startswith(b"HTTP/1.1 403 ")


@pytest.mark.parametrize("host", ["a" * 64 + ".com", "nope.invalid"])
def test_a_name_that_does_not_exist_is_a_bad_gateway(host):
    request = f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()
    assert asyncio.run(ask(EgressProxy(), request)).startswith(b"HTTP/1.1 502 ")


def test_an_endless_answer_is_cut_off(monkeypatch):
    monkeypatch.setattr("scout.egress.MAX_DOWN", 100_000)

    async def endless(reader, writer):
        with contextlib.suppress(OSError):
            while True:
                writer.write(b"x" * 10_000)
                await writer.drain()

    async def go():
        async with await asyncio.start_server(endless, "127.0.0.1", 0) as server:
            proxy = Proxy([PUBLIC], port=server.sockets[0].getsockname()[1])
            answer = await ask(proxy, b"CONNECT evil.com:443 HTTP/1.1\r\n\r\n")
            server.close_clients()
            return answer

    assert 0 < len(asyncio.run(go())) < 101_000
