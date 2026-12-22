"""The little of WebSocket (RFC 6455) that Slack's Socket Mode needs: text messages over TLS."""

import asyncio
import base64
import hashlib
import os
import ssl
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

MAX_MESSAGE = 1_000_000
SILENCE = 90  # Slack pings far more often than this, so a silent connection is dead
_MAGIC = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
TEXT, CLOSE, PING, PONG = 1, 8, 9, 10


class WebSocketError(Exception):
    pass


@asynccontextmanager
async def connect(url: str, context: ssl.SSLContext | None = None):
    parts = urlsplit(url)
    context = context or ssl.create_default_context()
    async with asyncio.timeout(30):
        reader, writer = await asyncio.open_connection(
            parts.hostname, parts.port or 443, ssl=context
        )
    try:
        async with asyncio.timeout(30):
            await _shake_hands(reader, writer, parts)
        yield WebSocket(reader, writer)
    finally:
        writer.close()


async def _shake_hands(reader, writer, parts) -> None:
    key = base64.b64encode(os.urandom(16))
    path = f"{parts.path or '/'}?{parts.query}"
    writer.write(
        f"GET {path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
        f"Sec-WebSocket-Key: {key.decode()}\r\n\r\n".encode()
    )
    status, *lines = (
        (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
    )
    headers = {
        k.strip().lower(): v.strip() for k, _, v in (li.partition(":") for li in lines)
    }
    expected = base64.b64encode(hashlib.sha1(key + _MAGIC).digest()).decode()
    if (
        status.split(" ")[1:2] != ["101"]
        or headers.get("sec-websocket-accept") != expected
    ):
        raise WebSocketError("the server didn't agree to a WebSocket")


class WebSocket:
    def __init__(self, reader, writer):
        self._reader, self._writer = reader, writer

    async def receive(self) -> str | None:
        """The next text message, or None once the server closes."""
        message, started = b"", False
        while True:
            async with asyncio.timeout(SILENCE):
                last, kind, data = await self._frame()
            if kind == CLOSE:
                return None
            if kind == PING:
                await self._send(PONG, data)
            elif kind == PONG:
                pass
            elif kind == (0 if started else TEXT):
                message, started = message + data, True
                if len(message) > MAX_MESSAGE:
                    raise WebSocketError("too long")
                if last:
                    return message.decode()
            else:
                raise WebSocketError("an unexpected kind of message")

    async def send(self, text: str) -> None:
        await self._send(TEXT, text.encode())

    async def _frame(self) -> tuple[bool, int, bytes]:
        first, second = await self._reader.readexactly(2)
        length = second & 0x7F
        if (
            first & 0x70 or second & 0x80
        ):  # extensions we didn't ask for, or a masked server
            raise WebSocketError("a frame we can't read")
        if length > 125:
            length = int.from_bytes(
                await self._reader.readexactly(2 if length == 126 else 8)
            )
        if length > MAX_MESSAGE:
            raise WebSocketError("too long")
        return bool(first & 0x80), first & 0x0F, await self._reader.readexactly(length)

    async def _send(self, kind: int, data: bytes) -> None:
        size = len(data)
        if size < 126:
            head = bytes([0x80 | kind, 0x80 | size])
        elif size < 65_536:
            head = bytes([0x80 | kind, 0x80 | 126]) + size.to_bytes(2)
        else:
            head = bytes([0x80 | kind, 0x80 | 127]) + size.to_bytes(8)
        mask = os.urandom(4)  # the standard makes clients mask what they send
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self._writer.write(head + mask + masked)
        await self._writer.drain()
