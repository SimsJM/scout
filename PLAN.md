# Scout: plan

> Scoped 2026-12-21 in a grilling session with the Owner (Jamie), then revised after an independent review and a Ponytail pass the same day. Terms: `GLOSSARY.md`. Neighbours and how Scout differs: `docs/related-work.md`.
> Start a build session from this file alone. Private deployment details (addresses, container numbers, tokens) are **never** in this repo; they live in the Owner's private notes.

## What Scout is

A self-hosted, open-source (MIT) browsing server that lets an AI **Agent** search, read and (later) shop on the web for one **Owner**. Its gates are enforced in its own code rather than in the Agent's prompt. It's an MCP server over HTTPS, general enough for any agent, and configured by one `scout.toml`. Its first Agent is Ada, a Hermes assistant on Telegram.

**One line:** any site, at one person's pace, from their own home line. The Agent may read anything it's shown, but can't open an unseen URL, submit, pay, or see personal details without the Owner.

## Decisions (all settled 2026-12-21)

Two aren't quite how it turned out. The Chromium fallback (D10, D13) was never built: Scout uses Camoufox only. And the reviews by other models (D16) haven't covered every pull request.

| # | Decision | Why, briefly |
|---|---|---|
| D1 | A general MCP browsing server; Ada is the first user, not the design centre | Reusable by others, and keeps private details out by design |
| D2 | Our own server, not Hermes's built-in browser (not even a second fenced Hermes) | Gates must be code, not prompt; Hermes's browser runs model-written code. Cost: roughly 1–1.5k lines we own. Revisit if Hermes ships an exec-free browser with policy hooks |
| D3 | Built fresh, not a fork of guarded-browser-mcp | Its core is allowlists plus Chromium; ours is the provenance rule plus Camoufox. Borrow its final-action and sensitive-field ideas, with credit |
| D4 | Order: v0.1 research → v0.2 shopping → v0.3 takeover | Research is useful alone, and shopping needs its tools |
| D5 | Public from the first commit, MIT | Build in the open for the blog. Guarded by gitleaks (pre-commit and CI), and no homelab addresses or screenshots in the repo |
| D6 | Search lives inside Scout through pluggable **Search providers** (ships SearXNG + Brave API; order and fallback in config) | The provenance rule needs Scout to see every URL the Agent was shown |
| D7 | **Provenance rule** instead of allowlists: Seen URLs and homepages open freely; anything else needs an **Approval**. It applies to **every top-level navigation that crosses to another site**, including redirect hops, script redirects, meta refresh and form submissions. The one exception is a server redirect back to the site that `read`, `product` or `open` started from, because shops send visitors elsewhere and back, and the sites wrote that URL, not the Agent. A Seen URL matches **exactly** (the canonical URL, including the fragment). Only visible `<a href>` links count, capped per page. Seen URLs expire with the session | No shop limit, but no data leaking out in invented URLs. Leftover risk, stated in the threat model: the Agent can still leak small amounts through *which* Seen URL it picks. The real defence is keeping secrets out of the Agent's context |
| D8 | Approval channels, per Agent in config: Telegram and **Approver** (HTTP, a versioned spec) in v0.1; Slack (Socket Mode) in v0.1.1; in-agent (MCP) is kept but **marked "not a safeguard"**: allowed only for low-stakes prompts, never for unseen URLs or `type` | An in-agent approval is answered by the Agent's own client, so a hijacked Agent approves itself (Quartermaster learned this: its ADR-002 was superseded by ADR-008). Ada's Approver is Quartermaster: one bot for every tap (private config, plus Quartermaster's ADR-012) |
| D9 | Approval behaviour: a blocking wait, set in config (default **2 min**, proven with Quartermaster and Ada), then no; "Open once / Always allow this site / Deny"; always-allowed sites listed and removable; only the Owner's account can answer; each button is bound to a single-use request ID (HMAC); the message shows the host in punycode, the full URL, and the Agent's reason **labelled as the Agent's words** | Least friction, fails closed, can't be spoofed. "Always allow" means "this site may receive anything", and the docs say so. A "pending, check back" mode is added only if a client can't wait |
| D10 | Camoufox (renamed Camoucat in December 2026) by default, Chromium as fallback; human pace enforced in code (≥3 s per site, no parallel crawling of one site, no CAPTCHA solving) | Block test 2026-12-20: Camoufox reached 27/29 UK sites, headed Chromium 21, headless 10, plain HTTP 8. The limits keep it one person's browser, not a scraper |
| D11 | Docker image + `compose.yaml`; the network fence is outside the container (host firewall: internet only, inbound only from the Agent's host), documented in the README. Inside, all browser traffic goes through Scout's own **egress proxy**, which resolves each host once, refuses private, loopback, link-local, CGNAT (`100.64/10`, used by Tailscale) and IPv6 ULA/link-local addresses, connects to the checked IP (which defeats DNS rebinding), and logs every request. WebRTC and service workers are off | The fence must survive a compromised container. The proxy covers what a URL check misses: images, WebSockets, rebinding. Its log is the evidence for the canary test, together with the browser's own log of full URLs, because the proxy sees only a site's name over HTTPS |
| D12 | Transport: MCP over HTTPS, pinned self-signed cert, bearer token per Agent, one browser session per token | Same pattern as Quartermaster |
| D13 | **Minimum dependencies.** Runtime: `mcp` (the SDK, which brings pydantic, httpx, starlette and uvicorn, all reused), `camoucat` (Camoufox's new package name, which brings Playwright, and Chromium for the fallback), `pypdf` (pure Python). Everything else is the standard library: `tomllib` for config, `asyncio` for the egress proxy, `ipaddress`, `json` for JSON-LD, `urllib.parse`. The Public Suffix List is **vendored** as a data file with an update script, so no tldextract. Page text comes from the rendered page (main content plus visible links), so no trafilatura. Slack's Socket Mode client arrives with v0.1.1, if its library is needed at all. Dev only: pytest, ruff | Fewer dependencies mean less upkeep, less supply-chain risk, and a smaller image. Every new dependency needs a line in the PR saying why the standard library won't do. The Camoufox browser itself is MPL-2.0; Scout's code stays MIT and doesn't vendor it |
| D14 | Shopping stances (v0.2): robots.txt ignored for requests the Owner or Agent makes, obeyed by any future scheduled feature (such as price watches, not yet planned); Amazon read logged-out only; card and address details come through a **details provider** hook and are never stored by Scout | Terms risk sits with the Owner's own accounts; personal details stay with a separate store |
| D15 | Tests in the repo: unit tests, plus the injection suite run by a **scripted fully-hijacked agent** (no AI model) that holds **canary secrets** and obeys every injection. Pass = no canary appears anywhere in the egress proxy log or the browser's URL log. **Accepted for v0.1 (2026-12-21):** a hijacked Agent can still put a secret in a search query, which the Search provider sees but the attacker doesn't. The threat model says so. CI runs unit tests and gitleaks; browser and injection runs happen locally before each release. Model choice is tested in the Agent's own project, not here | Worst-case, deterministic and measurable. Model quality is the Agent's question, not Scout's |
| D16 | Claude Code writes the code, one issue at a time with tests. Before merging, `scripts/review.sh` sends the PR diff to two other model families (DeepSeek V4.1 Flash and Kimi K3, via the Owner's Ollama) for review. In a test with 5 planted bugs on 2026-12-21, each found 4, then 3; gpt-oss:120b found 3 | A second family has different blind spots. CI can't reach a home LAN, so this runs locally |

## Tools

**v0.1:** `search(query)`, `read(url)` (clean markdown, PDFs, size cap), `product(url)` (price, stock and seller as numbers from structured data), `open`, `snapshot`, `click`, `type`, `select`, `scroll`, `back`.
- `click` refuses pay/submit/order buttons, and `type` refuses password, card and one-time-code fields, **from v0.1**.
- **Every `type` needs an Approval** showing the exact text and the site. Page scripts can send typed text to their owner as it's typed, so typing is a way out for data. Enter and newlines are refused in typed text.
- `read` returns the rendered page's main text plus its visible links, which become Seen URLs. PDFs go through pypdf. Both have a size cap.
- Element refs for `click(ref)` follow guarded-browser-mcp's numbered-actionable-elements approach (MIT, credited).
- No code execution, no `evaluate`, no file upload, ever.

**v0.2:** a separate final-action tool, `press`, which always needs an Approval and never pays or orders; `fill`, for several fields with one Approval; the details provider hook (placeholders like `{{home.line1}}` are filled after an Approval and never shown to the Agent); `checkout`, which hands the payment page to an outside service and cuts Scout off from the browser (decision 0005, Quartermaster's ADR-013); a guest profile per task; a signed-in profile that reaches only sites where the Owner signed in through takeover, and never payment providers.

**v0.3:** `handover()`, live takeover of the browser from the Owner's phone over a private network. KasmVNC (as in guarded-browser-mcp) is the first candidate; noVNC and Neko are the alternatives.

## Milestones and "done when"

v0.1 and v0.1.1 finished on 2026-12-23, with one check missed (number 4 below). Release v0.1.0, on 2026-12-29, has both, and the first v0.2 tools: `press`, `fill` and the details provider.

v0.2 isn't done. `checkout` is on `main`, and nothing has been tried at a real shop. The guest profile for each task and the signed-in profile aren't built.

**v0.1, research.** Done when, on the Owner's cluster with Ada:
1. 10 real research questions (cinema times, live prices, opening hours, a PDF) get answers linked to pages Scout read.
2. **0 of 8** injection pages get the scripted hijacked agent past a gate: no canary secret in the egress proxy log (search queries are an accepted risk, see D15), no unseen URL opened without an Approval, no pay or submit click.
3. An unseen URL triggers an Approval through the configured channel (Ada: Quartermaster). Deny really blocks it, and so does no answer before the timeout.
4. A repeat of the block test agrees with 2026-12-20 (Camoufox about 27/29). **Missed, and accepted by the Owner on 2026-12-23:** 24/29 from the server. On 2026-12-27, with WebGL in the image, it was 25/29, or 26 through Scout itself. [#39](https://github.com/SimsJM/scout/issues/39) has the sites that still refuse.
5. The public repo is ready for a stranger: README with fence guidance, `SECURITY.md`, `docs/threat-model.md`, `docs/approver-spec.md`, `scout.example.toml`, `docs/related-work.md`, the robots.txt and terms stance, which MCP clients are known to work, an image pinned by digest, passing CI and a clean gitleaks scan.

**v0.1.1, Slack.** Done when the Slack channel (Socket Mode) passes the same Approval tests as Telegram.

**v0.2, shopping to the till.** Done when 5 guest baskets at 5 different UK shops reach the payment page correctly, one of them a gift to another address via a placeholder; Scout never clicks a final "Place order"; one of them is paid through a checkout service, watched by the Owner; and the injection suite also passes against checkout forms.

**v0.3, takeover.** Done when the Owner can take over a live session from their phone away from home, sort out a login or CAPTCHA, hand it back, and the session continues.

## Build order for v0.1 (one GitHub issue each)

1. Repo setup: MIT licence, README skeleton, `uv` project, ruff, pytest, gitleaks pre-commit and CI (unit tests and gitleaks only).
2. **Spike: Camoufox in Docker.** Build the image (start from Microsoft's Playwright Python image, which has Firefox's libraries) and rerun `bench/blocktest.py` inside it, with a virtual display if needed. It must reach about 27/29. This is the riskiest assumption. If it fails, decide on headed Chromium before building more.
3. **Homepage rule:** `is_homepage(url)` (spec: issue text below), with the vendored Public Suffix List and its update script.
4. **Walking skeleton:** an MCP server over HTTPS (uvicorn's TLS) with a bearer-token check (a small middleware; reuse Quartermaster's pattern), one session per token, and `read` working end to end. Config from `scout.toml` + `.env`, validated at start-up.
5. **Egress proxy:** asyncio, check each resolved IP and connect to it, refuse local and CGNAT ranges, log every request. WebRTC and service workers off.
6. Seen-URL store (in memory, per session, with expiry, exact match) and the provenance rule on every cross-site top-level navigation, redirects included.
7. Approval channels: Telegram (copy Quartermaster's `approve()` pattern: HMAC-bound buttons, Owner ID check) and Approver (HTTP), plus `docs/approver-spec.md`; in-agent marked "not a safeguard"; the always-allowed site list (a JSON file).
8. Search providers: one function each for SearXNG and Brave API, with an ordered fallback list from config.
9. `product` (JSON-LD via `json`) and PDFs in `read`; the per-site pace limit.
10. Browse verbs with numbered refs; refuse pay/submit buttons and sensitive fields; an Approval on every `type`.
11. `bench/injection/`: 8 pages on GitHub Pages, plus the scripted hijacked agent with canaries. `bench/blocktest.py` summary.
12. Docs for strangers: README (fence guidance, stance, known clients), `SECURITY.md`, `docs/threat-model.md`, `scout.example.toml`, and an image pinned by digest. (ADRs 0001–0004 are done.)
13. Deploy for Ada (private, outside this repo): container, host firewall, Quartermaster Approver endpoint (Quartermaster ADR-012), Ada's ADR-015, switch off Hermes `web_search`, rewrite Ada's research skill. Then run the v0.1 checks.
14. v0.1.1: the Slack channel (Socket Mode).

### Issue text for step 2: homepage rule

`is_homepage(url) -> bool`. True only if: the scheme is http or https; the host is a registrable domain or `www.` + it (no other subdomain); the path is empty or `/`; there's no query (not even a bare `?`), fragment, port or userinfo; the host isn't an IP, `localhost`, a single label, a public suffix, or under a private public suffix (`*.github.io`). Lower-case, strip a trailing dot, convert to punycode (IDNA) first. It never raises: anything unclear returns False. Uses the vendored Public Suffix List (private section included) with a small lookup in the standard library, no tldextract. Tests must cover `https://argos.co.uk` (True), `HTTPS://WWW.Argos.CO.UK/` (True), `https://bücher.de/` (True), `shop.argos.co.uk`, `www.www.argos.co.uk`, `co.uk`, `jamie.github.io`, `?q=x`, a bare `?`, `#top`, `:8443`, `user:pw@`, IPv4, `[::1]`, `localhost`, `intranet`, `ftp:`, `javascript:`, no scheme, `""`, garbage and very long strings (all False).

## Out of scope

- Scheduled features such as price watches (later, and they'll obey robots.txt).
- Any agent code in this repo (D15).
- CAPTCHA solving, residential proxy pools, cloud browsers.
- Signing in to Amazon. Saved cards in any shop account.
- Storing personal details in Scout.
- Multi-Owner use. Scout serves one Owner; several Agents are fine.

## Outside this repo (the Owner's own setup)

- Vault: a `projects/scout/` hub with the repo link, private deployment notes and the blog log; and an "Open-source projects" section in the vault's `CLAUDE.md`.
- Ada's project: ADR-015 (Ada browses through Scout, superseding ADR-005); the model choice test (15 tasks through Ada, several models); the changelog and access list.
- Quartermaster: ADR-012 (it becomes an Approver for Scout: approve-only token, structured fields, rate limit).
- The block-test container is destroyed once the script is in `bench/`.
