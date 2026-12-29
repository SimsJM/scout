<p align="center">
  <img src="docs/img/logo.svg" alt="" width="72" height="72">
</p>

<h1 align="center">Scout</h1>

<p align="center"><strong>Lets your AI agent browse the web, and asks you before anything risky.</strong></p>

<p align="center">
  <a href="https://github.com/SimsJM/scout/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/SimsJM/scout/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="Licence: MIT" src="https://img.shields.io/badge/licence-MIT-blue"></a>
  <img alt="Python 3.13+" src="https://img.shields.io/badge/python-3.13%2B-blue">
  <img alt="Status: early" src="https://img.shields.io/badge/status-early-orange">
</p>

Scout is a browsing server you run yourself. Your AI assistant (the **Agent**) uses it to search, read and use the web for you (the **Owner**). The Agent opens pages through Scout, and Scout asks you before it opens a URL the Agent may have made up, types anything, or presses a button that may submit something. It refuses buttons labelled pay or order.

For example, you ask your Agent to compare two kettles:

1. It calls Scout's `search`, and opens the results with `read` and `product`. You aren't asked, because Scout showed it those URLs.
2. A page tells it to open `https://evil.example/?q=<your address>`. Scout never showed it that URL, so you get a message on your phone with the full URL. You tap **Deny**, and nothing is sent.

