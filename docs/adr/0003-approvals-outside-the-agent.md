# Ask for Approvals somewhere the Agent can't answer

MCP can ask a question inside the Agent's own app, which would have been the easiest way to get an Approval. But the Agent's client answers that question, so a hijacked Agent could approve itself. Quartermaster, a sister project, started that way and had to change.

Approvals go through an Approval channel the Agent can't read or answer: a Telegram or Slack bot, or an Approver. Each button works once and is tied to one request, and only the Owner's account can use it. No answer counts as no. The message shows the full URL, and labels the reason as the Agent's words.

The in-agent channel stays for low-stakes prompts only. It's marked "not a safeguard", and can't be used for unseen URLs or `type`.

An Approver gets structured facts rather than finished text, so the Agent can't write the words the Owner sees.

PLAN.md: D8, D9.
