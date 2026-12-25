"""What a deal looks like when you open the page, maybe hours after it was found."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import (
    catalog_item,
    described,
    event,
    event_watch,
    flight,
    flight_watch,
    hotel,
    hotel_watch,
    linked,
    listing,
)

from tipoff.deals import DealsNow
from tipoff.models import Decision
from tipoff.rules import RuleJudge

PHONE = "https://shop.example/iphone"
LAMP = "https://shop.example/lamp"


class Clock:
    def __init__(self):
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def deals_now(store, shops, clock):
    return DealsNow(store, shops.catalog, clock)


@pytest.fixture
def found(store):
    """Save a deal, as a check does when the judge likes a listing."""

    def save(new=None, **changes) -> int:
        store.add_watch(new or described())
        item = listing(**changes)
        seen = item if item.source == "page" else None
        store.finish_check(store.take_next_check(), [Decision(item, True, "A real one.", "test")], seen)
        return store.recent_alerts()[0]["items"][0]["id"]

    return save


def test_a_deal_gets_todays_price_and_a_picture(deals_now, found, shops, clock):
    deal = found(price=95_000_00)
    photo = {"type": "image", "url": "https://img.example/phone.png"}
    shops.found = [catalog_item(93_500_00, media=[photo])]

    assert deals_now() == {
        deal: {
            "price": 93_500_00,
            "currency": "INR",
            "available": True,
            "changed": True,
            "picture": "https://img.example/phone.png",
            "checked_at": clock.now,
        }
    }


def test_a_price_that_stayed_the_same_is_recognised_without_having_kept_it(deals_now, found, shops, sql):
    deal = found(id="gid://shopify/ProductVariant/1", price=95_000_00)
    sql("UPDATE decisions SET price = NULL")  # as it is after ten minutes
    shops.sells(95_000_00)

    assert deals_now()[deal]["changed"] is False


def test_a_deal_that_sold_out_says_so(deals_now, found, shops):
    deal = found()
    shops.sells(95_000_00, availability={"available": False})

    assert deals_now()[deal]["available"] is False
    assert deals_now()[deal]["price"] == 95_000_00


def test_a_deal_that_is_gone_has_no_price(deals_now, found, shops):
    deal = found()
    shops.found = []

    assert deals_now()[deal]["available"] is False
    assert deals_now()[deal]["price"] is None


def test_a_price_is_kept_for_ten_minutes_and_then_asked_for_again(deals_now, found, shops, clock):
    # That's as long as Shopify allows, and it means that a page left open doesn't ask all the time.
    deal = found()
    shops.sells(95_000_00)
    deals_now()
    shops.sells(99_000_00)

    clock.now += timedelta(minutes=9)
    assert deals_now()[deal]["price"] == 95_000_00
    clock.now += timedelta(minutes=2)
    assert deals_now()[deal]["price"] == 99_000_00
    assert shops.asked == ["lookup_catalog"] * 2


def test_old_prices_are_forgotten_even_if_nobody_opens_the_page_again(deals_now, found, shops, clock):
    found()
    shops.sells(95_000_00)
    deals_now()
    clock.now += timedelta(minutes=11)
    deals_now.forget_old()

    assert "9500000" not in repr(vars(deals_now))


def test_all_new_deals_are_asked_for_at_once(deals_now, found, shops):
    first = found(url=PHONE)
    second = found(described(query="Kindle"), id="k", url="https://shop.example/kindle")
    shops.found = [catalog_item(95_000_00), catalog_item(9_000_00, url="https://shop.example/kindle")]

    prices = {deal: now["price"] for deal, now in deals_now().items()}
    assert prices == {first: 95_000_00, second: 9_000_00}
    assert shops.asked == ["lookup_catalog"]


def test_if_the_search_is_down_nothing_is_called_sold_out(deals_now, found, shops):
    phone = found()
    lamp = found(linked(), source="page", url=LAMP, price=1_900_00)
    shops.sells(95_000_00)
    shops.down = True
    assert set(deals_now()) == {lamp}  # nothing is known about the phone, so nothing is said

    shops.down = False
    assert deals_now()[phone]["price"] == 95_000_00


def test_a_pasted_page_shows_its_last_check_and_costs_no_visit(deals_now, found, store, shops):
    picture = "https://shop.example/lamp.jpg"
    deal = found(linked(), source="page", url=LAMP, price=1_900_00, picture=picture)
    later = listing(source="page", url=LAMP, price=2_300_00, available=False, picture=picture)
    watch = store.list_watches()[0]
    store.check_now(watch.id)
    store.finish_check(store.take_next_check(), [], later)

    now = deals_now()[deal]
    assert (now["price"], now["available"], now["picture"]) == (2_300_00, False, picture)
    assert now["changed"] is True
    assert datetime.now(UTC) - now["checked_at"] < timedelta(minutes=1)
    assert shops.asked == []


def test_deals_you_have_seen_are_left_alone(deals_now, found, store, shops):
    found()
    store.mark_alerts_read()

    assert deals_now() == {}
    assert shops.asked == []


# --- flights, hotels and events ---------------------------------------------------


@pytest.fixture
def look(deals_now, store, shops, sql):
    """Check once, then see what the page says about the only deal."""
    checker = shops.checker(store, RuleJudge())

    def run(**found):
        shops.google_finds = found
        sql("UPDATE watches SET next_check_at = now() - interval '1 second'")
        checker.run_next()
        [now] = deals_now().values()
        return now

    return run


def test_a_flight_is_shown_as_the_last_check_saw_it(look, store, shops):
    store.add_watch(flight_watch(target_price=6_000_00))
    other = flight(9_000, leaves="21:00", lands="23:30")
    seen = [
        look(google_flights={"best_flights": offers})
        for offers in ([flight(5_500)], [flight(5_500)], [other, flight(5_650)], [flight(7_000)], [other])
    ]

    assert [(now["price"], now["available"], now["changed"]) for now in seen] == [
        (5_500_00, True, False),
        (5_500_00, True, False),
        (5_650_00, True, True),
        (7_000_00, True, True),
        (None, False, True),
    ]
    assert len(shops.searches) == 5  # opening the page never costs a search


def test_a_hotel_keeps_its_picture(look, store):
    store.add_watch(hotel_watch())

    assert look(google_hotels={"properties": [hotel(3_200)]})["picture"] == "https://img.example/sea.jpg"


def test_an_event_without_a_price_is_still_there(look, store):
    store.add_watch(event_watch())
    now = look(google_events={"events_results": [event()]})

    assert (now["price"], now["available"], now["changed"]) == (None, True, False)
