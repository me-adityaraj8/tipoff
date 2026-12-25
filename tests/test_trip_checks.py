"""Checks of flights, hotels and events: what's worth an alert, and what isn't."""

from datetime import date, timedelta

import pytest
from conftest import (
    LEAVE,
    TICKETS,
    event,
    event_page,
    event_watch,
    flight,
    flight_watch,
    hotel,
    hotel_watch,
    linked,
)

from tipoff.rules import RuleJudge
from tipoff.store import JUDGED_FOR_DAYS


@pytest.fixture
def check(store, shops, sql):
    checker = shops.checker(store, RuleJudge())

    def run():
        sql("UPDATE watches SET next_check_at = now() - interval '1 second' WHERE status = 'active'")
        return checker.run_next()

    return run


def fly(shops, *offers, **more):
    shops.google_finds["google_flights"] = {"best_flights": list(offers)} | more


def alerts(store):
    return [[item["price"] for item in alert["items"]] for alert in store.recent_alerts()]


def reasons(store, watch):
    return [(row["good"], row["reason"]) for row in store.recent_decisions(watch.id)]


# --- flights --------------------------------------------------------------------


def test_a_flight_under_your_price_is_told_and_the_lowest_fare_is_kept(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=6_000_00))
    fly(shops, flight(7_000))
    check()
    fly(shops, flight(7_000), flight(5_899, leaves="09:00", lands="11:30"))
    check()

    assert alerts(store) == [[5_899_00]]
    assert [row["price"] for row in store.price_history(watch.id)] == [7_000_00, 5_899_00]


def test_a_fare_that_wobbles_is_told_once_and_a_lower_one_again(store, shops, check):
    store.add_watch(flight_watch(target_price=6_000_00))
    for price in (5_800, 5_850, 5_820, 5_500):
        fly(shops, flight(price))
        check()

    assert alerts(store) == [[5_500_00], [5_800_00]]


def test_a_fare_you_know_is_not_told_again_weeks_later(store, shops, check, sql):
    store.add_watch(flight_watch(target_price=6_000_00))
    for price in (5_800, 5_850, 5_840, 5_830):
        fly(shops, flight(price))
        check()
        sql("UPDATE decisions SET last_seen_at = last_seen_at - %s * interval '1 day'", JUDGED_FOR_DAYS - 1)

    assert alerts(store) == [[5_800_00]]


def test_one_alert_names_only_the_cheapest_few_flights(store, shops, check):
    store.add_watch(flight_watch(target_price=9_000_00))
    fly(shops, *(flight(5_000 + n, leaves=f"{n:02}:00") for n in range(12)))
    check()

    assert alerts(store) == [[5_000_00, 5_001_00, 5_002_00]]


def test_a_much_slower_flight_is_turned_down_and_does_not_hide_a_good_one(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=6_000_00))
    slow = [flight(4_000 + n, leaves=f"{n:02}:00", total_duration=1500) for n in range(5)]
    fly(shops, *slow, flight(5_500, leaves="10:00"))
    check()

    assert alerts(store) == [[5_500_00]]
    assert (False, "It takes 25 h, and other flights take 2 h 35 min.") in reasons(store, watch)


def test_the_price_history_leaves_out_a_much_slower_flight(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=6_000_00))
    fly(shops, flight(4_000, total_duration=1500), flight(5_500, leaves="10:00"))
    check()

    assert [row["price"] for row in store.price_history(watch.id)] == [5_500_00]


def test_only_one_flight_can_be_the_lowest_fare(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=6_000_00))
    for _ in range(5):
        fly(shops, flight(7_000))
        check()
    fly(shops, flight(5_200, leaves="10:00"), flight(5_000), flight(4_000, total_duration=1500))
    check()

    said = {row["price"]: row["reason"] for row in store.recent_decisions(watch.id)}
    assert said[5_000_00] == "It's within your price. This is the lowest fare I've seen."
    assert said[5_200_00] == "It's within your price."


