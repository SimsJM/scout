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
        ("PostcodeLS1 1AAUnited Kingdom", "Postcode{{home.postcode}}United Kingdom"),
        ("LS1\u200b1AA LS1%E2%80%8B1AA", "{{home.postcode}} {{home.postcode}}"),
        ("11 High St", "11 High St"),
    ],
)
def test_values_are_hidden_from_the_agent(shown, hidden):
    assert hide(shown, HOME) == hidden


def test_hiding_copes_with_odd_values():
    assert hide("a@b.co a%40b.co", {"a@b.co": "{{me}}"}) == "{{me}} {{me}}"
    assert hide("UK, ac, a.cd", {"UK": "{{x}}", "a.c": "{{z}}", "a.cd": "{{y}}"}) == (
        "UK, ac, {{y}}"
    )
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


@pytest.mark.parametrize(
    "value", ["+447700900123", "07700 900123", "+44 (0)7700 900123"]
)
def test_a_phone_number_is_hidden_in_any_usual_form(value):
    for shown in (
        *("07700 900123", "+447700900123", "+44 (0)7700 900 123", "(07700) 900123"),
        *("0044 7700-900-123", "%2B447700900123", "Tel07700900123"),
    ):
        assert "900" not in hide(shown, {value: "{{phone}}"}), shown


def test_punctuation_does_not_matter():
    home = {"Flat 2, 10 High Street": "{{line1}}", "St John's Rd": "{{line2}}"}
    assert hide("Flat 2 10 High Street, St Johns Rd", home) == "{{line1}}, {{line2}}"
    assert hide("Flat 2, 10 High Streets", home) == "{{line1}}s"


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("+447700900123", "+" * 50_000),
        ("+447700900123", "+4" * 25_000),
        ("Flat 12, 10 Wellington Road, Leeds", "Flat 12, 10 Wellington Road, Leex "),
        ("Flat 12, 10 Wellington Road, Leeds", "F%20l-_a%2Ct " * 5_000),
        ("20202020202020202020x1", "%20" * 20_000),
        ("111111111111111111111x", "1%201-" * 10_000),
        ("Straße é é é é é é é é é 1", "é%C3%A9 " * 5_000),
    ],
)
def test_no_page_can_hold_scout_up(value, shown):
    began = time.monotonic()
    hide(shown * 2, {value: "{{x}}"})
    assert time.monotonic() - began < 5
