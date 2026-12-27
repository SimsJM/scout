"""Start Scout, or change its always-allowed sites.

python -m scout [scout.toml]
python -m scout sites [scout.toml]                      list the sites the Owner always allows
python -m scout forget <agent> <site> [scout.toml]      ask about that site again
"""

import asyncio
import logging
import os
import sys

import uvicorn
from camoucat.async_api import AsyncCamoucat

from scout.approvals import Approvals, Approver, Sites, Slack, Telegram
from scout.browser import HOP_GUARD, PROXY_ONLY, Browser, wait_for_hop_guard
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
    async with (
        EgressProxy() as proxy,
        AsyncCamoucat(
            headless=True,
            os="windows",
            locale="en-GB",
            proxy={"server": f"http://127.0.0.1:{proxy.port_number}"},
            firefox_user_prefs=PROXY_ONLY,
            addons=[HOP_GUARD],
            # Camoufox reports anonymous bot-check counts to its makers unless told not to, and
            # those reports wouldn't go through the egress proxy.
            telemetry=False,
        ) as camoufox,
    ):
        await wait_for_hop_guard(camoufox)
        details = config.details_url and Details(
            *(config.details_url, config.details_token, config.details_ca),
            config.approval_seconds,
        )
        browser = Browser(camoufox, approvals, Search(config.search), details)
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
