# Block test

Loads each site once per method from a UK home connection, 4 seconds apart, and records whether the real page came back.

Results, 2026-12-20:

| Method | UK sites reached |
|---|---|
| Camoufox | 27/29 |
| Chromium, headed | 21/29 |
| Chromium, headless | 10/29 |
| Plain HTTP | 8/29 |

This is why Scout defaults to Camoufox, with Chromium as fallback (PLAN.md, D10).

**How it's counted:** the script lists 32 URLs. BBC and Wikipedia are controls, and Which? is excluded because its URL was wrong, which leaves 29. Pages the script marks `THIN` were checked by eye and counted as blocks when they were error or challenge pages.

Two URLs (Vue and Wikipedia) were changed to general pages after this run.

```
python bench/blocktest.py test                 # self-test, no network
python bench/blocktest.py ABCD out/run.jsonl   # A plain HTTP, B headless, C headed, D Camoufox
python bench/table.py out/run.jsonl            # one line per site
```

The script saves screenshots next to its output. Never commit them.
