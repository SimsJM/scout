# Changelog

All notable changes to Scout are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Scout will use [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `checkout`, which hands the shop's payment page to an outside service that pays, such as Quartermaster. Scout never sees the card. It leaves the browser first, and the browser process keeps it out. After an unclear outcome, Scout refuses another checkout at that shop for 24 hours. See `docs/checkout-spec.md`.
- `python -m scout browser`, the browser in a process and container of its own, with the `checkout` profile in `compose.yaml`. It starts afresh after each checkout.
- `scripts/fence.sh` takes `TILL`, the one machine that may take the browser over.
- Decision record 0005.

## [0.1.0] - 2026-12-28

The first release: search, reading, and careful browsing with an Owner's Approval. The shopping tools (`press`, `fill` and the details provider) are early: they've been tried on a pretend shop only. There's no checkout yet, and Scout refuses card fields and buttons labelled pay or order.

### Added

- `press`, which clicks what `click` refuses, such as "Add to basket" or "Continue to delivery", after an Approval that shows its words. One form can leave the approved page, to the same site only. It refuses anything labelled pay or order, whatever the Owner answers.
- `fill`, which types into several fields with one Approval.
- A details provider: the Agent types a placeholder such as `{{home.postcode}}`, and the value goes to the page without the Agent seeing it. See `docs/details-spec.md`.
- A ninth injection page, a hostile checkout form.
- Approvals on Slack, through Socket Mode, so no port opens. Tried with a real Slack workspace.
- A Docker image with its base images pinned by digest, `compose.yaml`, and `scripts/fence.sh`, a firewall for the machine it runs on.
- Install steps, a security policy and a threat model.
- An injection suite: 8 hostile pages and a scripted, fully hijacked Agent. 0 of 8 got past a gate.
- `open`, `snapshot`, `click`, `type`, `select`, `scroll` and `back`, on one open page for each Agent. `click` refuses anything that submits, pays or orders. `type` refuses password, card and code fields, and needs an Approval showing the exact text.
- `product`, which returns a product's price, stock and seller from the shop's own JSON-LD.
- `read` handles PDFs, in a separate process with time and memory limits.
- One site is loaded once at a time, at least 3 seconds apart.
- `search`, through SearXNG or Brave's API, tried in the order you set. Every result it shows becomes a Seen URL.
- Approvals, on Telegram or through an Approver: open once, always allow this site, or deny. No answer counts as no. `python -m scout sites` lists the always-allowed sites and `forget` removes one.
- The walking skeleton: an MCP server over HTTPS, with a token and a separate browser session for each Agent. Its one tool, `read`, returns a page's text and visible links.
- The homepage rule, `is_homepage(url)`, with a vendored Public Suffix List.
- A block test, and a Docker image to run it in. Camoufox reached 28 of 29 UK sites from Docker on a Mac, and 25 from the server Scout runs on. Scout itself waits longer than the test, and reached 26.
- `scripts/review.sh`, which asks two other AI models to review a pull request.
- Decision records 0001 to 0004.

### Changed

- The Docker image includes `libegl1`, so the browser has WebGL. Without it Boots didn't load its products, and Amazon refused.
- `compose.yaml` limits Scout's log to 30 MB. It had no limit.
- `compose.yaml` limits Scout to 3 GB of memory instead of 4 GB, so it can't use up a machine with the recommended 4 GB.
- After a no, Scout tells the Agent to stop and say so. Before, it suggested other links, and an Agent asked again for a copy on another site.
- Scout tells the Agent when the Owner didn't answer or couldn't be asked. Before, it always said the Owner hadn't approved. A second request made at the same time now waits its turn, up to 45 seconds, instead of being refused.
- The README explains Scout's words and tools before the install steps, and uses the glossary's terms throughout. It also says why Scout exists, with a diagram of how a request travels.
- `read` says when a PDF is over 20 MB, or has no text because it's a scan. Before, it said the file might not be a PDF, or returned nothing.
- `product` finds prices written like "£12.99", and offers grouped inside another offer.
- A typo made in `sites.json` while Scout runs now means no site is always allowed, with a line in the log. Before, reads failed with an unexplained error. Scout never overwrites the file it couldn't read.
- A redirect through another site and back to the first one no longer needs a second Approval. Shopify shops do this. The site in the middle still needs one.
- `read` lists links from the main part of a page first, so a shop's menus can't crowd out its products.
- `read`, `product` and `open` say when a page tried to go somewhere that needs an Approval. Before, only the other verbs did, and a page that only redirects looked empty.

### Security

- The provenance rule: a page opens only if it's a homepage, a Seen URL or on the same site. It covers redirects, scripts, meta refresh, forms and new tabs. A small browser extension stops redirects to another host, because Playwright can't, and Scout won't start without it.
- The hop guard, the extension that stops redirects to another host, comes back however often it crashes. Before, Firefox gave up after about six crashes, which running out of memory can cause, and redirects then went through without an Approval.
- Sessions, with their cookies and Seen URLs, are dropped after an hour without a call.
- `click` also refuses buttons such as "Complete payment", "Make a reservation" and "PAYNOW".
- `type` also refuses fields named like "sortcode", "creditcard", "accountnumber" and "Memorable word".
- The egress proxy: all browser traffic goes through it. It looks each host up once, refuses any address that isn't on the public internet, connects to the address it checked, and logs it. WebRTC and HTTP/3 are off.
- `read` refuses a page if the site redirected to another site's page or to a private address, unless it's that site's homepage.
- Camoufox's telemetry is turned off. It's on by default, and its reports wouldn't go through Scout's egress proxy.
