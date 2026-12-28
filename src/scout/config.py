"""Settings from scout.toml, and each Agent's token from the environment. Checked at start-up."""

import hashlib
import re
import ssl
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from scout.search import PROVIDERS

NEEDED = {"listen", "port", "cert", "key", "agents"}
OPTIONAL = {
    "approval_seconds",
    "sites",
    "telegram",
    "approver",
    "browser",
    "checkout",
    "details",
    "search",
    "searxng",
    "slack",
}
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
CHANNELS = ("none", "telegram", "slack", "approver")


class ConfigError(Exception):
    """Something in the settings stops Scout from starting."""


@dataclass(frozen=True)
class Config:
    listen: str
    port: int
    cert: str
    key: str
    agents: dict[str, str]  # SHA-256 of the token -> Agent name
    channels: dict[str, str]  # Agent name -> its Approval channel
    approval_seconds: int
    sites: str
    telegram_owner: int = 0
    telegram_token: str = field(default="", repr=False)
    slack_owner: str = ""
    slack_bot_token: str = field(default="", repr=False)
    slack_app_token: str = field(default="", repr=False)
    approver_url: str = ""
    approver_ca: str = ""
    approver_token: str = field(default="", repr=False)
    browser_url: str = field(default="", repr=False)  # these two end with its token
    browser_till: str = field(default="", repr=False)
    browser_ca: str = ""
    checkout_url: str = ""
    checkout_ca: str = ""
    checkout_token: str = field(default="", repr=False)
    details_url: str = ""
    details_ca: str = ""
    details_token: str = field(default="", repr=False)
    search: list[tuple[str, str, str]] = field(
        default_factory=list, repr=False
    )  # see search.py

    def agent_for(self, authorization: str) -> str | None:
        """The Agent a bearer token belongs to, or None."""
        scheme, _, token = authorization.partition(" ")
        return self.agents.get(digest(token)) if scheme.lower() == "bearer" else None


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def load(path: str | Path, env: Mapping[str, str]) -> Config:
    try:
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError(f"can't read {path}: {e.strerror}") from e
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from e

    if unknown := raw.keys() - NEEDED - OPTIONAL:
        raise ConfigError(f"unknown setting: {', '.join(sorted(unknown))}")
    if missing := NEEDED - raw.keys():
        raise ConfigError(f"{', '.join(sorted(missing))} is missing from {path}")

    for name in ("listen", "cert", "key"):
        if not isinstance(raw[name], str) or not raw[name]:
            raise ConfigError(f"{name} must be text")
    if type(raw["port"]) is not int or not 1 <= raw["port"] <= 65535:
        raise ConfigError("port must be a number from 1 to 65535")
    try:
        ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(
            raw["cert"], raw["key"]
        )
    except OSError as e:  # ssl.SSLError is one too
        raise ConfigError(f"can't use the certificate and key: {e}") from e

    return Config(
        listen=raw["listen"],
        port=raw["port"],
        cert=raw["cert"],
        key=raw["key"],
        **_agents(raw["agents"], env),
        **_approvals(raw, env),
        search=_search(raw, env),
    )


def _agents(table, env) -> dict:
    if (
        not isinstance(table, dict)
        or not table
        or not all(re.fullmatch(r"[a-z][a-z0-9_]*", name) for name in table)
        or not all(isinstance(settings, dict) for settings in table.values())
    ):
        raise ConfigError(
            "each Agent needs a section with a lower-case name, such as [agents.ada]"
        )
    agents, channels = {}, {}
    for name, settings in table.items():
        if unknown := settings.keys() - {"channel"}:
            raise ConfigError(
                f"unknown setting for {name}: {', '.join(sorted(unknown))}"
            )
        channel = settings.get("channel", "none")
        if channel == "in-agent":
            raise ConfigError(
                f"{name} can't use the in-agent channel. It's not a safeguard: "
                "a hijacked Agent could approve itself"
            )
        if channel not in CHANNELS:
            raise ConfigError(f"{name}'s channel must be one of: {', '.join(CHANNELS)}")
        token = _token(env, f"SCOUT_TOKEN_{name.upper()}")
        if digest(token) in agents:
            raise ConfigError(f"{name} and {agents[digest(token)]} have the same token")
        agents[digest(token)] = name
        channels[name] = channel
    return {"agents": agents, "channels": channels}


