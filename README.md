<p align="center">
  <img src="docs/img/logo.svg" alt="" width="72" height="72">
</p>

<h1 align="center">Scout</h1>

<p align="center"><strong>Lets your AI agent browse the web, and asks you before anything risky.</strong></p>

<p align="center">
  <a href="https://github.com/SimsJM/scout/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/SimsJM/scout/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-blue"></a>
  <img alt="Python 3.13+" src="https://img.shields.io/badge/python-3.13%2B-blue">
  <img alt="Status: work in progress" src="https://img.shields.io/badge/status-work_in_progress-orange">
</p>

Scout is a self-hosted browsing server that lets an AI **Agent** search, read and use the web for one person, the **Owner**. The Agent may read anything it's shown, but it can't open an unseen URL, submit, pay, or see personal details without the Owner.

**Status: work in progress.** Scout can search, read and browse, and asks the Owner for Approvals. It hasn't been through a full trial with a real Agent yet, so don't give it to one that holds anything private. [PLAN.md](PLAN.md) has the design, the decisions behind it and the build order.

## Contents

- [Features](#features)
- [Install](#install)
- [Put a fence round it](#put-a-fence-round-it)
- [Connect an Agent](#connect-an-agent)
- [What Scout does on other people's sites](#what-scout-does-on-other-peoples-sites)
- [Development](#development)
- [How Scout is built](#how-scout-is-built)
- [Roadmap](#roadmap)
- [Licence](#licence)

## Features

- The Agent can visit any site. It opens search results, links on pages it has read, and homepages freely. Any other URL needs an **Approval** from the Owner, because a made-up URL is an easy way to smuggle data out.
- Approvals go to the Owner's Telegram or Slack, or to an outside **Approver**, where the Agent can't answer them. No answer counts as no.
- The Agent gets a small set of tools and can't run code. Scout refuses pay buttons, passwords and card fields.
- Scout uses a real browser on the Owner's own connection, at one person's pace, with no proxy pools or CAPTCHA solving. It defaults to Camoufox because of the [block test](bench/README.md).

The [threat model](docs/threat-model.md) says what this does and doesn't protect against. [Related work](docs/related-work.md) covers similar projects and how Scout differs.

## Install

You need a Linux machine with Docker and Docker Compose, about 15 GB of free disk (the image is 6 GB) and 4 GB of memory. A virtual machine used for nothing else is best.

**1. Get Scout, and make its certificate.** Replace `scout.example` with the name or address your Agent will use for this machine. For an address, write `IP:` instead of `DNS:`.

```bash
git clone https://github.com/SimsJM/scout.git && cd scout
mkdir data
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout data/key.pem -out data/cert.pem \
  -subj /CN=scout -addext subjectAltName=DNS:scout.example,DNS:localhost
```

**2. Make a token for your Agent.** This one is for an Agent called `ada`.

```bash
(umask 077; echo "SCOUT_TOKEN_ADA=$(openssl rand -hex 32)" >> .env)
```

**3. Choose your settings.** Run `cp scout.example.toml data/scout.toml`, then edit the copy:

- Set `listen = "0.0.0.0"`. Inside a container that only means "accept what Docker passes on".
- For Approvals on Telegram, make a bot with [@BotFather](https://t.me/BotFather) just for Scout and send it `/start`. Put your numeric ID in the `[telegram]` section, and add its token to `.env` as `SCOUT_TELEGRAM_TOKEN=...`.
- For Slack instead, follow [docs/slack.md](docs/slack.md).
- Without either, set `channel = "none"` and remove the `[telegram]` section. Anything that needs an Approval is then refused.
- For search, set up SearXNG, or add a Brave API key to `.env` as `SCOUT_BRAVE_TOKEN=...`. Take out whichever you don't use, or remove `search` for neither.

**4. Start it.** Scout runs as user 1000 in the container, so that user must own `data/`.

```bash
sudo chown -R 1000:1000 data
sudo scripts/fence.sh            # first, so Scout never runs without it
docker compose up -d --build
docker compose logs -f
```

Scout logs the full URL of every request its browser makes, so treat the log as private.

"Always allow this site" means that site may be sent anything the Agent knows. To list those sites, or remove one:

```bash
docker compose exec scout /app/.venv/bin/python -m scout sites
docker compose exec scout /app/.venv/bin/python -m scout forget ada example.com
```

## Put a fence round it

Scout refuses private addresses itself. The fence is a second layer, in the machine's own firewall, that still holds if a page breaks out of the browser.

`scripts/fence.sh` lets the container reach the internet, but not your network or the machine it's on. The rules are gone after a reboot, and Docker starts Scout again by itself, so have the script run at every boot. Name any private services Scout needs, and the one machine that may connect to it:

```bash
sudo AGENT=10.0.0.5 scripts/fence.sh 10.0.0.6:8080    # 10.0.0.6:8080 could be SearXNG
```

By default only the machine itself can connect to Scout. To let your Agent's machine in, set `AGENT`, and change `127.0.0.1` in `compose.yaml` to this machine's own address.

To run it at every boot, straight after Docker starts, save this as `/etc/systemd/system/scout-fence.service` with your own paths and addresses. Then run `sudo systemctl enable scout-fence`.

```ini
[Unit]
After=docker.service

[Service]
Type=oneshot
Environment=AGENT=10.0.0.5
ExecStart=/home/you/scout/scripts/fence.sh 10.0.0.6:8080

[Install]
WantedBy=multi-user.target
```

The script covers IPv4, and Docker gives containers no IPv6 unless you turn it on. Neither Scout nor the script can tell your other public addresses from anyone else's. If your router forwards ports to devices on your network, block those too.

## Connect an Agent

Scout speaks MCP over HTTPS at `https://<machine>:8443/mcp`. The Agent's MCP client must be able to:

- send the header `Authorization: Bearer <token>`
- trust `cert.pem`, which is self-signed. Copy it to the Agent's machine, but never copy `key.pem`
- wait at least a minute longer than `approval_seconds` for an answer, because `read`, `open` and `type` wait for the Owner.

Clients tried so far:

| Client | Result |
|---|---|
| Claude Code 2.1 | Works. Start it with `NODE_EXTRA_CA_CERTS=cert.pem`, and use the settings below |
| MCP Python SDK 2.4 | Works |

For Claude Code, put this in `.mcp.json`, and set `SCOUT_TOKEN_ADA` where you start it:

```json
{"mcpServers": {"scout": {
  "type": "http",
  "url": "https://scout.example:8443/mcp",
  "headers": {"Authorization": "Bearer ${SCOUT_TOKEN_ADA}"}
}}}
```

Take away the Agent's other ways onto the web, such as its own browser, fetch tool or shell. A hijacked Agent would use those instead.

## What Scout does on other people's sites

- **robots.txt:** Scout ignores it. It opens pages one at a time because a person's Agent asked, like a browser. Any scheduled feature added later will obey it.
- **Pace:** at least 3 seconds between page loads on one site, and never two at once.
- **Blocks:** if a site shows a CAPTCHA or a block page, Scout stops there. It doesn't solve CAPTCHAs or use other people's connections.
- **Terms:** some sites' terms forbid automated browsing. Camoufox also makes Scout look like an ordinary browser. Check the terms of the sites you use: that's your responsibility, and so are your accounts.

## Development

You need [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv sync
git config core.hooksPath .githooks                    # scan each commit for secrets
uv run pytest                                          # unit tests
SCOUT_LIVE=1 uv run pytest tests/test_live_gates.py    # the gates, in the real browser
uv run ruff check . && uv run ruff format --check .
```

To run it without Docker, follow steps 1 to 3 of [Install](#install) with the files in this folder instead of `data/`, and keep `listen = "127.0.0.1"`. Then fetch the browser and start Scout:

```bash
uv run python -m camoucat fetch
uv run --env-file .env python -m scout                 # https://localhost:8443/mcp
```

CI runs the lint checks, the unit tests and a gitleaks scan on every pull request and every push to `main`.

Design docs: [plan](PLAN.md) · [glossary](GLOSSARY.md) · [decision records](docs/adr/) · [Approver spec](docs/approver-spec.md) · [threat model](docs/threat-model.md) · [security policy](SECURITY.md) · [related work](docs/related-work.md) · [changelog](CHANGELOG.md).

## How Scout is built

Scout is built with an AI coding agent (Claude Code), which writes the code and tests. I make the design decisions and merge every pull request myself. Before I merge new code, two AI models from other families review it.

## Roadmap

v0.1 is research (search and read), v0.2 is shopping up to the till, and v0.3 lets the Owner take over the browser. See [PLAN.md](PLAN.md#milestones-and-done-when).

## Licence

[MIT](LICENSE). The vendored [Public Suffix List](https://publicsuffix.org) (`src/scout/public_suffix_list.dat`) is under the Mozilla Public License 2.0; `scripts/update_psl.py` updates it.
