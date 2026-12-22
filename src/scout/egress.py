"""The egress proxy: the browser's only way out.

It looks each host up once, refuses it unless every address is on the public internet, and connects
to the address it checked. A URL check can't do that: a name can point anywhere, and can change
between the check and the visit (DNS rebinding).
"""

import asyncio
import ipaddress
import logging
import socket
from contextlib import suppress
from urllib.parse import urlsplit

MAX_DOWN = (
    200_000_000  # bytes over one connection, so an endless file can't fill Scout up
)

log = logging.getLogger("scout.egress")

_INTERNET_V6 = ipaddress.ip_network(
    "2000::/3"
)  # the only block given out for public use
_6TO4 = ipaddress.ip_network(
    "2002::/16"
)  # carries an IPv4 address inside, maybe a private one


def is_public(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if address.version == 6 and (address not in _INTERNET_V6 or address in _6TO4):
        return False
    return address.is_global and not address.is_multicast


class _Refused(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


class EgressProxy:
    async def __aenter__(self):
        # Only this machine can use it. The port is picked by the system.
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port_number = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self._server.close()
        self._server.close_clients()

    async def resolve(self, host: str, port: int) -> list[str]:
        found = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
        return list(dict.fromkeys(address[0] for *_, address in found))

    async def connect(self, ip: str, port: int):
        return await asyncio.open_connection(ip, port)

    async def _handle(self, reader, writer):
        out = None
        try:
            try:
                async with asyncio.timeout(60):
                    method, host, port, first, length = await _request(reader)
                    site, out = await self._open(host, port)
                if method == "CONNECT":
                    writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    sending = _copy(reader, out)
                else:
                    out.write(first)
                    sending = _send_body(reader, out, length)
            except _Refused as e:
                body = f"Scout: {e}\n".encode()
                head = f"HTTP/1.1 {e.status}\r\nContent-Type: text/plain\r\nConnection: close\r\n"
                writer.write(
                    f"{head}Content-Length: {len(body)}\r\n\r\n".encode() + body
                )
                await writer.drain()
                return
            # Either side leaving ends it, or a silent site could hold connections open for ever.
            tasks = [
                asyncio.create_task(sending),
                asyncio.create_task(_copy(site, writer, MAX_DOWN)),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, TimeoutError):
            pass  # either side hung up
        finally:
            for w in (writer, out):
                if w:
                    w.close()

    async def _open(self, host: str, port: int):
        try:
            addresses = await self.resolve(host, port)
        except (OSError, UnicodeError) as e:
            log.info("not found host=%s port=%s", host, port)
            raise _Refused("502 Bad Gateway", "there's no site at that address.") from e
        if not addresses or not all(map(is_public, addresses)):
            log.warning(
                "refused host=%s port=%s ip=%s", host, port, ",".join(addresses)
            )
            raise _Refused(
                "403 Forbidden", "that address isn't on the public internet."
            )
        for ip in addresses:
            with suppress(OSError, TimeoutError):
                async with asyncio.timeout(10):
                    streams = await self.connect(ip, port)
                log.info("allowed host=%s port=%s ip=%s", host, port, ip)
                return streams
        log.info("unreachable host=%s port=%s", host, port)
        raise _Refused("502 Bad Gateway", "the site didn't answer.")


async def _request(reader):
    """Read one request's head. Returns its method, host, port, head to send on and body length."""
    try:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        request, *headers = head[:-4].split("\r\n")
        method, target, version = request.split(" ")
        url = urlsplit(f"//{target}" if method == "CONNECT" else target)
        port = 80 if url.port is None and method != "CONNECT" else url.port
        if (
            not url.hostname
            or not port
            or url.scheme != ("" if method == "CONNECT" else "http")
        ):
            raise ValueError(target)
        if not url.hostname.isprintable():
            raise ValueError(target)
        fields = [h.partition(":") for h in headers]
        lengths = [
            value.strip()
            for name, _, value in fields
            if name.lower() == "content-length"
        ]
        if len(lengths) > 1 or not all(n.isdigit() for n in lengths):
            raise ValueError("Content-Length")
        if any(name.strip().lower() == "transfer-encoding" for name, *_ in fields):
            raise ValueError("Transfer-Encoding")  # browsers send a length instead
        length = int(lengths[0]) if lengths else 0
    except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
        raise _Refused("400 Bad Request", "that isn't a request it understands.") from e
    keep = [h for h in headers if not h.lower().startswith(("connection:", "proxy-"))]
    path = (url.path or "/") + (f"?{url.query}" if url.query else "")
    first = "\r\n".join(
        [f"{method} {path} {version}", *keep, "Connection: close", "", ""]
    )
    return method, url.hostname, port, first.encode("latin-1"), length


async def _copy(reader, writer, most=float("inf")):
    while (data := await reader.read(65536)) and (most := most - len(data)) > 0:
        writer.write(data)
        async with asyncio.timeout(60):
            await writer.drain()


async def _send_body(reader, writer, length):
    """Send on one request's body, then stop at whatever the browser does next.

    The browser reuses a connection for other sites, so anything more must not reach this one.
    Hanging up makes the browser ask again on a new connection, which is checked.
    """
    while length and (data := await reader.read(min(length, 65536))):
        length -= len(data)
        writer.write(data)
        async with asyncio.timeout(60):
            await writer.drain()
    await reader.read(1)
