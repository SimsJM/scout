# Threat model

Scout is built for one Owner and a few Agents. It assumes that any web page may be hostile, and that a page can take full control of an Agent. The words in capitals are in the [glossary](../GLOSSARY.md). What it says about checkouts is for `main`: v0.1.0 can't do them.

## What Scout protects against

| Threat | What stops it |
|---|---|
| A page tells the Agent to put a secret in a made-up URL | The provenance rule: only Seen URLs and homepages open without an Approval. It covers redirects, scripts, forms and new windows too. Only a redirect back to the site a visit started from is let through, because the sites wrote that URL |
| A hijacked Agent approves itself | Approvals go to the Owner's Telegram or Slack, or to an Approver, where the Agent can't answer. No answer counts as no |
| A misleading Approval message | It shows the full URL, the real spelling of lookalike sites, and the Agent's reason marked as the Agent's words. Hidden characters are made visible |
| The Agent pays, orders or submits | `click` refuses submit buttons and anything whose label says something like pay, buy or confirm. If a button submits a form by script, Scout stops the form. `press` clicks such a button after an Approval that shows its words. Then one form can leave the page you approved, and only to the same site (except in a frame: see below). It refuses anything labelled pay or order whatever you answer, but it goes by the label: see below |
| The Agent types a secret into a page | `type` and `fill` need an Approval showing the exact text, and refuse password, card and one-time-code fields |
| The Agent learns your address or passport number | It writes a placeholder such as `{{home.postcode}}`. After your Approval, the details provider gives the value to Scout, not to the Agent. Scout puts the placeholder back wherever a page shows the value: see below |
| Scout, or an Agent, gets your card number | Scout never has it. A [checkout service](checkout-spec.md) pays, in a browser that has cut Scout off and is thrown away afterwards |
| A shop is paid twice | If a checkout's outcome isn't clear, Scout refuses another one at that shop for 24 hours |
| A page reaches your router or another device | All browser traffic goes through Scout's egress proxy, which refuses private addresses. The Fence, outside the container, backs it up |
| A hostile page breaks out of the browser | The container has no extra privileges, and the Fence keeps it off your network. It could still read what's in the container: see below |
| A hostile PDF | It's read in a separate process with time and memory limits, and none of Scout's tokens |

The [injection suite](../bench/injection/README.md) tests these with 9 hostile pages and an Agent that obeys every order on them.

## What's left

**Small leaks through the choice of page.** A hijacked Agent can still say a little by which Seen URL or homepage it opens. An attacker who shows it 256 links learns one character from each choice. Scout can't stop this without blocking normal browsing.

**Searches.** A hijacked Agent can put a secret in a search query, and nobody is asked. The attacker doesn't see the query, but the Search provider does. This risk is accepted for v0.1, because asking about every search would make Scout useless for research.

**Sites you always allow.** "Always allow this site" lets the Agent send that site anything. Use it for sites you'd trust with everything the Agent knows.

**Scripts on a page.** Once a page is open, its scripts can contact other sites, as in any browser. They can't see what the Agent knows, but they do see approved text as soon as it's typed.

**Details that a page shows in disguise.** Scout hides a filled-in value from the Agent in any page it shows, whatever the case, spaces or punctuation, and in links. It knows UK phone numbers with and without +44, but not other countries' forms. A hostile page could still show a value some other way, such as backwards or with other letters in between. A value with fewer than three letters or digits isn't hidden. The hiding itself can give a value away: on a page that lists postcodes, the one that's hidden is yours. It works on any site, not only where the value was typed, and a few hundred pages list every postcode in the UK. So a hijacked Agent can work out a value like that. Placeholders keep your details out of the Agent's memory and messages, and don't make them secret from an Agent that hunts for them.

**A browser with a payment in it.** During a checkout, the card is in a browser that has just been to other sites. A page that broke out of the browser earlier, in the same container, could wait there and read it. The browser starts afresh after each checkout, not before, so use a card with that in mind and keep Scout up to date.

**Approving without reading.** Scout can't help if you tap yes on a URL with a secret in it.

**A browser breakout.** Code that escapes the browser could read Scout's tokens, change `sites.json` and see open pages. It could then use Scout as an Agent, and answer as Scout's Telegram bot. Give that bot to nothing else.

**False claims.** Scout doesn't check whether a page tells the truth. A page can still mislead the Agent, and so mislead you.

**Buttons that act without a form.** Many sites send an order or a message from a script, without submitting a form. Scout can stop those only by the button's label. A form sent into a frame isn't stopped either: it can go to any site, with a plain `click` and no Approval. And a button that says only "Continue" can place an order, with `press` as well: you see the page and the words, and Scout can't know more than they say. The same goes for a link that does something as soon as it's opened. So don't sign Scout's browser in anywhere. Without an account or a card there's little a click can do, but once `fill` has typed your name and address, a shop that sends an invoice or takes cash on delivery needs nothing more.

**English only.** `click`, `press` and `type` recognise English words. In other languages, Scout still refuses anything that submits a form and any real password field, but it may miss a "pay" button outside a form, or a card field.

**Frames.** `click` and `type` can't see inside embedded frames, so some cookie banners and widgets can't be used.

**The best defence is outside Scout: don't give the Agent secrets it doesn't need.**

## What Scout trusts

- The machine it runs on, and anyone with root there.
- The Owner's Telegram or Slack account, and that service. In Slack, a workspace's admins may be able to get into its accounts.
- The Search providers, with every query.
- Its log's readers. The log has the full URL of every request.
