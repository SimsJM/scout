import logging

from scout.__main__ import OneLine


def test_an_agent_cannot_forge_a_log_line():
    url = "https://x/\nrequest agent=bob url=https://innocent/\x1b[2J\u2028"
    record = logging.LogRecord(
        "scout", 20, "", 1, "read agent=%s %s", ("ada", url), None
    )
    line = OneLine("%(message)s").format(record)
    assert line == (
        "read agent=ada https://x/\\nrequest agent=bob url=https://innocent/\\x1b[2J\\u2028"
    )


def test_an_error_keeps_its_traceback():
    try:
        raise ValueError("why")
    except ValueError as e:
        about = (type(e), e, e.__traceback__)
    record = logging.LogRecord("scout", 40, "", 1, "failed", (), about)
    assert "\nTraceback" in OneLine("%(message)s").format(record)
