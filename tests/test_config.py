import subprocess
import sys
from pathlib import Path

import pytest

from scout.config import ConfigError, load

TOKEN = "a" * 32
ENV = {"SCOUT_TOKEN_ADA": TOKEN}
SLACK = {"agents": '{ ada = { channel = "slack" } }'}
TELEGRAM = {"agents": '{ ada = { channel = "telegram" } }'}
APPROVER = {"agents": '{ ada = { channel = "approver" } }'}


def write(tmp_path, cert_dir, **changes):
    values = {
        "listen": '"127.0.0.1"',
        "port": "8443",
        "agents": "{ ada = {} }",
    } | changes
    values |= {
        "cert": f'"{cert_dir}/cert.pem"',
        "key": f'"{cert_dir}/key.pem"',
    } | changes
    path = tmp_path / "scout.toml"
    path.write_text("\n".join(f"{k} = {v}" for k, v in values.items() if v))
    return path


def test_good_config(tmp_path, cert):
    config = load(write(tmp_path, cert), ENV)
    assert (config.listen, config.port) == ("127.0.0.1", 8443)
    assert list(config.agents.values()) == ["ada"]
    assert TOKEN not in repr(config)


@pytest.mark.parametrize(
    ("changes", "env", "message"),
    [
        ({"port": None}, ENV, "port is missing"),
        ({"port": '"8443"'}, ENV, "port must be"),
        ({"port": "true"}, ENV, "port must be"),
        ({"port": "70000"}, ENV, "port must be"),
        ({"prot": "1"}, ENV, "unknown setting: prot"),
        ({"agents": "{}"}, ENV, "each Agent needs"),
        ({"agents": '["ada"]'}, ENV, "each Agent needs"),
        ({"agents": "{ Ada = {} }"}, ENV, "each Agent needs"),
        ({"agents": '{ ada = "telegram" }'}, ENV, "each Agent needs"),
        (
            {"agents": "{ ada = { chanel = 1 } }"},
            ENV,
            "unknown setting for ada: chanel",
        ),
        ({"agents": '{ ada = { channel = "email" } }'}, ENV, "channel must be one of"),
        ({"agents": '{ ada = { channel = "in-agent" } }'}, ENV, "not a safeguard"),
        ({"approval_seconds": "5"}, ENV, "approval_seconds must be"),
        ({"sites": "1"}, ENV, "sites must be"),
        ({"search": '"brave"'}, ENV, "search must be"),
        ({"search": '["bing"]'}, ENV, "search must be"),
        ({"search": '[["brave"]]'}, ENV, "search must be"),
        ({"search": '["searxng"]'}, ENV, "needs url"),
        ({"search": '["brave"]'}, ENV, "SCOUT_BRAVE_TOKEN"),
        ({"telegram": "1"}, ENV, "telegram must be a section"),
        (TELEGRAM, ENV, "owner"),
        (TELEGRAM | {"telegram": '{ owner = "me" }'}, ENV, "owner"),
        (TELEGRAM | {"telegram": "{ owner = 7 }"}, ENV, "SCOUT_TELEGRAM_TOKEN"),
        (SLACK | {"slack": '{ owner = "@jamie" }'}, ENV, "member ID"),
        (SLACK | {"slack": '{ owner = "U012AB3CD" }'}, ENV, "SCOUT_SLACK_BOT_TOKEN"),
        (
            SLACK | {"slack": '{ owner = "U012AB3CD" }'},
            ENV | {"SCOUT_SLACK_BOT_TOKEN": "x" * 40},
            "SCOUT_SLACK_APP_TOKEN",
        ),
        (APPROVER, ENV, "https://"),
        (APPROVER | {"approver": '{ url = "http://a.example/" }'}, ENV, "https://"),
        (
            APPROVER | {"approver": '{ url = "https://a.example/" }'},
            ENV,
            "SCOUT_APPROVER_TOKEN",
        ),
        (
            APPROVER | {"approver": '{ url = "https://a.example/", ca = "/nope.pem" }'},
            ENV,
            r"certificate in \[approver\]",
        ),
        ({"cert": '"/nope.pem"'}, ENV, "certificate"),
        ({"port": "= ="}, ENV, "not valid TOML"),
        ({}, {}, "SCOUT_TOKEN_ADA"),
        ({}, {"SCOUT_TOKEN_ADA": "short"}, "SCOUT_TOKEN_ADA"),
        (
            {"agents": "{ ada = {}, bob = {} }"},
            ENV | {"SCOUT_TOKEN_BOB": TOKEN},
            "same token",
        ),
    ],
)
def test_bad_config(tmp_path, cert, changes, env, message):
    with pytest.raises(ConfigError, match=message):
        load(write(tmp_path, cert, **changes), env)


