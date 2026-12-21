# Scout

Scout is a self-hosted browsing server that lets an AI agent search, read and use the web for one person, behind gates enforced in code rather than in the prompt.

## Language

**Scout**:
The browsing server: one fenced machine that holds the browser and exposes it to an Agent through a small set of tools.
_Avoid_: browser agent, crawler, scraper

**Agent**:
The AI assistant that calls Scout's tools on a person's behalf. Scout never trusts it with anything the person hasn't approved.
_Avoid_: client, bot, LLM

**Owner**:
The one person Scout acts for. The Owner approves anything Scout won't do alone, takes over the browser when needed, and owns the accounts and money at stake.
_Avoid_: user, operator, principal

## Approvals

**Approval**:
The Owner's yes or no to something Scout won't do alone, such as opening an unseen URL. No answer counts as no.
_Avoid_: elicitation, confirmation, permission prompt

**Approval channel**:
Where Scout asks the Owner for an Approval, set per Agent in config: inside the Agent's own app, a Telegram or Slack bot the Agent can't read or answer, or an Approver.
_Avoid_: notifier, approval UI

**Approver**:
An outside service that asks the Owner for Scout and returns yes or no. Scout sends it only structured facts (which Agent, which URL, why); the Approver writes the words the Owner sees.
_Avoid_: approval agent, gatekeeper

## The web

**Seen URL**:
A URL the Agent was shown by Scout: a search result, or a link on a page Scout read for it. Seen URLs open without an Approval.
_Avoid_: trusted URL, allowed URL

**Provenance rule**:
Scout opens a URL without an Approval only if it's a Seen URL or a site's homepage. It's what stops an Agent leaking data inside a URL it made up.
_Avoid_: allowlist, URL filter

**Search provider**:
A search service Scout sends queries to, chosen in config, such as SearXNG or Brave's search API.
_Avoid_: search engine, backend
