import asyncio
import io
import json
import time
import urllib.error

import pytest

import scout.details
from scout.details import Details, DetailsError, hide

HOME = {"LS1 1AA": "{{home.postcode}}", "1 High St": "{{home.line1}}"}


@pytest.mark.parametrize(
    ("shown", "hidden"),
    [
        (
            "Deliver to 1 High St, LS1 1AA",
            "Deliver to {{home.line1}}, {{home.postcode}}",
        ),
        ("ls11aa and 1 high-st", "{{home.postcode}} and {{home.line1}}"),
        (
            "<https://s.com/?pc=LS1%201AA&a=1+High+St>",
            "<https://s.com/?pc={{home.postcode}}&a={{home.line1}}>",
        ),
        (
            "/a=Leeds%20LS1%201AA%2C and LS1  1AA",
            "/a=Leeds%20{{home.postcode}}%2C and {{home.postcode}}",
        ),
        ("1 High Street, XLS1 1AAB", "1 High Street, XLS1 1AAB"),
    ],
)
def test_values_are_hidden_from_the_agent(shown, hidden):
    assert hide(shown, HOME) == hidden


def test_hiding_copes_with_odd_values():
    assert hide("a@b.co a%40b.co", {"a@b.co": "{{me}}"}) == "{{me}} {{me}}"
    assert hide("UK and a.c", {"UK": "{{x}}", "a.c": "{{y}}"}) == "UK and {{y}}"
    # A value that is also in a placeholder's name.
    assert hide("home 12345", {"home": "{{x.y}}", "12345": "{{home.z}}"}) == (
        "{{x.y}} {{home.z}}"
    )
    # Braces of the page's own hide nothing from Scout.
    assert hide("{{LS1 1AA}}", HOME) == "{{{{home.postcode}}}}"
    found = {"price": 221.0, "names": ["221", {"at": "221"}]}
    assert hide(found, {"221": "{{x}}"}) == {
        "price": 221.0,
        "names": ["{{x}}", {"at": "{{x}}"}],
    }
    assert hide("abc", {"abc": r"{{\\1}}"}) == r"{{\\1}}"  # not read as a pattern


def fill(monkeypatch, answer):
    sent = []

    def fetch(url, body, headers, timeout, ca):
        sent.append((url, body, headers))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(scout.details, "fetch_json", fetch)
    details = Details("https://d.example/fill", "t" * 32, "", 10)
    return asyncio.run(details.fill(["{{home.postcode}}"], "shop.com")), sent


def test_the_provider_is_told_what_and_where(monkeypatch):
    values, [(url, body, headers)] = fill(monkeypatch, {"texts": ["LS1 1AA"]})
    assert values == ["LS1 1AA"]
    assert url == "https://d.example/fill"
    assert body == {"texts": ["{{home.postcode}}"], "to": "shop.com"}
    assert headers == {"Authorization": "Bearer " + "t" * 32}


def refusal(body):
    return urllib.error.HTTPError("u", 400, "Bad", {}, io.BytesIO(body))


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (
            refusal(json.dumps({"error": "no detail called home"}).encode()),
            "no detail called",
        ),
        (refusal(b"<html>"), "status 400"),
        (TimeoutError("secret"), "TimeoutError"),
        ({"texts": []}, "ValueError"),
        ({"texts": ["a\nb"]}, "ValueError"),
        ({"texts": ["a" * 501]}, "ValueError"),
        ({"texts": [None]}, "AttributeError"),
        ({"texts": "a"}, "ValueError"),
        ({}, "KeyError"),
        ([], "TypeError"),
    ],
)
def test_anything_but_the_values_is_a_refusal(monkeypatch, answer, why):
    with pytest.raises(DetailsError, match=why) as e:
        fill(monkeypatch, answer)
    assert "secret" not in str(e.value)


def test_a_page_of_plus_signs_does_not_hold_scout_up():
    began = time.monotonic()
    hide("+" * 50_000, {"+447700900123": "{{phone}}"})
    assert time.monotonic() - began < 5
