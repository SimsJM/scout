# Details provider spec, version 1

A details provider keeps the Owner's details, such as an address, and gives them to Scout to type. The Agent only ever writes a placeholder. [Quartermaster](https://github.com/SimsJM/quartermaster) is one: this is its `/fill`.

## The request

After the Owner approves the typing, Scout sends one HTTPS `POST` to the `url` in `[details]`, with `Authorization: Bearer <SCOUT_DETAILS_TOKEN>` and a JSON body:

```json
{"texts": ["{{home.line1}}", "{{home.postcode}}"], "to": "shop.example"}
```

| Field | Meaning |
|---|---|
| `texts` | The placeholders, one for each field: `{{name}}` or `{{name.field}}`, in lower case |
| `to` | The host of the page they'll be typed into, in punycode |

## The answer

Status 200, with the values in the same order:

```json
{"texts": ["1 High St", "LS1 1AA"]}
```

Each value is one line of 1 to 500 characters. To refuse, answer with another status and `{"error": "why"}`. **The Agent sees that reason**, so never put a value in it.

## What a provider must do

- Never give out a payment card. Scout refuses to type into card fields anyway.
- Scout asks only for pages that use https.
- Ask the Owner itself about anything sensitive. Scout's own Approval shows the placeholder, not the value. Scout waits 15 seconds longer than `approval_seconds` for the answer.
- Give Scout a token of its own that can do nothing else.
