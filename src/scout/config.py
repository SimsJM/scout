"""Settings from scout.toml, and each Agent's token from the environment. Checked at start-up."""

import hashlib
import re
import ssl
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

SETTINGS = {"listen", "port", "cert", "key", "agents"}


class ConfigError(Exception):
    """Something in the settings stops Scout from starting."""


@dataclass(frozen=True)
class Config:
    listen: str
    port: int
    cert: str
    key: str
    agents: dict[str, str]  # SHA-256 of the token -> Agent name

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

    if unknown := raw.keys() - SETTINGS:
        raise ConfigError(f"unknown setting: {', '.join(sorted(unknown))}")
    if missing := SETTINGS - raw.keys():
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

    names = raw["agents"]
    if (
        not isinstance(names, list)
        or not names
        or not all(
            isinstance(n, str) and re.fullmatch(r"[a-z][a-z0-9_]*", n) for n in names
        )
        or len(set(names)) != len(names)
    ):
        raise ConfigError(
            'agents must be a list of different lower-case names, such as ["ada"]'
        )
    agents = {}
    for name in names:
        variable = f"SCOUT_TOKEN_{name.upper()}"
        token = env.get(variable, "")
        if len(token) < 32:
            raise ConfigError(
                f"{variable} must be set to a token of 32 characters or more"
            )
        if digest(token) in agents:
            raise ConfigError(f"{name} and {agents[digest(token)]} have the same token")
        agents[digest(token)] = name
    return Config(raw["listen"], raw["port"], raw["cert"], raw["key"], agents)