def test_the_lowest_fare_is_not_claimed_after_two_looks(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=6_000_00))
    for price in (7_000, 7_100, 5_900):
        fly(shops, flight(price))
        check()

    assert reasons(store, watch) == [(True, "It's within your price.")]


def test_a_long_wait_and_paid_baggage_are_mentioned(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=6_000_00))
    waiting = {"total_duration": 480, "layovers": [{"duration": 245, "id": "BOM"}]}
    fly(shops, flight(5_500, extensions=["Checked baggage for a fee"], **waiting))
    check()

    [told] = store.recent_decisions(watch.id)
    assert told["check_first"] == "You wait 4 h 5 min between flights. Checked baggage costs extra."


def test_a_fare_below_the_usual_says_so(store, shops, check):
    watch = store.add_watch(flight_watch(target_price=9_000_00))
    fly(shops, flight(5_200), price_insights={"lowest_price": 5_200, "typical_price_range": [6_500, 9_000]})
    check()

    assert reasons(store, watch) == [(True, "It's 20% less than this trip usually costs.")]


# --- hotels ---------------------------------------------------------------------


def test_a_hotel_in_your_price_is_told_with_what_guests_think(store, shops, check):
    watch = store.add_watch(hotel_watch(target_price=4_000_00))
    poor, unknown = (
        hotel(1_500, name="Dusty Inn", overall_rating=2.9),
        hotel(2_000, name="New Inn", reviews=4),
    )
    shops.google_finds["google_hotels"] = {"properties": [hotel(3_200), poor, unknown]}
    check()

    told = store.recent_alerts()[0]["items"]
    assert [item["title"] for item in told] == ["New Inn", "Sea View Inn"]
    assert told[0]["check_first"] == "Only 4 guests have rated it."
    assert told[1]["reason"] == "It's within your price, and guests give it 4.3 out of 5."
    assert (False, "Guests give it only 2.9 out of 5.") in reasons(store, watch)
    assert store.price_history(watch.id) == []  # the cheapest of many hotels says little


def test_one_hotel_by_name_gets_a_price_history(store, shops, check):
    watch = store.add_watch(hotel_watch(query="Sea View", target_price=3_000_00))
    for price in (3_500, 2_900):
        shops.google_finds["google_hotels"] = {"properties": [hotel(9_000, name="Other"), hotel(price)]}
        check()

    assert [row["price"] for row in store.price_history(watch.id)] == [3_500_00, 2_900_00]
    assert alerts(store) == [[2_900_00]]
    assert "max_price" not in shops.searches[0]


def test_a_hotel_name_google_does_not_know_is_said(store, shops, check):
    watch = store.add_watch(hotel_watch(query="Hotel Hogwarts"))
    shops.google_finds["google_hotels"] = {"properties": [hotel(3_000)]}
    check()

    assert "Hogwarts" in store.get_watch(watch.id).last_error


# --- events ---------------------------------------------------------------------


def test_a_new_event_is_told_once_even_without_a_price(store, shops, check):
    store.add_watch(event_watch())
    shops.google_finds["google_events"] = {"events_results": [event()]}
    check()
    check()
    shops.pages[TICKETS] = event_page(2_999)  # now the price can be read as well
    check()

    [alert] = store.recent_alerts()
    [item] = alert["items"]
    assert item["price"] is None
    assert item["reason"] == "I found this event. It's on 20 Feb at Jio World Garden."
    assert item["check_first"] == "I couldn't read the ticket price, so look at the page."


def test_a_site_that_resells_tickets_is_named_as_one(store, shops, check):
    # These sites rarely let Tipoff read a price, and that's no reason to leave the warning out.
    store.add_watch(event_watch())
    resold = event(tickets="https://www.viagogo.com/arijit")
    shops.google_finds["google_events"] = {"events_results": [resold]}
    check()

    [item] = store.recent_alerts()[0]["items"]
    assert "This site resells tickets, often for more." in item["check_first"]


