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

log = logging.getLogger("scout.egress")

# IPv6 ranges that carry an IPv4 address inside, which could be a private one.
_CARRIERS = [ipaddress.ip_network(n) for n in ("::/96", "64:ff9b::/96", "2002::/16")]


def is_public(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if address.version == 6 and any(address in network for network in _CARRIERS):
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
                    method, host, port, first = await _request(reader)
                    site, out = await self._open(host, port)
                if method == "CONNECT":
                    writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                else:
                    out.write(first)
            except _Refused as e:
                body = f"Scout: {e}\n".encode()
                head = f"HTTP/1.1 {e.status}\r\nContent-Type: text/plain\r\nConnection: close\r\n"
                writer.write(
                    f"{head}Content-Length: {len(body)}\r\n\r\n".encode() + body
                )
                await writer.drain()
                return
            await asyncio.gather(_copy(reader, out), _copy(site, writer))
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
    """Read one request's head. Returns its method, host and port, and the head to send on."""
    try:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        request, *headers = head[:-4].split("\r\n")
        method, target, version = request.split(" ")
        url = urlsplit(f"//{target}" if method == "CONNECT" else target)
        port = url.port if method == "CONNECT" else url.port or 80
        if (
            not url.hostname
            or not port
            or url.scheme != ("" if method == "CONNECT" else "http")
        ):
            raise ValueError(target)
        if not url.hostname.isprintable():
            raise ValueError(target)
    except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
        raise _Refused("400 Bad Request", "that isn't a request it understands.") from e
    # Close after each request, so a second one can't ride along unchecked.
    keep = [h for h in headers if not h.lower().startswith(("connection:", "proxy-"))]
    path = (url.path or "/") + (f"?{url.query}" if url.query else "")
    first = "\r\n".join(
        [f"{method} {path} {version}", *keep, "Connection: close", "", ""]
    )
    return method, url.hostname, port, first.encode("latin-1")


async def _copy(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()