def test_missing_file_stops_start_up_with_a_message(tmp_path):
    run = subprocess.run(
        [sys.executable, "-m", "scout", tmp_path / "nope.toml"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 2
    assert run.stderr.startswith("Scout can't start: ")
    assert "Traceback" not in run.stderr


def test_each_agent_has_its_own_channel(tmp_path, cert):
    both = {
        "agents": '{ ada = { channel = "telegram" }, bob = { channel = "approver" }, cy = {} }',
        "telegram": "{ owner = 7 }",
        "approver": '{ url = "https://a.example/ask" }',
    }
    env = {f"SCOUT_TOKEN_{n}": n * 32 for n in ("ADA", "BOB", "CY")}
    env |= {"SCOUT_TELEGRAM_TOKEN": "t" * 40, "SCOUT_APPROVER_TOKEN": "p" * 40}
    config = load(write(tmp_path, cert, **both), env)
    assert config.channels == {"ada": "telegram", "bob": "approver", "cy": "none"}
    assert config.telegram_owner == 7
    assert "tttt" not in repr(config)
    assert "pppp" not in repr(config)


def test_the_example_config_loads(tmp_path, cert):
    text = (
        Path("scout.example.toml")
        .read_text()
        .replace('"cert.pem"', f'"{cert}/cert.pem"')
    )
    path = tmp_path / "scout.toml"
    path.write_text(text.replace('"key.pem"', f'"{cert}/key.pem"'))
    config = load(
        path, ENV | {"SCOUT_TELEGRAM_TOKEN": "t" * 40, "SCOUT_BRAVE_TOKEN": "b" * 31}
    )
    assert config.channels == {"ada": "telegram"}
    assert [name for name, *_ in config.search] == ["searxng", "brave"]
    assert "bbbb" not in repr(config)


def test_listing_and_forgetting_always_allowed_sites(tmp_path, cert):
    sites = tmp_path / "sites.json"
    sites.write_text('{"ada": ["argos.co.uk", "ikea.com"]}')
    path = write(tmp_path, cert, sites=f'"{sites}"')

    def scout(*args):
        run = [sys.executable, "-m", "scout", *args, path]
        done = subprocess.run(run, capture_output=True, text=True, check=False, env=ENV)
        return done.returncode, done.stdout.strip()

    assert scout("sites") == (0, "ada: argos.co.uk, ikea.com")
    assert scout("forget", "ada", "ikea.com") == (0, "Forgotten.")
    assert scout("forget", "ada", "ikea.com")[0] == 1
    assert scout("sites") == (0, "ada: argos.co.uk")


def test_a_details_provider(tmp_path, cert):
    section = {"details": '{ url = "https://d.example/fill" }'}
    with pytest.raises(ConfigError, match="SCOUT_DETAILS_TOKEN"):
        load(write(tmp_path, cert, **section), ENV)
    config = load(
        write(tmp_path, cert, **section), ENV | {"SCOUT_DETAILS_TOKEN": "d" * 32}
    )
    assert config.details_url == "https://d.example/fill"
    assert "d" * 32 not in repr(config)
    with pytest.raises(ConfigError, match=r"\[details\] needs url"):
        load(write(tmp_path, cert, details='{ url = "http://d.example" }'), ENV)


BROWSER = '{ url = "wss://browser:9443", till = "wss://scout.example:9444" }'
CHECKOUT = '{ url = "https://q.example/checkout" }'
TOKENS = {"SCOUT_BROWSER_TOKEN": "b" * 32, "SCOUT_CHECKOUT_TOKEN": "c" * 32}


def test_a_checkout(tmp_path, cert):
    path = write(tmp_path, cert, browser=BROWSER, checkout=CHECKOUT)
    config = load(path, ENV | TOKENS)
    assert config.browser_url == "wss://browser:9443/" + "b" * 32
    assert config.browser_till == "wss://scout.example:9444/" + "b" * 32
    assert config.checkout_url == "https://q.example/checkout"
    for token in TOKENS.values():
        assert token not in repr(config)


@pytest.mark.parametrize(
    ("changes", "env", "message"),
    [
        ({"checkout": CHECKOUT}, {}, "needs a browser of its own"),
        (
            {"checkout": CHECKOUT, "browser": '{ url = "wss://browser:9443" }'},
            {},
            "needs a browser of its own",
        ),
        ({"browser": '{ url = "ws://browser:9443" }'}, {}, "needs url, such as wss"),
        ({"browser": '{ url = "wss://browser:9443/x" }'}, {}, "needs url, such as wss"),
        ({"browser": '{ url = "wss://b:1", tll = "x" }'}, {}, "unknown setting"),
        ({"browser": BROWSER}, {"SCOUT_BROWSER_TOKEN": "short"}, "SCOUT_BROWSER_TOKEN"),
        ({"browser": BROWSER}, {"SCOUT_BROWSER_TOKEN": "/" * 32}, "letters and digits"),
    ],
)
def test_a_bad_checkout(tmp_path, cert, changes, env, message):
    with pytest.raises(ConfigError, match=message):
        load(write(tmp_path, cert, **changes), ENV | TOKENS | env)
