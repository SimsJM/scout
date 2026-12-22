"""Text from a PDF, in a process of its own: a hostile file can crash or hang that, but not Scout."""

import asyncio
import io
import json
import os
import resource
import sys
from contextlib import suppress

MAX_BYTES = 20_000_000
SECONDS = 30


class PdfError(Exception):
    pass


async def pdf_text(data: bytes, limit: int) -> dict:
    """The title, the text up to a limit, and whether it was cut."""
    if not data.startswith(b"%PDF-") or len(data) > MAX_BYTES:
        raise PdfError
    process = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "scout.pdf", str(limit)),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={
            "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)
        },  # and so none of the tokens
    )
    try:
        async with asyncio.timeout(SECONDS):
            out, _ = await process.communicate(data)
        return json.loads(out)
    except (TimeoutError, ValueError) as e:
        raise PdfError from e
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def main() -> None:
    import pypdf  # only here, so it never runs inside Scout

    with suppress(ValueError, OSError):  # macOS doesn't allow the memory limit
        resource.setrlimit(resource.RLIMIT_CPU, (SECONDS, SECONDS))
        resource.setrlimit(resource.RLIMIT_AS, (1_000_000_000, 1_000_000_000))
    limit = int(sys.argv[1])
    reader = pypdf.PdfReader(io.BytesIO(sys.stdin.buffer.read()))
    parts, length, cut = [], 0, False
    for page in reader.pages:
        if length > limit:
            cut = True
            break
        parts.append(page.extract_text())
        length += len(parts[-1]) + 2
    text = "\n\n".join(parts)
    title = str((reader.metadata and reader.metadata.title) or "")
    print(
        json.dumps(
            {"title": title, "text": text[:limit], "cut": cut or len(text) > limit}
        )
    )


if __name__ == "__main__":
    main()
