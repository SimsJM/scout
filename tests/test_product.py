import json

import pytest

from scout.product import find_product

KETTLE = {
    "@context": "https://schema.org",
    "@type": "Product",
    "name": " Steel\n kettle ",
    "offers": {
        "@type": "Offer",
        "price": "1,299.99",
        "priceCurrency": "GBP",
        "availability": "https://schema.org/InStock",
        "seller": {"@type": "Organization", "name": "Argos"},
    },
}
FOUND = {
    "name": "Steel kettle",
    "offers": [
        {"price": 1299.99, "currency": "GBP", "stock": "InStock", "seller": "Argos"}
    ],
}


@pytest.mark.parametrize(
    "page",
    [
        KETTLE,
        [KETTLE],
        {"@graph": [{"@type": "BreadcrumbList"}, KETTLE]},
        KETTLE | {"@type": ["Product", "Thing"]},
        KETTLE | {"@type": "http://schema.org/Product"},
        {"@type": "ProductGroup", "hasVariant": [KETTLE]},
        {"@type": "WebPage", "mainEntity": KETTLE},
    ],
)
def test_where_shops_put_the_product(page):
    assert find_product([json.dumps(page)]) == FOUND


def test_broken_json_is_skipped():
    assert find_product(["{oops", "[" * 100_000, json.dumps(KETTLE)]) == FOUND


@pytest.mark.parametrize(
    "blocks", [[], ["{}"], ["null"], ['"Product"'], ['{"@type": "Recipe"}']]
)
def test_no_product(blocks):
    assert find_product(blocks) is None


@pytest.mark.parametrize(
    ("offer", "price"),
    [
        ({"price": 5}, 5.0),
        ({"price": "5.00"}, 5.0),
        ({"price": 0}, 0.0),
        ({"lowPrice": "3", "highPrice": "9"}, 3.0),
        ({"priceSpecification": {"price": "7.5"}}, 7.5),
        ({"priceSpecification": [{"price": 7.5}]}, 7.5),
        ({"price": "£1,299.99"}, 1299.99),
        ({"price": "$ 5"}, 5.0),
        ({"price": "", "lowPrice": "3"}, 3.0),
        ({"price": "from £5"}, None),  # not a number, so not guessed at
        ({"price": "£"}, None),
        ({"price": "1.299,00"}, None),
        ({"price": True}, None),
        ({"price": -1}, None),
        ({"price": "٥"}, None),
        ({"price": {"value": 5}}, None),
    ],
)
def test_prices(offer, price):
    offer["availability"] = "InStock"
    product = KETTLE | {"offers": [offer]}
    assert find_product([json.dumps(product)])["offers"][0]["price"] == price


@pytest.mark.parametrize(
    ("offer", "currency"),
    [
        ({"price": "£5"}, "GBP"),
        ({"price": "$5"}, ""),
        ({"price": "$5", "priceCurrency": "AUD"}, "AUD"),
        ({"price": 5}, ""),
    ],
)
def test_the_currency_from_a_symbol(offer, currency):
    [found] = find_product([json.dumps(KETTLE | {"offers": offer})])["offers"]
    assert found["currency"] == currency


def test_offers_inside_an_offer():
    group = {"@type": "AggregateOffer", "offers": [{"price": "5"}, {"price": "6"}]}
    found = find_product([json.dumps(KETTLE | {"offers": group})])
    assert [offer["price"] for offer in found["offers"]] == [5, 6]


def test_a_product_with_an_offer_comes_first():
    related = {"@type": "Product", "name": "Related"}
    assert find_product([json.dumps([related, KETTLE])]) == FOUND
    assert find_product([json.dumps(related)]) == {"name": "Related", "offers": []}


def test_a_page_cannot_flood_the_agent():
    offers = [{"price": n, "seller": "x" * 9_999} for n in range(999)] + ["junk", None]
    found = find_product([json.dumps(KETTLE | {"offers": offers})])
    assert len(found["offers"]) == 20
    assert len(found["offers"][0]["seller"]) == 200


def test_the_same_offer_listed_twice_is_shown_once():
    offer = {"price": "0.79", "priceCurrency": "GBP", "availability": "InStock"}
    block = json.dumps({"@type": "Product", "name": "Box", "offers": [offer, offer]})
    assert len(find_product([block])["offers"]) == 1