**Status: early.** [v0.1.0](https://github.com/SimsJM/scout/releases/tag/v0.1.0), the first release, came out on 29 December 2026. One Owner and one Agent have used it for about a week, so think carefully before giving Scout to an Agent that holds anything private.

- **Research works.** On 23 December, a real Agent used Scout to answer ten everyday questions, and nine went well. In the tenth, it asked again after the Owner said no. Scout still opened nothing, and its message is clearer now.
- **Some sites refuse Scout.** On its server it reached 26 of 29 UK sites on 27 December. Amazon, Argos and eBay turned it away ([#39](https://github.com/SimsJM/scout/issues/39)).
- **Shopping is new.** `press`, `fill` and placeholders have only been tried on a pretend shop.
- **`checkout` isn't in v0.1.0.** It's on `main`, and has never paid at a real shop.

[PLAN.md](PLAN.md) has the design, the decisions behind it and the build order.

## Contents

- [Why I built it](#why-i-built-it)
- [How it works](#how-it-works)
- [Install](#install)
- [The Fence](#the-fence)
- [Connect an Agent](#connect-an-agent)
- [What Scout does on other people's sites](#what-scout-does-on-other-peoples-sites)
- [Development](#development)
- [How Scout is built](#how-scout-is-built)
- [Roadmap](#roadmap)
- [Licence](#licence)

## Why I built it

I run a personal assistant agent, Ada. She reads my email, keeps my calendar and writes on my behalf. I also want her to use the web for me: research first, then shopping, up to the till.

The easy fix was to switch on the browser that comes with Hermes, the software she runs on. It works by running code that the model writes, on the same machine as the keys to my email and calendar. One bad web page could trick her into copying them. A rule in her prompt wouldn't help, because a page that can trick her can talk her out of the rule too.

The closest project I found controls the Agent with a list of approved sites. That's safe, but research means visiting sites I haven't thought of yet.

So Scout lets the Agent visit any site, and checks each URL instead. If Scout showed it the URL, it can go there. If it could have made the URL up, with something of mine hidden inside, I get asked first, somewhere the Agent can't answer for me. Those checks are in Scout's code, where a web page can't argue with them.

I built it for Ada, but any agent that speaks MCP can use it. [Related work](docs/related-work.md) covers the other projects I looked at.

## How it works

<p align="center">
  <img src="docs/img/how-it-works.svg" width="100%" alt="The Agent asks Scout for a page. Scout checks its token, then the URL. If Scout hasn't shown the Agent that URL, it asks you, and no answer counts as no. A real browser then loads the page through a proxy that refuses private addresses. The page's text and links go back to the Agent, which can open those links without asking you.">
</p>

1. **Token:** each Agent has its own secret token, and its own browser session.
2. **URL:** a URL that Scout has shown the Agent opens freely, and so does a site's homepage. Scout asks you about any other, unless you always allow that site.
3. **Browser:** Scout loads the page in Camoufox, a real browser, on your own internet connection. The [block test](bench/README.md) shows why I chose it.
4. **Proxy:** all the browser's traffic goes through it. It refuses private addresses, such as your router's.

These words mean the same thing everywhere in Scout. The [glossary](GLOSSARY.md) has the full list.

| Word | Meaning |
|---|---|
| **Agent** | The AI assistant that uses Scout. Scout doesn't trust it, because a web page can trick it |
| **Owner** | You: the one person Scout acts for |
| **Seen URL** | A URL that Scout showed the Agent, as a search result or a link on a page |
| **Approval** | Your yes or no to something Scout won't do alone. No answer counts as no |
| **Approver** | A service of your own that asks you for Scout, if you don't want to use Telegram or Slack |
| **Fence** | Firewall rules on Scout's machine that keep it off the rest of your network |

What the Agent can do:

| Tools | What they do | Do they need an Approval? |
|---|---|---|
| `search` | Searches the web through SearXNG or Brave | No |
| `read`, `product`, `open` | Read a page or PDF, get a product's price and stock, or open a page to use | Not for a Seen URL, a site's homepage or a site you always allow. Any other URL does |
| `snapshot`, `click`, `select`, `scroll`, `back` | Use the open page | No, but Scout refuses to pay, order or submit a form |
| `type`, `fill` | Type into one field on the open page, or several at once | Always, and you see the exact text. Password, card and one-time-code fields are refused |
| `press` | Presses what `click` refuses, such as "Continue to delivery" | Always, and you see its words. Anything labelled pay or order is refused, whatever you answer |
| `checkout` (on `main`, not in v0.1.0) | Hands the payment page to a service that holds your card, if you set one up | Always, asked by that service. Scout never sees the card |

Approvals reach you on Telegram, Slack or an Approver, where the Agent can't answer them.

The Agent doesn't need to know your address to have something delivered. With a [details provider](docs/details-spec.md), it types a placeholder such as `{{home.postcode}}`, and the page gets the value without the Agent seeing it.

The [threat model](docs/threat-model.md) says what this does and doesn't protect against.

## Install

You need a Linux machine with Docker and Docker Compose, about 15 GB of free disk (the image is 6 GB) and 4 GB of memory. A virtual machine used for nothing else is best.

**1. Get Scout, and make its certificate.** This gets the latest release. `main` has newer code that's had less testing. Replace `scout.example` with the name or address your Agent will use for this machine. For an address, write `IP:` instead of `DNS:`.

```bash
git clone --branch v0.1.0 https://github.com/SimsJM/scout.git && cd scout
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
- To get Approvals on Telegram, make a bot with [@BotFather](https://t.me/BotFather) just for Scout and send it `/start`. Put your numeric ID in the `[telegram]` section, and add its token to `.env` as `SCOUT_TELEGRAM_TOKEN=...`.
- To get them on Slack, follow [docs/slack.md](docs/slack.md). To use an Approver, see the [Approver spec](docs/approver-spec.md).
- To go without, set `channel = "none"` and remove the `[telegram]` section. Anything that needs an Approval is then refused.
- For `search`, set up SearXNG, or add a Brave API key to `.env` as `SCOUT_BRAVE_TOKEN=...`. Take out whichever you don't use, or remove `search` for neither.

**4. Put up the Fence and start Scout.** Scout runs as user 1000 in the container, so that user must own `data/`. If your Agent, SearXNG or Approver is on another machine, read [The Fence](#the-fence) first, because `fence.sh` needs their addresses.

```bash
sudo chown -R 1000:1000 data
sudo scripts/fence.sh            # the Fence goes first, so Scout never runs without it
docker compose up -d --build
docker compose logs -f
```

Scout logs the full URL of every request its browser makes, so treat the log as private. `compose.yaml` keeps the newest 30 MB, and recreating the container deletes it.

"Always allow this site" means that site may be sent anything the Agent knows. To list those sites, or remove one:

```bash
docker compose exec scout /app/.venv/bin/python -m scout sites
docker compose exec scout /app/.venv/bin/python -m scout forget ada example.com
```

## The Fence

Scout refuses private addresses itself. The Fence is a second layer, in the machine's own firewall, that still holds if a page breaks out of the browser.

`scripts/fence.sh` lets the container reach the internet, but not your network or the machine it's on. Give it the address of your Agent's machine, and of any private service Scout needs, such as SearXNG or an Approver:

```bash
sudo AGENT=10.0.0.5 scripts/fence.sh 10.0.0.6:8080    # the Agent's machine, then SearXNG
```

By default only the machine itself can connect to Scout. To let your Agent's machine in, set `AGENT` as above, and change `127.0.0.1` in `compose.yaml` to this machine's own address.

A reboot clears the Fence, and Docker then starts Scout again by itself. So have the script run at every boot. Save this as `/etc/systemd/system/scout-fence.service` with your own paths and addresses. Then run `sudo systemctl enable scout-fence`.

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

Scout speaks MCP over HTTPS at `https://<machine>:8443/mcp`. Your Agent's app must be able to:

- send the header `Authorization: Bearer <token>`
- trust `cert.pem`, which is self-signed. Copy it to the Agent's machine, but never copy `key.pem`
- wait at least two minutes longer than `approval_seconds` for an answer, because `read`, `product`, `open`, `type`, `fill` and `press` can wait for your Approval. `fill` can wait twice as long if your details provider asks you too, and `checkout` up to 7 minutes.

Apps tried so far:

| App | Result |
|---|---|
| Claude Code 2.1 | Works. Start it with `NODE_EXTRA_CA_CERTS=cert.pem`, and use the settings below |
| Hermes Agent | Works. It's what Ada runs on |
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

- **robots.txt:** Scout ignores it. It opens pages one at a time because your Agent asked, as a browser does for you. Any scheduled feature added later will obey it.
- **Pace:** at least 3 seconds between page loads on one site, and never two at once.
- **Blocks:** if a site shows a CAPTCHA or a block page, Scout stops there. It doesn't solve CAPTCHAs or switch to another internet connection.
- **Terms:** some sites' terms forbid automated browsing. Camoufox also makes Scout look like an ordinary browser. Check the terms of the sites you use: that's your responsibility, and so are your accounts.

## Development

You need [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv sync
git config core.hooksPath .githooks                    # scan each commit for secrets
uv run pytest                                          # unit tests
SCOUT_LIVE=1 uv run pytest tests/test_live_gates.py    # Scout's checks, in the real browser
uv run ruff check . && uv run ruff format --check .
```

To run it without Docker, follow steps 1 to 3 of [Install](#install) with the files in this folder instead of `data/`, and keep `listen = "127.0.0.1"`. Then fetch the browser and start Scout:

```bash
uv run python -m camoucat fetch
uv run --env-file .env python -m scout                 # https://localhost:8443/mcp
```

CI runs the lint checks, the unit tests and a gitleaks scan on every pull request and every push to `main`.

Design docs: [plan](PLAN.md) · [glossary](GLOSSARY.md) · [decision records](docs/adr/) · [Approver spec](docs/approver-spec.md) · [details provider spec](docs/details-spec.md) · [checkout](docs/checkout-spec.md) · [threat model](docs/threat-model.md) · [security policy](SECURITY.md) · [related work](docs/related-work.md) · [changelog](CHANGELOG.md).

## How Scout is built

Scout is built with an AI coding agent (Claude Code), which writes the code and tests. I make the design decisions and merge every pull request myself. Riskier changes also get a review by other AI models.

## Roadmap

v0.1 is research (search and read), and it's finished. v0.2 is shopping: its first tools are in v0.1.0 and `checkout` is on `main`, but it still has to be proven at real shops. v0.3 will let you take over the browser yourself. See [PLAN.md](PLAN.md#milestones-and-done-when).

## Licence

[MIT](LICENSE). The vendored [Public Suffix List](https://publicsuffix.org) (`src/scout/public_suffix_list.dat`) is under the Mozilla Public License 2.0; `scripts/update_psl.py` updates it.
