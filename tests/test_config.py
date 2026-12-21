import subprocess
import sys

import pytest

from scout.config import ConfigError, load

TOKEN = "a" * 32
ENV = {"SCOUT_TOKEN_ADA": TOKEN}


def write(tmp_path, cert_dir, **changes):
    values = {"listen": '"127.0.0.1"', "port": "8443", "agents": '["ada"]'} | changes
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
        ({"agents": "[]"}, ENV, "agents must be"),
        ({"agents": '["Ada!"]'}, ENV, "agents must be"),
        ({"agents": '["ada", "ada"]'}, ENV, "agents must be"),
        ({"cert": '"/nope.pem"'}, ENV, "certificate"),
        ({"port": "= ="}, ENV, "not valid TOML"),
        ({}, {}, "SCOUT_TOKEN_ADA"),
        ({}, {"SCOUT_TOKEN_ADA": "short"}, "SCOUT_TOKEN_ADA"),
        ({"agents": '["ada", "bob"]'}, ENV | {"SCOUT_TOKEN_BOB": TOKEN}, "same token"),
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
