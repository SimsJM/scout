# Put the gates in Scout's code, not in the Agent's prompt

An Agent reads pages that anyone can write, so any page can try to give it orders. A rule in its prompt is a request, and a hijacked Agent can ignore it. Scout therefore enforces its rules in its own server, on a separate fenced machine, and never relies on the Agent behaving well.

For the same reason, Scout never runs code for the Agent: no scripts, no `evaluate`, no file upload. Code run in the browser could undo every other gate.

We considered Hermes's built-in browser, even as a second, fenced copy. Its rules are prompt instructions, and it can run code the model writes. The cost of our own server is roughly 1,000 to 1,500 lines to maintain. We'd look again if Hermes shipped a browser with no code execution and with hooks for our rules.

PLAN.md: D2, D3.
