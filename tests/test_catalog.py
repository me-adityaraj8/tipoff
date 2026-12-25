"""Searching Shopify's open catalog."""

import json

import httpx2
import pytest

from tipoff.sources import SourceError
from tipoff.sources.catalog import Catalog


def variant(**changes) -> dict:
    return {
        "id": "gid://shopify/ProductVariant/1",
        "title": "Phone 256GB",
        "url": "https://shop.example/phone?shclid=abc",
        "price": {"amount": 95_000_00, "currency": "INR"},
        "list_price": {"amount": 110_000_00, "currency": "INR"},
        "availability": {"available": True},
        "options": [{"name": "Storage", "label": "256GB"}, {"name": "Color", "label": "Blue"}],
        "seller": {"name": "Example Shop"},
        "condition": ["new"],
        "description": {"plain": "<p>Sealed&nbsp;box</p>"},
    } | changes


LINK = "https://shop.example/phone?shclid=abc"


def catalog(*variants, status=200, body=None):
    """A catalog that answers with these listings, and the list of questions it was asked."""
    asked = []

    def answer(request):
        asked.append(json.loads(request.content)["params"]["arguments"]["catalog"])
        products = [{"title": v["title"], "variants": [v]} for v in variants]
        answer_body = body or {"result": {"structuredContent": {"products": products}}}
        return httpx2.Response(status, json=answer_body)

    return Catalog(country="IN", currency="INR", transport=httpx2.MockTransport(answer)), asked


def test_a_result_becomes_a_listing():
    shops, _ = catalog(variant())
    [found] = shops.search("phone")

    assert (found.price, found.currency, found.full_price) == (95_000_00, "INR", 110_000_00)
    assert (found.seller, found.condition, found.available) == ("Example Shop", "new", True)
    assert (found.title, found.description) == ("Phone 256GB, Blue", "Sealed box")
    assert found.source == "catalog"


def test_the_shops_link_is_kept_exactly_as_given():
    shops, _ = catalog(variant())

    assert shops.search("phone")[0].url == "https://shop.example/phone?shclid=abc"


@pytest.mark.parametrize(
    ("label", "condition"),
    [
        (["new"], "new"),
        (["secondhand"], "used"),
        (["new", "secondhand"], "used"),
        ([], "unknown"),
        (None, "unknown"),
    ],
)
def test_conditions(label, condition):
    shops, _ = catalog(variant(condition=label))

    assert shops.search("phone")[0].condition == condition


def test_it_asks_only_for_what_it_needs():
    shops, asked = catalog()
    shops.search("phone", max_price=100_000_00, condition="new")

    assert asked[0]["query"] == "phone"
    assert asked[0]["filters"] == {
        "ships_to": {"country": "IN"},
        "available": True,
        "price": {"max": 100_000_00},
        "condition": ["new"],
    }


def pages(*pages: list[dict], more: bool = False):
    """A catalog that answers with one page after another, and the list of questions it was asked."""
    asked = []

    def answer(request):
        asked.append(json.loads(request.content)["params"]["arguments"]["catalog"])
        number = len(asked)
        products = [{"title": v["title"], "variants": [v]} for v in pages[number - 1]]
        page = {"cursor": f"after page {number}", "has_next_page": more or number < len(pages)}
        content = {"products": products, "pagination": page}
        return httpx2.Response(200, json={"result": {"structuredContent": content}})

    return Catalog(country="IN", currency="INR", transport=httpx2.MockTransport(answer)), asked


def test_a_search_reads_a_second_page():
    shops, asked = pages([variant(id="a")], [variant(id="b", title="Another phone")])

    assert [found.id for found in shops.search("phone", max_price=100_000_00)] == ["a", "b"]
    assert asked[1] == asked[0] | {"pagination": {"cursor": "after page 1"}}


def test_a_search_never_reads_more_than_two_pages():
    shops, asked = pages([variant(id="a")], [variant(id="b")], more=True)
    shops.search("phone")

    assert len(asked) == 2


def test_a_damaged_listing_alone_on_a_page_does_not_hide_the_others():
    shops, _ = pages([variant(id="ok")], [variant(price=None)])

    assert [found.id for found in shops.search("phone")] == ["ok"]


def test_offers_that_look_the_same_count_once():
    same = [variant(id="2"), variant(id="1"), variant(id="3")]
    others = [
        variant(id="4", price={"amount": 94_000_00, "currency": "INR"}),
        variant(id="5", title="Phone 1TB"),
    ]
    shops, _ = catalog(*same, *others)

    # Always the same one of the three, or the next check would call another one new.
    assert [found.id for found in shops.search("phone")] == ["1", "4", "5"]


def test_a_title_is_a_single_line():
    shops, _ = catalog(variant(title="Phone\n 256GB ", options=None, seller={"name": " Example\tShop "}))
    [found] = shops.search("phone")

    assert (found.title, found.seller) == ("Phone 256GB", "Example Shop")


def test_results_without_a_price_or_link_are_skipped():
    shops, _ = catalog(variant(price=None), variant(url=None), variant(id="ok"))

    assert [found.id for found in shops.search("phone")] == ["ok"]


