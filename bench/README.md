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

## In Docker

Camoufox headless in the image from `bench/Dockerfile`, on an Apple silicon Mac, 2026-12-21: **28/29**. The sites were split across four containers, one load each. Every screenshot was checked by eye: the script marked Etsy `BLOCKED` and Next `THIN`, but both showed the real page. Only Amazon failed (an error page).

Camoufox was renamed Camoucat in December 2026, so the image installs `camoucat`.

```
docker build -t scout-spike bench
docker run --name bt --init --shm-size=1g scout-spike D run.jsonl
mkdir -p out && docker cp bt:/home/pwuser/run.jsonl out/
```

## On Scout's own server

The same test in Scout's image, on a Linux server with an Intel or AMD processor:

| Date | Reached | Refused |
|---|---|---|
| 2026-12-22 | 25/29 | Amazon, Argos, eBay, Next |
| 2026-12-23 | 24/29 | The same four. Boots opened, but its products never loaded |
| 2026-12-27, with `libegl1` in the image | 25/29 | Argos, eBay. Amazon stayed blank, and Boots was still loading |

Scout waits longer for a page than this test does. On 2026-12-27 its own code loaded Boots with prices, so Scout reached 26 of 29. Amazon gave it an error page.

Each time the script marked Etsy `BLOCKED`, but it showed the real page. The 2026-12-23 run used three browsers at once and ran short of memory, after the four refusals. Without `libegl1` the browser had no WebGL. Why Argos and eBay refuse the server but open from a Mac on another connection isn't known: [#39](https://github.com/SimsJM/scout/issues/39).
