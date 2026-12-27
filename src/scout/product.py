"""A product's price, stock and seller, from the JSON-LD that shops put in their pages for Google."""

import json
import re

MAX_OFFERS = 20
_SYMBOLS = {"£": "GBP", "€": "EUR", "$": ""}  # many currencies use $
_PRICE = re.compile(r"\d+(\.\d+)?|\d{1,3}(,\d{3})+(\.\d+)?", re.ASCII)


def find_product(blocks: list[str]) -> dict | None:
    """The first product with an offer, or else the first product. None if there isn't one."""
    products = []
    for block in blocks:
        try:
            products += [
                _product(node)
                for node in _walk(json.loads(block))
                if _is(node, "Product")
            ]
        except (ValueError, RecursionError):  # shops do publish broken JSON
            continue
    return next((p for p in products if p["offers"]), products[0] if products else None)


def _walk(node):
    """Every object in the JSON, outermost first."""
    if isinstance(node, dict):
        yield node
        node = node.values()
    elif not isinstance(node, list):
        return
    for child in node:
        yield from _walk(child)


def _is(node: dict, kind: str) -> bool:
    kinds = node.get("@type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return any(isinstance(k, str) and k.rsplit("/", 1)[-1] == kind for k in kinds)


def _product(node: dict) -> dict:
    offers = []
    for offer in map(_offer, _offers(node)):
        if offer and offer not in offers:  # some shops list the same one twice
            offers.append(offer)
        if len(offers) == MAX_OFFERS:
            break
    return {
        "name": _text(node.get("name")),
        "offers": offers,
    }


def _offers(node: dict):
    """Each offer, and those inside it: some shops put them all in one AggregateOffer."""
    for offer in _list(node.get("offers")):
        yield offer
        if isinstance(offer, dict):
            yield from _list(offer.get("offers"))


def _offer(offer) -> dict | None:
    if not isinstance(offer, dict):
        return None
    spec = next(
        (s for s in _list(offer.get("priceSpecification")) if isinstance(s, dict)), {}
    )
    stock = _text(offer.get("availability")).rsplit("/", 1)[-1]
    # The first that's really a price: some shops leave "price" blank beside a good "lowPrice".
    prices = [offer.get("price"), offer.get("lowPrice"), spec.get("price")]
    price = next((p for p in prices if _price(p) is not None), None)
    currency = offer.get("priceCurrency") or spec.get("priceCurrency")
    found = {
        "price": _price(price),
        "currency": _text(currency) or _SYMBOLS.get(str(price).strip()[:1], ""),
        "stock": stock,  # schema.org's word for it, such as InStock or OutOfStock
        "seller": _text(offer.get("seller")),
    }
    if "highPrice" in offer:
        found["highest_price"] = _price(offer["highPrice"])
    return found if found["price"] is not None or stock else None


def _list(value) -> list:
    return value if isinstance(value, list) else [value]


def _price(value) -> float | None:
    if type(value) in (int, float):
        return float(value) if 0 <= value < 1e9 else None
    value = value.strip() if isinstance(value, str) else ""
    if value[:1] in _SYMBOLS:
        value = value[1:].strip()
    return (
        float(value.replace(",", ""))
        if _PRICE.fullmatch(value) and len(value) < 20
        else None
    )


def _text(value) -> str:
    if isinstance(value, dict):
        value = value.get("name")
    return " ".join(value.split())[:200] if isinstance(value, str) else ""
