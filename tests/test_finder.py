"""Asking every source at once. One that's down never hides the others."""

import pytest
from conftest import (
    BIG,
    catalog_item,
    described,
    event,
    event_watch,
    flight,
    flight_watch,
    linked,
    product_page,
)

from tipoff.models import Detail
from tipoff.sources import SourceError
from tipoff.steps import Steps

PHONE = {"query": "iPhone 17", "details": [Detail(name="Storage", value="256 GB")]}
POORVIKA = "https://poorvika.example/p/apple-iphone-17-256gb-black"
CROMA = "https://croma.example/p/apple-iphone-17-256gb"


@pytest.fixture
def find(store, shops):
    finder = shops.finder(store)

    def ask(wanted=None, skip=frozenset()):
        ask.steps = Steps()
        return finder(store.add_watch(wanted or described(**PHONE)), ask.steps, skip)

    return ask


def said(steps: Steps) -> dict[str, tuple[str, str]]:
    return {step["who"]: (step["state"], step["says"]) for step in steps.all}


def test_the_catalog_and_every_big_shop_are_asked(find, shops, store):
    shops.found = [catalog_item(89_000_00, title="Apple iPhone 17 256GB")]
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    shops.big_shop_sells(store, CROMA, "Apple iPhone 17 256 GB", 94_900, stock="OutOfStock")
    found = find()

    assert sorted((item.seller, item.price) for item in found.listings) == [
        ("Croma", 94_900_00),
        ("Example Shop", 89_000_00),
        ("Poorvika", 93_900_00),
    ]
    assert {item.seller for item in found.pages} == {"Poorvika", "Croma"}
    assert said(find.steps) == {
        "Shopify's catalog": ("done", "1 listing within your limit"),
        "Poorvika": ("done", "₹93,900"),
        "Croma": ("done", "Sold out"),
    }


def test_the_catalog_gets_the_details_too(find, shops):
    find()

    assert shops.catalog_words == ["iPhone 17 256 GB"]


def test_a_shop_that_is_down_only_misses_out_itself(find, shops, store):
    shops.found = [catalog_item(89_000_00, title="Apple iPhone 17 256GB")]
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    del shops.pages[POORVIKA]
    found = find()

    assert [item.seller for item in found.listings] == ["Example Shop"]
    state, why = said(find.steps)["Poorvika"]
    assert state == "problem"
    assert "doesn't exist" in why


def test_if_everything_is_down_the_check_fails(find, shops):
    shops.down = True

    with pytest.raises(SourceError, match="Shopify"):
        find()


def test_a_page_that_sells_another_version_is_set_aside(find, shops, store):
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 512GB)", 113_900)
    found = find()

    assert found.pages == found.listings == []
    assert [item.url for item in found.misfits] == [POORVIKA]
    assert said(find.steps)["Poorvika"][1] == "Something similar, but not this"


def test_a_second_hand_page_is_set_aside_if_it_has_to_be_new(find, shops, store):
    shops.big_shop_sells(store, POORVIKA, "Store display unit Apple iPhone 17 256GB", 70_000)

    assert find().pages == []
    assert find(described(**PHONE, condition="any")).pages != []


def test_someone_who_only_trusts_big_shops_gets_only_those(find, shops, store):
    shops.found = [catalog_item(89_000_00, title="Apple iPhone 17 256GB")]
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    found = find(described(**PHONE, sellers="known"))

    assert [item.seller for item in found.listings] == ["Poorvika"]
    assert shops.asked == []


def test_it_says_when_no_big_shop_has_it(find, shops, store):
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 (Black, 256GB)", 93_900)
    found = find(described(query="Walking stick", sellers="known"))

    assert found.listings == []
    assert said(find.steps)["Big shops"] == ("done", "None of them lists it")


def test_it_says_when_the_lists_are_still_loading(find):
    find()

    assert said(find.steps)["Big shops"] == ("done", "Still loading their product lists")


def test_a_link_opens_that_page(find, shops):
    shops.page_shows("https://shop.example/lamp", 1_900_00)
    found = find(linked())

    assert [item.price for item in found.listings] == [1_900_00]
    assert said(find.steps) == {"shop.example": ("done", "₹1,900")}


def test_a_trip_asks_google(find, shops):
    shops.google_finds["google_flights"] = {"best_flights": [flight(5_200), flight(6_100, leaves="09:00")]}
    find(flight_watch())
    assert said(find.steps) == {"Google Flights": ("done", "2 offers, from ₹5,200")}

    shops.google_finds["google_events"] = {"events_results": [event()]}
    find(event_watch())
    assert said(find.steps)["Google Events"] == ("done", "1 offer")


# --- the record of what happened --------------------------------------------------------


def test_each_step_is_saved_when_it_starts_and_when_it_ends():
    saved = []
    steps = Steps(lambda now: saved.append([step["state"] for step in now]))
    with steps.step("search", "Reading its page", who="Croma") as step:
        step["says"] = "₹900"

    assert saved == [["doing"], ["done"]]
    assert steps.all == [{"about": "search", "who": "Croma", "says": "₹900", "state": "done"}]


def test_a_bug_leaves_no_step_running_and_no_details():
    steps = Steps()
    with pytest.raises(ZeroDivisionError), steps.step("search", "Reading"):
        raise ZeroDivisionError("secret internals")

    assert steps.all[0]["state"] == "problem"
    assert "secret" not in steps.all[0]["says"]


def test_the_shops_in_these_tests_are_made_up():
    assert all(".example" in shop.list for shop in BIG)
    assert product_page("Kettle", 999)
