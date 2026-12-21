"""Download the latest Public Suffix List into src/scout/. Run now and then, then run the tests.
It needs the current list to start: if that's ever lost, restore it from git first.

uv run python scripts/update_psl.py
"""

import urllib.request
from pathlib import Path

from scout.homepage import parse_psl

URL = "https://publicsuffix.org/list/public_suffix_list.dat"
OUT = (
    Path(__file__).resolve().parent.parent / "src" / "scout" / "public_suffix_list.dat"
)


def main() -> None:
    with urllib.request.urlopen(URL, timeout=30) as response:
        # A redirect could lead to plain HTTP or another host.
        if response.geturl() != URL:
            raise SystemExit(f"Redirected to {response.geturl()}. Kept the old list.")
        data = response.read()
    rules = parse_psl(data.decode("utf-8"))
    private = sum(rules.values())
    # A cut-off or wrong download must never replace the good copy.
    if (
        len(rules) - private < 5000
        or private < 1000
        or b"===END PRIVATE DOMAINS===" not in data
    ):
        raise SystemExit(
            f"Download looks wrong ({len(rules)} rules). Kept the old list."
        )
    OUT.write_bytes(data)
    print(f"Saved {len(rules)} rules, {private} of them private.")


if __name__ == "__main__":
    main()
