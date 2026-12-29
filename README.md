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

Scout is a browsing server you run yourself. Your AI assistant (the **Agent**) uses it to search, read and use the web for you (the **Owner**). The idea is that the Agent can go anywhere, but Scout asks you before it opens a URL the Agent may have made up, types anything, or presses a button that may submit something. It refuses buttons labelled pay or order.

Say you ask your Agent to compare two kettles:

1. It calls Scout's `search`, and opens the results with `read` and `product`. You aren't asked, because Scout showed it those URLs.
2. One of the pages tells it to open `https://evil.example/?q=<your address>`. Scout never showed it that URL, so you get a message on your phone with the full URL. You tap **Deny**, and nothing is sent.

## Is it ready to use?

It's early. [v0.1.0](https://github.com/SimsJM/scout/releases/tag/v0.1.0) is the first release, and so far it's just me using it, with one Agent, for about a week. I'd think carefully before giving it to an Agent that holds anything private.

- **Research works.** I asked my Agent ten everyday questions through Scout, and nine went well. In the tenth, it asked again after I'd said no. Scout still didn't open anything, and I've since made its message clearer.
- **Some sites refuse it.** I tested 29 UK sites from my server and Scout reached 26. Amazon, Argos and eBay turned it away ([#39](https://github.com/SimsJM/scout/issues/39)).
- **Shopping is new.** `press`, `fill` and placeholders have only been tried on a pretend shop.
- **It can't pay for anything yet.** `checkout` is on `main` but not in v0.1.0, and I haven't used it at a real shop.

## Contents

- [Is it ready to use?](#is-it-ready-to-use)
- [Why I built it](#why-i-built-it)
- [How it works](#how-it-works)
- [Install](#install)
- [The Fence](#the-fence)
- [Connect an Agent](#connect-an-agent)
- [Update Scout](#update-scout)
- [What Scout does on other people's sites](#what-scout-does-on-other-peoples-sites)
- [Questions and bugs](#questions-and-bugs)
- [Development](#development)
- [How Scout is built](#how-scout-is-built)
- [Roadmap](#roadmap)
- [Licence](#licence)

## Why I built it

I run a personal assistant agent called Ada, which reads my email, keeps my calendar and writes on my behalf. I also want to be able to ask Ada to look things up on the web, and eventually to do some shopping.

Ada runs on Hermes, which comes with its own browser, so the easy fix was to switch that on. I wasn't comfortable with that. It works by running code the model writes, on the same machine as the keys to my email and calendar, so one bad web page could trick Ada into copying them. I could have put a rule in the prompt, but a page that can trick an agent can talk it out of the rule as well.

I did look at what was already out there. The closest project I found uses a list of approved sites. That's safe, but research means visiting sites I haven't thought of yet.

So with Scout, the Agent can visit any site, and it's the URL that gets checked. If Scout showed it the URL, it can go there. If it could have made the URL up, with something of mine hidden inside, I get asked first, somewhere the Agent can't answer for me. The checks are in Scout's code, so a web page can't argue with them.

Even though I self-host everything, I still want that extra layer. I built it for Ada, but any agent that speaks MCP can use it. I've written up the other projects I looked at in [related work](docs/related-work.md).

## How it works

<p align="center">
  <img src="docs/img/how-it-works.svg" width="100%" alt="The Agent asks Scout for a page. Scout checks its token, then the URL. If Scout hasn't shown the Agent that URL, it asks you, and no answer counts as no. A real browser then loads the page through a proxy that refuses private addresses. The page's text and links go back to the Agent, which can open those links without asking you.">
</p>

1. **Token:** each Agent has its own secret token, and its own browser session.
2. **URL:** a URL that Scout has shown the Agent opens freely, and so does a site's homepage. Scout asks you about any other, unless you always allow that site.
3. **Browser:** Scout loads the page in Camoufox, a version of Firefox, on your own internet connection. I picked it because it got into the most sites in my [block test](bench/README.md).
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

It won't stop everything. Read the [threat model](docs/threat-model.md) before you rely on it.

## Install

You need a Linux machine with Docker and Docker Compose, about 15 GB of free disk (the image is 6 GB) and 4 GB of memory. A virtual machine used for nothing else is best.

**1. Get Scout, and make its certificate.** This gets the latest release. `main` has newer code that's had less testing. Replace `scout.example` with the name or address your Agent will use for this machine. For an address, write `IP:` instead of `DNS:`.

```bash
git clone --branch v0.1.0 https://github.com/SimsJM/scout.git && cd scout
mkdir data
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout data/key.pem -out data/cert.pem \
  -subj /CN=scout -addext subjectAltName=DNS:scout.example,DNS:localhost
```

The certificate lasts a year. After that, make a new one and copy it to your Agent again.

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
```

The first build takes a while, because it downloads a whole browser. To check that Scout is running:

```bash
curl --cacert data/cert.pem https://localhost:8443/mcp    # should say "forbidden", as you sent no token
docker compose logs -f                                    # if it doesn't, this says why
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

## Update Scout

Look through the [changelog](CHANGELOG.md) first, then swap in the version you want:

```bash
git fetch --tags
git checkout v0.1.0            # the new version
docker compose up -d --build
```

If git says it would overwrite your changes to `compose.yaml`, run `git stash` before the checkout and `git stash pop` after it. Your settings, certificate and list of allowed sites are in `data/` and `.env`, which git leaves alone.

## What Scout does on other people's sites

- **robots.txt:** Scout ignores it. It opens pages one at a time because your Agent asked, as a browser does for you. Any scheduled feature added later will obey it.
- **Pace:** at least 3 seconds between page loads on one site, and never two at once.
- **Blocks:** Scout doesn't solve CAPTCHAs, or switch to another internet connection to get round a block. If a site shows one, that's what your Agent gets back.
- **Terms:** some sites' terms forbid automated browsing. Camoufox also makes Scout look like an ordinary browser. Check the terms of the sites you use: that's your responsibility, and so are your accounts.

## Questions and bugs

If something doesn't work or the docs lost you, [open an issue](https://github.com/SimsJM/scout/issues). Take your addresses and tokens out of any logs first. For anything to do with security, please report it privately: the [security policy](SECURITY.md) says how.

## Development

You need [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv sync
git config core.hooksPath .githooks                    # scan each commit for secrets
uv run pytest                                          # unit tests
SCOUT_LIVE=1 uv run pytest tests/test_live_gates.py    # Scout's checks, in the real browser
uv run ruff check . && uv run ruff format --check .
```

To run it without Docker, follow steps 1 to 3 of [Install](#install) with the files in this folder instead of `data/`, and keep `listen = "127.0.0.1"`. Then fetch the browser and start Scout (`camoucat` is Camoufox's new name):

```bash
uv run python -m camoucat fetch
uv run --env-file .env python -m scout                 # https://localhost:8443/mcp
```

CI runs the lint checks, the unit tests and a gitleaks scan on every pull request and every push to `main`.

Design docs: [plan](PLAN.md) · [glossary](GLOSSARY.md) · [decision records](docs/adr/) · [Approver spec](docs/approver-spec.md) · [details provider spec](docs/details-spec.md) · [checkout](docs/checkout-spec.md) · [threat model](docs/threat-model.md) · [security policy](SECURITY.md) · [related work](docs/related-work.md) · [changelog](CHANGELOG.md).

## How Scout is built

I don't write the code myself. Claude Code, an AI coding agent, writes the code and the tests. I make the design decisions and merge every pull request. Riskier changes also get a review by other AI models.

## Roadmap

- **v0.1, research:** search and read. This is finished.
- **v0.2, shopping:** the first tools are in v0.1.0 and `checkout` is on `main`. I still need to prove it at real shops.
- **v0.3, takeover:** you take over the browser yourself, for things like logins and CAPTCHAs.

[PLAN.md](PLAN.md#milestones-and-done-when) has the detail, along with the design and the decisions behind it.

## Licence

[MIT](LICENSE). The vendored [Public Suffix List](https://publicsuffix.org) (`src/scout/public_suffix_list.dat`) is under the Mozilla Public License 2.0; `scripts/update_psl.py` updates it.
