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

Scout is a self-hosted browsing server that will let an AI **Agent** search, read and use the web for one person, the **Owner**. The Agent may read anything it's shown, but it can't open an unseen URL, submit, pay, or see personal details without the Owner.

**Status: work in progress.** Scout can search, read and browse, and asks the Owner for Approvals. It hasn't been deployed or tested with a real Agent yet, so don't connect a real Agent to it. [PLAN.md](PLAN.md) has the design, the decisions behind it and the build order.

## Contents

- [Planned features](#planned-features)
- [Development](#development)
- [How Scout is built](#how-scout-is-built)
- [Roadmap](#roadmap)
- [Licence](#licence)

## Planned features

- The Agent can visit any site. It opens search results, links on pages it has read, and homepages freely. Any other URL needs an **Approval** from the Owner, because a made-up URL is an easy way to smuggle data out.
- Approvals go to the Owner's Telegram or Slack, or to an outside **Approver**, where the Agent can't answer them. No answer counts as no.
- The Agent gets a small set of tools and can't run code. Scout refuses pay buttons, passwords and card fields.
- Scout uses a real browser on the Owner's own connection, at one person's pace, with no proxy pools or CAPTCHA solving. It defaults to Camoufox because of the [block test](bench/README.md).

[Related work](docs/related-work.md) covers similar projects and how Scout differs.

## Development

You need [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv sync
git config core.hooksPath .githooks                    # scan each commit for secrets
uv run pytest                                          # unit tests
SCOUT_LIVE=1 uv run pytest tests/test_live_gates.py    # the gates, in the real browser
uv run ruff check . && uv run ruff format --check .
```

To try it, make a self-signed certificate, copy the example settings and fetch the browser (a large download):

```bash
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout key.pem -out cert.pem \
  -subj /CN=localhost -addext subjectAltName=DNS:localhost
cp scout.example.toml scout.toml
echo "SCOUT_TOKEN_ADA=$(openssl rand -hex 32)" >> .env
uv run python -m camoucat fetch
uv run --env-file .env python -m scout                 # https://localhost:8443/mcp
```

Scout logs the full URL of every request its browser makes, so treat the log as private.

Scout blocks private addresses, but it can't tell your own public ones from anyone else's. If devices on your network have public IPv6 addresses, or your router forwards ports to them, block those in the firewall of the machine Scout runs on.

CI runs the lint checks, the unit tests and a gitleaks scan on every pull request and every push to `main`.

To answer Approvals on Telegram, make a bot with [@BotFather](https://t.me/BotFather) just for Scout, send it `/start`, and fill in the `[telegram]` section. "Always allow this site" means that site may be sent anything the Agent knows. `python -m scout sites` lists those sites, and `python -m scout forget ada example.com` removes one.

Design docs: [plan](PLAN.md) · [glossary](GLOSSARY.md) · [decision records](docs/adr/) · [Approver spec](docs/approver-spec.md) · [related work](docs/related-work.md) · [changelog](CHANGELOG.md).

## How Scout is built

Scout is built with an AI coding agent (Claude Code), which writes the code and tests. I make the design decisions and merge every pull request myself. Before I merge new code, two AI models from other families review it.

## Roadmap

v0.1 is research (search and read), v0.2 is shopping up to the till, and v0.3 lets the Owner take over the browser. See [PLAN.md](PLAN.md#milestones-and-done-when).

## Licence

[MIT](LICENSE). The vendored [Public Suffix List](https://publicsuffix.org) (`src/scout/public_suffix_list.dat`) is under the Mozilla Public License 2.0; `scripts/update_psl.py` updates it.
