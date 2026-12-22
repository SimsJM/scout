"""The homepage rule: which URLs are a site's front page, and so open without an Approval.

Strict on purpose. A wrong False costs the Owner one tap; a wrong True can leak data.
"""

import re
from pathlib import Path
from urllib.parse import urlsplit

# Only a scheme, a host and an optional "/". A query, fragment, port or userinfo can't match.
_URL = re.compile(r"https?://([^/?#@:\\\s]+)/?", re.IGNORECASE | re.ASCII)
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def parse_psl(text: str) -> dict[str, bool]:
    """Public Suffix List rules in punycode, each with whether it's in the private section."""
    rules = {}
    private = False
    for line in text.splitlines():
        if "===BEGIN PRIVATE DOMAINS===" in line:
            private = True
        rule = line.strip()
        if rule and not rule.startswith("//"):
            rules[rule.encode("idna").decode("ascii")] = private
    return rules


# Loaded at import, so a missing list stops Scout instead of refusing every homepage.
_RULES = parse_psl(
    Path(__file__).with_name("public_suffix_list.dat").read_text(encoding="utf-8")
)


def is_homepage(url: str) -> bool:
    """True only for http(s)://<registrable domain>/, with or without www. Never raises."""
    try:
        return _is_homepage(url)
    except Exception:  # noqa: BLE001 - anything unclear is not a homepage
        return False


def site_of(url: str) -> str | None:
    """The registrable domain of a web page, or its host if that can't be told. None if not a page."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        if (
            "\\" in parts.netloc
        ):  # browsers read it as a slash, which moves where the host ends
            return None
        return _registrable_domain(parts.hostname.split(".")) or parts.hostname
    except ValueError:  # not a URL
        return None


def same_site(url: str, other: str) -> bool:
    """True if both are web pages on one site. Takes URLs as a browser gives them."""
    site = site_of(url)
    return site is not None and site == site_of(other)


def _is_homepage(url: str) -> bool:
    if len(url) > 300:  # a host is at most 253 characters
        return False
    match = _URL.fullmatch(url)
    if not match:
        return False
    host = match[1].lower().removesuffix(".")
    if not host.isascii():
        punycode = host.encode("idna")
        # Browsers use a newer IDNA. Refuse any name the two versions could read differently.
        if punycode.decode("idna") != host:
            return False
        host = punycode.decode("ascii")
    labels = host.split(".")
    if len(host) > 253 or not all(_LABEL.fullmatch(label) for label in labels):
        return False
    domain = _registrable_domain(labels)
    return domain is not None and host in (domain, f"www.{domain}")


def _registrable_domain(labels: list[str]) -> str | None:
    """The public suffix plus one label. None for an unlisted, bare or private suffix."""
    for i in range(len(labels)):  # longest match first
        name = ".".join(labels[i:])
        wildcard = ".".join(["*", *labels[i + 1 :]])
        if f"!{name}" in _RULES:  # an exception: this name is itself registrable
            return name
        if f"*.{name}" in _RULES:  # every name under it is a suffix, so treat it as one
            return None
        private = _RULES.get(name, _RULES.get(wildcard))
        if private is not None:
            return None if private or i == 0 else ".".join(labels[i - 1 :])
    return None
