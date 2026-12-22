import asyncio
import base64
import hashlib
import ssl

import pytest

from scout.websocket import WebSocketError, connect

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def frame(kind, data=b"", last=True):
    size = len(data)
    length = bytes([size]) if size < 126 else bytes([126]) + size.to_bytes(2)
    return bytes([(0x80 if last else 0) | kind]) + length + data


def talk(cert, reply, do, accept=None):
    """Run `do` on a connection to a TLS server that sends `reply`. Returns what the server got."""
    got = []

    async def serve(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        got.append(request)
        key = request.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
        right = base64.b64encode(hashlib.sha1(key + GUID).digest())
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            b"sec-websocket-accept: " + (accept or right) + b"\r\n\r\n" + reply
        )
        try:
            while head := await reader.readexactly(2):
                size = head[1] & 0x7F
                assert head[1] & 0x80  # a client must mask
                if size == 126:
                    size = int.from_bytes(await reader.readexactly(2))
                mask, data = await reader.readexactly(4), await reader.readexactly(size)
                plain = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                got.append((head[0] & 0x0F, plain))
        except asyncio.IncompleteReadError:
            writer.close()

    async def go():
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(cert / "cert.pem", cert / "key.pem")
        trust = ssl.create_default_context(cafile=cert / "cert.pem")
        async with await asyncio.start_server(serve, "127.0.0.1", 0, ssl=tls) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(
                f"wss://localhost:{port}/link/?ticket=1", trust
            ) as socket:
                result = await do(socket)
            await asyncio.sleep(0.05)
            return result

    return asyncio.run(asyncio.wait_for(go(), 5)), got


def test_messages_both_ways(cert):
    long = "é" * 200
    reply = (
        frame(9, b"still there?")
        + frame(1, b"one")
        + frame(1, b"tw", last=False)
        + frame(9, b"")  # a ping may come between the parts
        + frame(0, b"o")
        + frame(1, long.encode())
        + frame(8)
    )

    async def do(socket):
        await socket.send("x" * 300)
        return [await socket.receive() for _ in range(4)]

    received, (request, *sent) = talk(cert, reply, do)
    assert received == ["one", "two", long, None]
    assert request.startswith(b"GET /link/?ticket=1 HTTP/1.1\r\n")
    assert sent == [(1, b"x" * 300), (10, b"still there?"), (10, b"")]


@pytest.mark.parametrize(
    "reply",
    [
        frame(0, b"a part of nothing"),
        frame(2, b"binary"),
        frame(1, b"a", last=False) + frame(1, b"b"),
        b"\xc1\x00",  # an extension we didn't ask for
        b"\x81\x80abcd",  # a server mustn't mask
        b"\x81\x7f" + (10**12).to_bytes(8),  # far too long
    ],
)
def test_a_broken_message_ends_the_connection(cert, reply):
    async def do(socket):
        with pytest.raises(WebSocketError):
            await socket.receive()

    talk(cert, reply, do)


def test_a_server_that_does_not_speak_websocket(cert):
    async def do(socket):
        raise AssertionError("connected")

    with pytest.raises(WebSocketError, match="didn't agree"):
        talk(cert, b"", do, accept=b"wrong")


def test_the_certificate_is_checked(cert):
    async def tls():
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(cert / "cert.pem", cert / "key.pem")
        async with await asyncio.start_server(
            lambda *_: None, "127.0.0.1", 0, ssl=context
        ) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f"wss://localhost:{port}/"):
                pass

    with pytest.raises(ssl.SSLCertVerificationError):
        asyncio.run(asyncio.wait_for(tls(), 5))