@pytest.mark.parametrize(
    "damage",
    [
        {"id": None},
        {"title": 5},
        {"price": "95,000"},
        {"price": {"amount": "free", "currency": "INR"}},
        {"price": {"amount": True, "currency": "INR"}},
        {"price": {"amount": 10**30, "currency": "INR"}},
        {"price": {"amount": 95_000_00, "currency": 5}},
        {"seller": "Example Shop"},
        {"options": ["Blue"]},
    ],
    ids=str,
)
def test_a_damaged_listing_does_not_hide_the_others(damage):
    shops, _ = catalog(variant(**damage), variant(id="ok"))

    assert [found.id for found in shops.search("phone")] == ["ok"]


@pytest.mark.parametrize("amount", [None, 0, "none", 10**30])
def test_an_odd_crossed_out_price_is_ignored(amount):
    shops, _ = catalog(variant(list_price={"amount": amount, "currency": "INR"}))

    assert shops.search("phone")[0].full_price is None


def test_if_no_listing_can_be_read_that_is_reported():
    # Otherwise a change in Shopify's format would look like "nothing found" forever.
    shops, _ = catalog(variant(price={"amount": "95000.00", "currency": "INR"}), variant(price=None))

    with pytest.raises(SourceError, match="can't read"):
        shops.search("phone")


def test_no_results_is_not_a_problem():
    shops, _ = catalog()

    assert shops.search("phone") == []


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (429, {}),
        (500, {}),
        (200, {"error": {"code": -32602, "message": "Invalid params"}}),
        (200, {"result": {}}),
        (200, {"result": {"structuredContent": {"products": None}}}),
        (200, {"result": {"structuredContent": {"products": ["phone"]}}}),
    ],
)
def test_a_failed_search_is_reported_and_never_mistaken_for_no_results(status, body):
    shops, _ = catalog(status=status, body=body or {"nothing": True})

    with pytest.raises(SourceError):
        shops.search("phone")


def test_a_link_that_is_not_a_web_address_is_skipped():
    # It would end up behind a button on the page, and javascript: would run there.
    shops, _ = catalog(variant(url="javascript:alert(1)"), variant(id="ok"))

    assert [found.id for found in shops.search("phone")] == ["ok"]


# --- pictures -------------------------------------------------------------------


def test_a_picture_comes_along_in_a_small_size():
    photos = [{"type": "image", "url": "https://cdn.shopify.com/s/files/phone.png?v=1"}]
    shops, _ = catalog(variant(media=photos))

    assert shops.search("phone")[0].picture == "https://cdn.shopify.com/s/files/phone.png?v=1&width=400"


def test_a_picture_from_elsewhere_is_left_as_it_is():
    shops, _ = catalog(variant(media=[{"type": "image", "url": "https://img.example/phone.png"}]))

    assert shops.search("phone")[0].picture == "https://img.example/phone.png"


@pytest.mark.parametrize(
    "media",
    [
        None,
        "photo.png",
        [],
        [5],
        [{"type": "image"}],
        [{"type": "image", "url": 5}],
        [{"type": "video", "url": "https://img.example/phone.mp4"}],
        [{"type": "image", "url": "javascript:alert(1)"}],
    ],
    ids=str,
)
def test_an_odd_picture_is_no_reason_to_drop_a_listing(media):
    shops, _ = catalog(variant(media=media))

    assert [found.picture for found in shops.search("phone")] == [""]


# --- looking a listing up again ---------------------------------------------------


def test_a_listing_can_be_looked_up_again_by_its_link():
    shops, asked = catalog(variant(price={"amount": 89_000_00, "currency": "INR"}, inputs=[{"id": LINK}]))
    found = shops.look_up([LINK])

    assert found[LINK].price == 89_000_00
    assert asked[0]["ids"] == [LINK]
    assert asked[0]["filters"] == {"available": False}  # so that sold-out ones come back too


def test_a_listing_that_is_gone_is_left_out():
    shops, _ = catalog(variant(inputs=[{"id": LINK}]))

    assert set(shops.look_up([LINK, "https://shop.example/gone"])) == {LINK}


def test_another_version_that_comes_along_is_not_mistaken_for_the_one_asked_for():
    asked_for = variant(inputs=[{"id": LINK}])
    sibling = variant(id="other", price={"amount": 1_00, "currency": "INR"})  # it has no "inputs"
    shops, _ = catalog(sibling, asked_for, sibling)

    assert shops.look_up([LINK])[LINK].price == 95_000_00


@pytest.mark.parametrize("inputs", [None, 5, [5], [{"id": None}], [{"id": ["a"]}]], ids=str)
def test_an_answer_that_does_not_say_what_it_belongs_to_is_ignored(inputs):
    shops, _ = catalog(variant(inputs=inputs))

    assert shops.look_up([LINK]) == {}


def test_a_failed_look_up_is_not_mistaken_for_a_listing_that_is_gone():
    shops, _ = catalog(status=503)

    with pytest.raises(SourceError):
        shops.look_up([LINK])


def test_people_who_want_the_same_share_one_search(shops, monkeypatch):
    """Only for a few minutes, because Shopify's prices may not be kept for more than ten."""
    from tipoff.sources import catalog as module

    now = [0.0]
    monkeypatch.setattr(module, "now", lambda: now[0])
    shops.sells(95_000_00)
    shared = Catalog("IN", "INR", transport=httpx2.MockTransport(shops.answer), share_for=300)
    assert shared.search("iPhone 17") == shared.search("iPhone 17")
    assert len(shops.catalog_words) == 1
    shared.search("iPhone 17", max_price=90_000_00)
    assert len(shops.catalog_words) == 2
    now[0] += 301
    shared.search("iPhone 17")
    assert len(shops.catalog_words) == 3
