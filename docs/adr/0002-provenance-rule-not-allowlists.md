# Decide by where a URL came from, not by a list of allowed sites

A hijacked Agent can leak data simply by opening a URL it made up, such as `https://evil.example/?q=<secret>`. An allowlist stops that, but it also stops the Agent using any shop or site nobody thought to add.

Scout uses the provenance rule instead. A URL opens without an Approval only if it's a Seen URL (Scout showed it to the Agent, as a search result or a visible link on a page it read) or a site's homepage. Seen URLs must match exactly and expire with the session. The rule covers every top-level navigation to another site, including redirects and form submissions.

This is why search is part of Scout: Scout has to see every URL the Agent was shown.

**What it doesn't stop:** an Agent can still leak a little through *which* Seen URL it opens. The real defence against that is keeping secrets away from the Agent. Always allowing a site means that site may receive anything.

PLAN.md: D6, D7.
