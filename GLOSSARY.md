# Scout

Scout is a self-hosted browsing server that lets an AI agent search, read and use the web for one person, behind gates enforced in code rather than in the prompt.

## Language

**Scout**:
The browsing server: one fenced machine that holds the browser and exposes it to an Agent through a small set of tools.
_Avoid_: browser agent, crawler, scraper

**Agent**:
The AI assistant that calls Scout's tools on the Owner's behalf. Scout never trusts it with anything the Owner hasn't approved.
_Avoid_: client, bot, LLM

**Owner**:
The one person Scout acts for. The Owner approves anything Scout won't do alone, takes over the browser when needed, and owns the accounts and money at stake.
_Avoid_: user, operator, principal

## Approvals

**Approval**:
The Owner's yes or no to something Scout won't do alone, such as opening an unseen URL. No answer counts as no.
_Avoid_: elicitation, confirmation, permission prompt

**Approval channel**:
Where Scout asks the Owner for an Approval, set per Agent in config: a Telegram or Slack bot the Agent can't read or answer, or an Approver. Never the Agent's own app, where a hijacked Agent could answer for the Owner.
_Avoid_: notifier, approval UI

**Approver**:
An outside service that asks the Owner for Scout and returns yes or no. Scout sends it only structured facts (which Agent, which URL, why); the Approver writes the words the Owner sees.
_Avoid_: approval agent, gatekeeper

**Details provider**:
An outside service that keeps the Owner's details, such as an address, and gives Scout a value to type in place of a placeholder.
_Avoid_: vault, password manager, autofill

**Placeholder**:
What the Agent writes in place of a value it must not see, such as `{{home.postcode}}`.
_Avoid_: token, variable, template

**Checkout service**:
An outside service that holds the Owner's card, asks the Owner, and pays on the page Scout hands it.
_Avoid_: payment provider (that's the shop's, such as Stripe), wallet

**Till**:
The checkout service's own process in the browser. While it's there, nothing else is connected.
_Avoid_: checkout browser, payer

**Fence**:
Firewall rules on Scout's machine, put up by `scripts/fence.sh`, that let it reach the internet but not the Owner's network.
_Avoid_: firewall (on its own), sandbox

## The web

**Seen URL**:
A URL the Agent was shown by Scout: a search result, or a link on a page Scout read for it. Seen URLs open without an Approval.
_Avoid_: trusted URL, allowed URL

**Provenance rule**:
Scout opens a URL without an Approval only if it's a Seen URL, a site's homepage or on a site the Owner always allows. A page may also move to its own site, or be redirected back to the site it started from. It's what stops an Agent leaking data inside a URL it made up.
_Avoid_: allowlist, URL filter

**Search provider**:
A search service Scout sends queries to, chosen in config, such as SearXNG or Brave's search API.
_Avoid_: search engine, backend
