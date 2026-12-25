"""A first look at prices, before anyone watches anything."""

import pytest
from conftest import catalog_item, described

from tipoff.models import Detail
from tipoff.preview import Preview, suggest_limits
from tipoff.sources import SourceError

POORVIKA = "https://poorvika.example/p/apple-iphone-17-256gb-black"
CROMA = "https://croma.example/p/apple-iphone-17-256gb"
PHONE = {"query": "iPhone 17", "details": [Detail(name="Storage", value="256 GB")]}


@pytest.fixture
def preview(store, shops):
    return Preview(shops.finder(store))


def wish(**changes):
    return described(**(PHONE | changes)).model_copy(update={"target_price": None})


def test_it_shows_the_right_offers_from_everywhere_cheapest_first(preview, shops, store):
    shops.found = [
        catalog_item(89_000_00, title="Apple iPhone 17 256GB", id="a"),
        catalog_item(1_499_00, title="Case for iPhone 17", id="b"),
        catalog_item(84_000_00, title="Apple iPhone 17 256GB, refurbished", id="c"),
        catalog_item(80_000_00, title="Apple iPhone 17 256GB", id="d", availability={"available": False}),
        catalog_item(900_00, title="Apple iPhone 17 256GB", id="e", currency="USD"),
    ]
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    shops.big_shop_sells(store, CROMA, "Apple iPhone 17 512GB", 113_900)

    assert [(item.seller, item.price) for item in preview(wish())] == [
        ("Example Shop", 89_000_00),
        ("Poorvika", 93_900_00),
    ]


def test_one_page_for_each_big_shop_is_enough(preview, shops, store):
    for colour in ("black", "blue", "green"):
        url = f"https://poorvika.example/p/apple-iphone-17-256gb-{colour}"
        shops.big_shop_sells(store, url, "Apple iPhone 17 256GB", 93_900)

    assert len(preview(wish())) == 1


def test_it_can_be_followed_step_by_step(preview, shops, store):
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    *steps, last = preview.live(wish())

    assert all(list(one) == ["steps"] for one in steps)
    assert {step["state"] for step in steps[0]["steps"]} == {"doing"}
    assert {(step["who"], step["says"]) for step in steps[-1]["steps"]} == {
        ("Shopify's catalog", "0 listings"),
        ("Poorvika", "₹93,900"),
    }
    assert [offer["shop"] for offer in last["offers"]] == ["Poorvika"]
    assert last["offers"][0]["known"] is True
    assert last["limits"] == [89_000_00, 84_500_00]


def test_prices_that_are_far_too_low_come_last_and_are_marked(preview, shops, store):
    shops.found = [
        catalog_item(4_199_00, title="Apple iPhone 17 256GB", id="a", seller={"name": "Pay Easy"}),
        catalog_item(87_490_00, title="Apple iPhone 17 256GB", id="b", seller={"name": "Lantern"}),
    ]
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    *_, last = preview.live(wish())

    assert [(offer["shop"], offer["too_cheap"]) for offer in last["offers"]] == [
        ("Lantern", False),
        ("Poorvika", False),
        ("Pay Easy", True),
    ]


def test_if_nothing_answers_it_says_so(preview, shops):
    shops.down = True

    with pytest.raises(SourceError):
        list(preview.live(wish()))


@pytest.mark.parametrize(
    ("price", "limits"),
    [
        (93_900, [89_000, 84_500]),
        (2_797, [2_650, 2_500]),
        (499, [470, 450]),
        (149_900, [142_000, 135_000]),
    ],
)
def test_suggested_limits_are_round_numbers(price, limits):
    assert suggest_limits(price * 100) == [limit * 100 for limit in limits]


def test_a_very_cheap_item_gets_no_silly_suggestions():
    assert suggest_limits(15_00) == []
    assert suggest_limits(None) == []
