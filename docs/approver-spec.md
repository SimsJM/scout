# Approver spec, version 1

An Approver is a service that asks the Owner for Scout and sends back the answer. Use one if you already have a place to approve things, instead of giving Scout its own Telegram bot.

## The request

Scout sends one HTTPS `POST` to the `url` in `[approver]`, with `Authorization: Bearer <SCOUT_APPROVER_TOKEN>` and a JSON body:

```json
{
  "version": 1,
  "id": "kV3n0mYd2n1cT9xw0qv8bA",
  "agent": "ada",
  "action": "open",
  "url": "https://shop.example/kettles?page=2",
  "host": "shop.example",
  "site": "shop.example",
  "reason": "Looking for the price",
  "text": "",
  "answers": ["once", "always", "no"],
  "seconds": 120
}
```

| Field | Meaning |
|---|---|
| `id` | Made up for this request. Send it back in the answer |
| `action` | `open` a URL, `type` text into a page, or `press` something that may submit or confirm. Say no to an action you don't know |
| `url` | The full URL, as the browser will ask for it. For `type` and `press`, the page it's on |
| `host`, `site` | The host in punycode, and the domain that `always` would allow |
| `reason` | **The Agent's own words.** At most 300 characters, on one line |
| `text` | For `type`: the exact text, or `label: text` for each field if there are several. It can hold placeholders such as `{{home.postcode}}`. For `press`: the words on the button, which **the page chose** |
| `answers` | The answers Scout will accept |
| `seconds` | How long Scout waits |

## The answer

Keep the connection open until the Owner answers, then reply with status 200:

```json
{"version": 1, "id": "kV3n0mYd2n1cT9xw0qv8bA", "answer": "once"}
```

`once` allows this one request, `always` allows every URL on `site` for this Agent, and `no` refuses. Scout treats everything else as a no: another status, a redirect, a different `id` or `version`, an answer that isn't in `answers`, or no answer within `seconds`.

## What an Approver must do

- Ask somewhere no Agent can read or answer.
- Accept an answer only from the Owner's own account, and only once per request.
- Write its own message from these fields. Show the full `url`, or the exact `text`, and escape anything invisible.
- Label `reason` as the Agent's words. A hijacked Agent will write something convincing.
- Turn off link previews. A preview visits the URL, and that is what the Owner is being asked about.
- Say that `always` means the site may be sent anything the Agent knows.

The version changes if a field is removed or changes meaning. New fields may be added, so ignore any you don't know.
