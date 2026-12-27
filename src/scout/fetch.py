"""JSON over HTTP, for the services in the Owner's config. Never for a URL an Agent chose."""

import json
import ssl
import urllib.error
import urllib.request


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # a redirect would send our token somewhere else


def fetch_json(url: str, body=None, headers=None, timeout: float = 15, ca: str = ""):
    """GET, or POST if there's a body, and return the JSON answer. Blocking: call it in a thread."""
    data = None if body is None else json.dumps(body).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        **(headers or {}),
    }
    context = ssl.create_default_context(cafile=ca or None)
    opener = urllib.request.build_opener(
        _NoRedirects,
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),
    )
    with opener.open(
        urllib.request.Request(url, data, headers), timeout=timeout
    ) as response:
        if response.status != 200:
            raise ValueError(f"status {response.status}")
        return json.loads(response.read(5_000_000))


def why_refused(error: urllib.error.HTTPError) -> str:
    """The reason in a service's refusal, {"error": "why"}, or its status."""
    try:
        reason = str(json.loads(error.read(10_000))["error"])
    except Exception:  # noqa: BLE001 - any other answer has no reason to pass on
        return f"status {error.code}"
    return " ".join("".join(c if c.isprintable() else " " for c in reason).split())[
        :200
    ]
