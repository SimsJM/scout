# Security policy

## Report a vulnerability

Please report security problems privately, not in a public issue. Open the repository's **Security** tab and choose **Report a vulnerability**, or go to <https://github.com/SimsJM/scout/security/advisories/new>.

Say what you found, how to reproduce it and which version it affects.

## In scope

- Getting Scout to open a URL that isn't a Seen URL or a homepage, without an Approval.
- Answering an Approval without being the Owner, or changing what it shows them.
- Reaching a private address, or Scout's own machine, through the browser.
- Getting `click` to pay, order or submit, `press` or `fill` to act without an Approval, or `type` or `fill` to fill in a password, card or one-time code.
- Seeing the Owner's card, or staying in the browser, during a checkout.
- Making Scout run code for the Agent.
- Using Scout without a token, or as a different Agent.

The [threat model](docs/threat-model.md) lists what Scout doesn't protect against. Those limits are known, but tell me if one is worse than it says.

## Supported versions

Only the latest release and `main` get security fixes.
