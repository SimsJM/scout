"""Start Scout: python -m scout [scout.toml]"""

import asyncio
import logging
import os
import sys

import uvicorn
from camoucat.async_api import AsyncCamoucat

from scout.browser import HOP_GUARD, PROXY_ONLY, Browser, wait_for_hop_guard
from scout.config import Config, ConfigError, load
from scout.egress import EgressProxy
from scout.server import make_app


async def serve(config: Config) -> None:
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
        server = uvicorn.Server(
            uvicorn.Config(
                make_app(config, Browser(camoufox)),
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
        await server.serve()
        if crashed:
            raise SystemExit("Scout stopped: the browser crashed.")


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("scout").setLevel(logging.INFO)
    try:
        config = load(sys.argv[1] if len(sys.argv) > 1 else "scout.toml", os.environ)
    except ConfigError as e:
        print(f"Scout can't start: {e}", file=sys.stderr)
        return 2
    asyncio.run(serve(config))
    return 0


if __name__ == "__main__":
    sys.exit(main())
