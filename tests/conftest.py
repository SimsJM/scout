import subprocess

import pytest


@pytest.fixture(scope="session")
def cert(tmp_path_factory):
    """A throwaway self-signed certificate for localhost."""
    d = tmp_path_factory.mktemp("cert")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        + ["-keyout", d / "key.pem", "-out", d / "cert.pem", "-subj", "/CN=localhost"]
        + ["-addext", "subjectAltName=DNS:localhost"],
        check=True,
        capture_output=True,
    )
    return d