def test_an_event_over_your_price_waits(store, shops, check):
    store.add_watch(event_watch(target_price=2_000_00))
    shops.google_finds["google_events"] = {"events_results": [event()]}
    for price in (2_999, 1_999):
        shops.pages[TICKETS] = event_page(price)
        check()

    assert alerts(store) == [[1_999_00]]


def test_tickets_that_go_on_sale_are_told(store, shops, check):
    watch = store.add_watch(linked(kind="event", url=TICKETS, target_price=None, starts_on=LEAVE))
    shops.pages[TICKETS] = event_page(offers=[])
    check()
    assert store.recent_alerts() == []
    assert store.price_history(watch.id)[0]["price"] is None

    shops.pages[TICKETS] = event_page(2_999)
    check()
    assert alerts(store) == [[2_999_00]]
    day = f"{LEAVE.day} {LEAVE:%b}"
    assert reasons(store, watch) == [(True, f"Tickets are on sale now. It's on {day} at Jio World Garden.")]


@pytest.mark.parametrize(
    "new",
    [linked(kind="event", url=TICKETS, target_price=1_000_00, starts_on=LEAVE), event_watch()],
    ids=["link", "search"],
)
def test_the_cheapest_ticket_is_named(store, shops, check, new):
    # It can be one for children or for a seat behind a pillar.
    watch = store.add_watch(new)
    offer = {"@type": "Offer", "name": "Senior citizen", "price": 900, "priceCurrency": "INR"}
    shops.pages[TICKETS] = event_page(offers=[offer])
    shops.google_finds["google_events"] = {"events_results": [event()]}
    check()

    [(good, reason)] = reasons(store, watch)
    assert good and reason.endswith("The cheapest ticket is “Senior citizen”.")


def test_broken_characters_in_a_ticket_or_a_place_are_dropped(store, shops, check):
    # Postgres can't store them, so the whole check would fail.
    watch = store.add_watch(linked(kind="event", url=TICKETS, target_price=1_000_00, starts_on=LEAVE))
    offer = {"@type": "Offer", "name": "Block\x00 H\ud800", "price": 900, "priceCurrency": "INR"}
    shops.pages[TICKETS] = event_page(offers=[offer], location={"name": "Eden\ud800 Gardens"})
    check()

    [(_, reason)] = reasons(store, watch)
    assert "at Eden Gardens" in reason and "“Block H”" in reason


def test_a_moved_event_is_watched_until_its_new_day(store, shops, check):
    watch = store.add_watch(linked(kind="event", url=TICKETS, starts_on=LEAVE))
    shops.pages[TICKETS] = event_page(on=LEAVE + timedelta(days=30))
    check()

    assert store.get_watch(watch.id).starts_on == LEAVE + timedelta(days=30)


# --- when the day has passed ------------------------------------------------------


@pytest.mark.parametrize(
    ("watch", "days", "over"),
    [
        (flight_watch(), {"starts_on": -1}, True),
        (flight_watch(), {"starts_on": 0}, False),
        (hotel_watch(), {"starts_on": -1, "ends_on": 2}, True),
        (event_watch(), {"starts_on": -1, "ends_on": 2}, False),
        (event_watch(), {"starts_on": -3, "ends_on": -1}, True),
        (event_watch(), {}, False),
    ],
    ids=["flight gone", "flight today", "past check-in", "event still possible", "event over", "no day"],
)
def test_a_watch_ends_when_its_day_has_passed(store, sql, watch, days, over):
    saved = store.add_watch(watch)
    for name, ahead in days.items():
        sql(f"UPDATE watches SET {name} = %s WHERE id = %s", date.today() + timedelta(days=ahead), saved.id)
    store.stop_what_is_over()

    assert (store.get_watch(saved.id).status == "stopped") is over