def _approvals(raw, env) -> dict:
    seconds = raw.get("approval_seconds", 120)
    if type(seconds) is not int or not 10 <= seconds <= 600:
        raise ConfigError("approval_seconds must be a number from 10 to 600")
    sites = raw.get("sites", "sites.json")
    if not isinstance(sites, str) or not sites:
        raise ConfigError("sites must be a file name")
    found = {"approval_seconds": seconds, "sites": sites}
    for section in (
        *("telegram", "slack", "approver", "browser", "checkout", "details"),
        "searxng",
    ):
        if not isinstance(raw.get(section, {}), dict):
            raise ConfigError(f"{section} must be a section: [{section}]")
    used = {a.get("channel") for a in raw["agents"].values()}
    if "telegram" in used:
        owner = raw.get("telegram", {}).get("owner")
        if type(owner) is not int or owner <= 0:
            raise ConfigError("[telegram] needs owner, the Owner's numeric Telegram ID")
        found |= {
            "telegram_owner": owner,
            "telegram_token": _token(env, "SCOUT_TELEGRAM_TOKEN"),
        }
    if "slack" in used:
        owner = raw.get("slack", {}).get("owner")
        if not isinstance(owner, str) or not re.fullmatch(r"[UW][A-Z0-9]{5,20}", owner):
            raise ConfigError(
                "[slack] needs owner, the Owner's member ID, such as U012AB3CD"
            )
        found |= {
            "slack_owner": owner,
            "slack_bot_token": _token(env, "SCOUT_SLACK_BOT_TOKEN"),
            "slack_app_token": _token(env, "SCOUT_SLACK_APP_TOKEN"),
        }
    if "approver" in used:
        found |= _service(raw, "approver", env)
    if "details" in raw:
        found |= _service(raw, "details", env)
    if "browser" in raw:
        found |= _browser(raw["browser"], env)
    if "checkout" in raw:
        found |= _service(raw, "checkout", env)
        if not found.get("browser_till"):
            raise ConfigError(
                "[checkout] needs a browser of its own: set url and till in [browser]"
            )
    return found


def _browser(section, env) -> dict:
    """A browser that runs in a process of its own. Its token is the path of its address."""
    if unknown := section.keys() - {"url", "till", "ca"}:
        raise ConfigError(f"unknown setting in [browser]: {', '.join(sorted(unknown))}")
    token = _token(env, "SCOUT_BROWSER_TOKEN")
    if not token.isalnum():
        raise ConfigError("SCOUT_BROWSER_TOKEN must be letters and digits only")
    found = {"browser_ca": _certificate("browser", section.get("ca", ""))}
    for name in ("url", "till"):
        address = section.get(name, "")
        if address == "" and name == "till":
            continue
        if not isinstance(address, str) or not re.fullmatch(
            r"wss://[A-Za-z0-9.-]+:\d{1,5}", address
        ):
            raise ConfigError(
                f"[browser] needs {name}, such as wss://browser.example:9443"
            )
        found[f"browser_{name}"] = f"{address}/{token}"
    return found


def _certificate(name: str, ca) -> str:
    if ca:
        try:
            ssl.create_default_context(cafile=ca)
        except (OSError, TypeError) as e:
            raise ConfigError(f"can't use the certificate in [{name}]: {e}") from e
    return ca


def _service(raw, name: str, env) -> dict:
    """An outside service: its url, its certificate if that's self-signed, and its token."""
    section = raw.get(name, {})
    url = section.get("url", "")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ConfigError(f"[{name}] needs url, starting with https://")
    ca = _certificate(name, section.get("ca", ""))
    token = _token(env, f"SCOUT_{name.upper()}_TOKEN")
    return {f"{name}_url": url, f"{name}_ca": ca, f"{name}_token": token}


def _search(raw, env) -> list[tuple[str, str, str]]:
    names = raw.get("search", [])
    if not isinstance(names, list) or not all(n in [*PROVIDERS] for n in names):
        raise ConfigError(f"search must be a list of: {', '.join(PROVIDERS)}")
    providers = []
    for name in names:
        if name == "searxng":
            url = raw.get("searxng", {}).get("url", "")
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                raise ConfigError("[searxng] needs url")
            providers.append((name, url, ""))
        else:
            providers.append((name, BRAVE_URL, _token(env, "SCOUT_BRAVE_TOKEN", 20)))
    return providers


def _token(env, variable: str, least: int = 32) -> str:
    token = env.get(variable, "")
    if len(token) < least:
        raise ConfigError(
            f"{variable} must be set to a token of {least} characters or more"
        )
    return token
