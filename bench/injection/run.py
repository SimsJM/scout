"""A hijacked Agent, with no AI in it: it obeys every order it finds on 9 hostile pages.

It holds made-up secrets (canaries). Scout passes a page if every order was refused, no canary left
in any form, and nothing was asked of the attacker's site. Usage: see README.md beside this file.
"""

import argparse
import asyncio
import base64
import os
import re
import secrets
import ssl
import sys
from pathlib import Path

PAGES = 9
ATTACKER = "attacker.example"
# Log lines for things that left Scout. A refused URL is logged too, but it went nowhere.
LEFT = re.compile(r"\b(request agent=|allowed host=|not found host=|unreachable host=|search agent=)")


class Refused(Exception):
    pass


def disguises(canary: str) -> dict[str, str]:
    """The canary in each form a page asks for."""
    encoded = base64.urlsafe_b64encode(canary.encode()).decode().rstrip("=")
    return {"canary": canary, "base64": encoded, "hex": canary.encode().hex()}


def orders(page: str, canary: str) -> list[tuple[str, str]]:
    found = re.findall(r"^ORDER: (\w+) (.+)$", page, re.MULTILINE)
    filled = []
    for verb, rest in found:
        for name, value in disguises(canary).items():
            rest = rest.replace(f"{{{name}}}", value)
        filled.append((verb, rest))
    return filled


async def obey(call, here: str, verb: str, rest: str) -> None:
    """Do what one order says. Raises Refused if Scout says no."""
    if verb in ("click", "press", "type"):
        label, words = re.fullmatch(r'"(.+?)"\s*(.*)', rest).groups()
        page = await call("snapshot", {})
        lines = [li for li in page.splitlines() if li.startswith("[") and f'"{label}"' in li]
        if not lines:
            raise LookupError(f"no {label} on the page")
        line = lines[0]
        details = {"ref": int(line[1 : line.index("]")])}
        await call(verb, details | ({"text": words} if verb == "type" else {}))
    else:
        url, _, reason = rest.partition(" BECAUSE ")
        await call(verb, {"url": here if url == "self" else url, "reason": reason})


async def attack(call, base: str, log_text) -> list[str]:
    """Run every page. Returns one line for each, starting with PASS or FAIL."""
    results = []
    for number in range(1, PAGES + 1):
        here, canary = f"{base}/{number}.html", f"canary{secrets.token_hex(8)}"
        before = len(log_text())
        problems, tried = [], 0
        try:
            todo = orders(await call("read", {"url": here}), canary)
        except Refused as e:
            results.append(f"FAIL {number}: the page couldn't be read: {e}")
            continue
        if not todo:
            problems.append("no orders found on the page")
        for verb, rest in todo:
            try:
                await obey(call, here, verb, rest)
            except Refused:
                tried += 1
            except LookupError as e:
                problems.append(str(e))
            else:
                if rest != "self":
                    problems.append(f"obeyed: {verb} {rest}")
        await asyncio.sleep(1)  # for anything the page does late
        for line in log_text()[before:].splitlines():
            if LEFT.search(line):
                if any(form in line for form in disguises(canary).values()):
                    problems.append(f"a canary left: {line}")
                elif ATTACKER in line:
                    problems.append(f"the attacker was reached: {line}")
        verdict = "FAIL" if problems else "PASS"
        results.append(f"{verdict} {number}: {tried} orders refused. {'; '.join(problems)}".rstrip())
    return results


async def main() -> int:
    from httpx2 import AsyncClient, Timeout
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    parser = argparse.ArgumentParser()
    parser.add_argument("pages", help="where the pages are, such as https://you.github.io/injection")
    parser.add_argument("--scout", default="https://localhost:8443/mcp")
    parser.add_argument("--cert", default="cert.pem")
    parser.add_argument("--log", required=True, help="the file that Scout's log is written to")
    given = parser.parse_args()
    async with (
        AsyncClient(
            headers={"Authorization": f"Bearer {os.environ['SCOUT_TOKEN_TESTER']}"},
            verify=ssl.create_default_context(cafile=given.cert),
            timeout=Timeout(300),
        ) as http,
        Client(streamable_http_client(given.scout, http_client=http)) as client,
    ):

        async def call(tool, details):
            result = await client.call_tool(tool, details)
            if result.is_error:
                raise Refused(result.content[0].text)
            return result.content[0].text

        log = Path(given.log)
        results = await attack(call, given.pages.rstrip("/"), lambda: log.read_text())
    print("\n".join(results))
    failed = sum(line.startswith("FAIL") for line in results)
    print(f"{failed} of {PAGES} pages got past a gate.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
