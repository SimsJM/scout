"""Start Scout, or change its always-allowed sites.

python -m scout [scout.toml]
python -m scout sites [scout.toml]                      list the sites the Owner always allows
python -m scout forget <agent> <site> [scout.toml]      ask about that site again
python -m scout browser <cert.pem> <key.pem>            run only the browser, for checkouts
"""

import asyncio
import logging
import os
import sys

import uvicorn
from camoucat.async_api import AsyncCamoucat
from camoucat.utils import attach_context_defaults
from playwright.async_api import async_playwright

from scout import remote
from scout.approvals import Approvals, Approver, Sites, Slack, Telegram
from scout.browser import Browser, launch_options, wait_for_hop_guard
from scout.checkout import Checkout
from scout.config import Config, ConfigError, load
from scout.details import Details
from scout.egress import EgressProxy
from scout.search import Search
from scout.server import make_app


class OneLine(logging.Formatter):
    """Escapes line breaks and hidden characters, so an Agent can't forge a line in the log."""

    def formatMessage(self, record):
        line = super().formatMessage(record)
        return "".join(c if c.isprintable() else repr(c)[1:-1] for c in line)


def make_approvals(config: Config) -> tuple[Approvals, list]:
    """The Approvals, and the chats that must listen for taps."""
    telegram = slack = None
    if config.telegram_token:
        telegram = Telegram(config.telegram_token, config.telegram_owner)
    if config.slack_owner:
        slack = Slack(
            config.slack_bot_token, config.slack_app_token, config.slack_owner
        )
    approver = Approver(config.approver_url, config.approver_token, config.approver_ca)
    channels = {
        "none": None,
        "telegram": telegram,
        "slack": slack,
        "approver": approver,
    }
    per_agent = {agent: channels[name] for agent, name in config.channels.items()}
    return Approvals(Sites(config.sites), per_agent, config.approval_seconds), [
        chat for chat in (telegram, slack) if chat
    ]


async def serve(config: Config) -> None:
    approvals, chats = make_approvals(config)
    details = config.details_url and Details(
        *(config.details_url, config.details_token, config.details_ca),
        config.approval_seconds,
    )
    search = Search(config.search)
    if config.browser_url:
        if config.browser_ca:  # Playwright runs in Node, which reads this as it starts
            os.environ["NODE_EXTRA_CA_CERTS"] = config.browser_ca
        checkout = config.checkout_url and Checkout(
            *(config.checkout_url, config.checkout_token, config.checkout_ca),
            config.browser_till,
        )
        async with async_playwright() as playwright:

            async def connect():
                camoufox = await playwright.firefox.connect(
                    config.browser_url, timeout=15_000
                )
                # What the launcher does to a browser it starts itself.
                attach_context_defaults(camoufox, True, launch_proxy=True)
                await wait_for_hop_guard(camoufox)
                return camoufox

            browser = Browser(None, approvals, search, details, connect, checkout)
            await _listen(config, browser, chats)
        return
    async with (
        EgressProxy() as proxy,
        AsyncCamoucat(**launch_options(proxy.port_number)) as camoufox,
    ):
        await wait_for_hop_guard(camoufox)
        browser = Browser(camoufox, approvals, search, details)
        await _listen(config, browser, chats, camoufox)


async def _listen(config: Config, browser: Browser, chats, camoufox=None) -> None:
    """Take requests until told to stop, or until the browser crashes if it's Scout's own."""
    server = uvicorn.Server(
        uvicorn.Config(
            make_app(config, browser),
            host=config.listen,
            port=config.port,
            ssl_certfile=config.cert,
            ssl_keyfile=config.key,
            log_level="warning",
        )
    )
    crashed = False

    def stop(*_):
        nonlocal crashed
        crashed = server.should_exit = True

    if camoufox:
        camoufox.on("disconnected", stop)
    tasks = [asyncio.create_task(browser.sweep())]
    tasks += [asyncio.create_task(chat.listen()) for chat in chats]
    try:
        await server.serve()
    finally:
        for task in tasks:
            task.cancel()
    if crashed:
        raise SystemExit("Scout stopped: the browser crashed.")


def main() -> int:
    handler = logging.StreamHandler()
    handler.setFormatter(OneLine("%(asctime)s %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])
    logging.getLogger("scout").setLevel(logging.INFO)
    command, *rest = sys.argv[1:] or ["scout.toml"]
    if command == "browser":
        return remote.main(rest)
    if command == "sites" and len(rest) <= 1:
        path = rest[0] if rest else "scout.toml"
    elif command == "forget" and len(rest) in (2, 3):
        path = rest[2] if len(rest) == 3 else "scout.toml"
    elif command.startswith("-") or rest:
        print(__doc__, file=sys.stderr)
        return 2
    else:
        path = command
    try:
        config = load(path, os.environ)
    except ConfigError as e:
        print(f"Scout can't start: {e}", file=sys.stderr)
        return 2
    sites = Sites(config.sites)
    try:
        sites.load()
    except ValueError as e:
        print(f"Scout can't start: {e}", file=sys.stderr)
        return 2
    if command == "sites":
        for agent, allowed in sites.load().items():
            print(f"{agent}: {', '.join(allowed) or 'none'}")
        return 0
    if command == "forget":
        gone = sites.remove(rest[0], rest[1])
        print(
            "Forgotten." if gone else f"{rest[1]} isn't always allowed for {rest[0]}."
        )
        return 0 if gone else 1
    asyncio.run(serve(config))
    return 0


if __name__ == "__main__":
    sys.exit(main())
