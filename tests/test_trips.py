"""Starting to watch a flight, a hotel or an event, and reading what a travel link asks for."""

from datetime import date, timedelta

import pytest
from conftest import BACK, LEAVE, event_page

from tipoff.airports import airport_codes, city_of
from tipoff.models import Problem
from tipoff.settings import Settings
from tipoff.sources.google import Google
from tipoff.trips import SearchTrip, StartTrip, read_travel_link, start_trip
from tipoff.watches import ChangeWatch, StartWatch, change_watch, start_watch

SETTINGS = Settings(_env_file=None)
LINK = {"title": "From a link", "search_words": None, "target_price": None, "condition": "new", "wants": "",
        "details": [], "avoid": [], "sellers": "any",
        "channels": ["browser"], "check_every_hours": None}  # fmt: skip
THERE_AND_BACK = {"origin": "Delhi", "place": "Goa", "starts_on": "2027-02-14", "ends_on": "2027-02-18"}
NOTHING = {
    "words": "",
    "origin": "",
    "place": "",
    "starts_on": "",
    "ends_on": "",
    "people": 1,
    "nonstop": False,
}


@pytest.fixture
def start(store, shops):
    def one(kind, **changes):
        usual = {"target_price": 6000, "wants": "", "channels": ["browser"], "check_every_hours": None}
        return start_trip(
            StartTrip(**(NOTHING | usual | {"kind": kind} | changes)), store, shops.google, SETTINGS
        )

    return one


def change(store, watch, **changes):
    nothing = dict.fromkeys(ChangeWatch.model_fields) | {"details": [], "avoid": []}
    return change_watch(ChangeWatch(**(nothing | {"watch": watch.id} | changes)), store, SETTINGS)


# --- starting -------------------------------------------------------------------


def test_a_flight_is_saved_with_its_route_and_days(start):
    watch = start(
        "flight", origin="delhi", place="Goa", starts_on=str(LEAVE), ends_on=str(BACK), people=2, nonstop=True
    )

    assert (watch.kind, watch.title, watch.origin, watch.place) == ("flight", "Delhi to Goa", "Delhi", "Goa")
    assert (watch.starts_on, watch.ends_on, watch.people, watch.nonstop) == (LEAVE, BACK, 2, True)
    assert (watch.target_price, watch.check_every_hours) == (
        6000_00,
        24,
    )  # searches are counted, so once a day


def test_a_hotel_can_be_any_in_town_or_one_by_name(start):
    dates = {"starts_on": str(LEAVE), "ends_on": str(BACK)}

    assert start("hotel", place="Goa", **dates).title == "Hotels in Goa"
    assert start("hotel", place="Goa", words="Taj Fort Aguada", **dates).title == "Taj Fort Aguada, Goa"


def test_an_event_needs_no_price_and_no_date(start):
    watch = start("event", words="Arijit Singh", place="Mumbai", target_price=None)

    assert (watch.title, watch.target_price, watch.starts_on) == ("Arijit Singh, Mumbai", None, None)


@pytest.mark.parametrize(
    ("kind", "changes", "words"),
    [
        ("flight", {"origin": "Delhi", "place": "Goa"}, "which day"),
        ("flight", {"place": "Goa", "starts_on": str(LEAVE)}, "leaves from"),
        ("flight", {"origin": "Goa", "place": "Goa", "starts_on": str(LEAVE)}, "same city"),
        ("flight", {"origin": "Hogwarts", "place": "Goa", "starts_on": str(LEAVE)}, "Hogwarts"),
        ("flight", {"origin": "Delhi", "place": "Goa", "starts_on": "2020-01-01"}, "passed"),
        ("flight", {"origin": "Delhi", "place": "Goa", "starts_on": "next Friday"}, "2027-02-14"),
        (
            "flight",
            {"origin": "Delhi", "place": "Goa", "starts_on": str(BACK), "ends_on": str(LEAVE)},
            "before",
        ),
        (
            "flight",
            {"origin": "Delhi", "place": "Goa", "starts_on": str(LEAVE), "target_price": None},
            "price",
        ),
        ("hotel", {"place": "Goa", "starts_on": str(LEAVE)}, "check out"),
        ("hotel", {"place": "Goa", "starts_on": str(LEAVE), "ends_on": str(LEAVE)}, "check out"),
        (
            "hotel",
            {"place": "Goa", "starts_on": str(LEAVE), "ends_on": str(LEAVE + timedelta(31))},
            "30 nights",
        ),
        ("hotel", {"starts_on": str(LEAVE), "ends_on": str(BACK)}, "Which city"),
        ("event", {"place": "Mumbai"}, "artist"),
        ("event", {"words": "Arijit Singh", "check_every_hours": 1}, "12 hours"),
        ("event", {"words": "Arijit Singh", "people": 0}, "people"),
    ],
)
def test_what_is_missing_is_said_in_plain_words(start, store, kind, changes, words):
    with pytest.raises((Problem, ValueError), match=words):
        start(kind, **changes)
    assert store.list_watches() == []


def test_without_a_key_nothing_is_promised(store, shops):
    more = {"target_price": None, "wants": "", "channels": ["browser"], "check_every_hours": None}
    wanted = StartTrip(**NOTHING | {"kind": "event", "words": "Arijit Singh"} | more)
    with pytest.raises(Problem, match="SerpApi"):
        start_trip(wanted, store, Google(None, "IN", "INR", shops.fetcher), SETTINGS)


def test_the_same_trip_again_updates_it_but_other_days_are_another_trip(start, store):
    first = start("hotel", place="Goa", starts_on=str(LEAVE), ends_on=str(BACK), target_price=4000)
    again = start("hotel", place="goa", starts_on=str(LEAVE), ends_on=str(BACK), target_price=3500)
    other = start("hotel", place="Goa", starts_on=str(LEAVE), ends_on=str(BACK + timedelta(1)))
    elsewhere = start("hotel", place="Pune", starts_on=str(LEAVE), ends_on=str(BACK))

    assert again.id == first.id and again.target_price == 3500_00
    assert len({first.id, other.id, elsewhere.id}) == 3


# --- changing -------------------------------------------------------------------


def test_moving_a_trip_forgets_the_prices_of_the_old_days(start, store, sql):
    watch = start("flight", origin="Delhi", place="Goa", starts_on=str(LEAVE))
    sql("INSERT INTO prices (watch_id, price, available) VALUES (%s, 500000, true)", watch.id)

    assert change(store, watch, target_price=5000).target_price == 5000_00
    assert len(store.price_history(watch.id)) == 1
    assert change(store, watch, starts_on=LEAVE + timedelta(1)).starts_on == LEAVE + timedelta(1)
    assert store.price_history(watch.id) == []


def test_a_trip_keeps_making_sense_when_it_changes(start, store):
    watch = start("flight", origin="Delhi", place="Goa", starts_on=str(LEAVE), ends_on=str(BACK))

    with pytest.raises(ValueError, match="before"):
        change(store, watch, starts_on=BACK + timedelta(1))
    with pytest.raises(Problem, match="passed"):
        change(store, watch, starts_on=date(2020, 1, 1))
    with pytest.raises(Problem, match="12 hours"):
        change(store, watch, check_every_hours=1)


# --- event links ------------------------------------------------------------------


def test_a_link_to_an_event_is_watched_as_one_until_it_is_over(store, shops):
    link = "https://tickets.example/arijit"
    shops.pages[link] = event_page(on=LEAVE)
    wanted = StartWatch(**LINK | {"link": link, "check_every_hours": 1})
    watch = start_watch(wanted, store, shops.fetcher, SETTINGS)

    assert (watch.kind, watch.starts_on, watch.check_every_hours) == ("event", LEAVE, 1)


# --- airports ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "codes"),
    [
        ("Goa", "GOI,GOX"),
        ("new delhi", "DEL"),
        (" Bangalore ", "BLR"),
        ("del", "DEL"),
        ("GOI,GOX", "GOI,GOX"),
    ],
)
def test_cities_and_codes_both_work(words, codes):
    assert airport_codes(words) == codes


def test_an_unknown_city_says_what_to_do_instead():
    with pytest.raises(Problem, match="three-letter code"):
        airport_codes("Hogwarts")


def test_codes_are_shown_as_cities_when_we_know_them():
    assert (city_of("DEL"), city_of("GOX"), city_of("bangalore"), city_of("XYZ")) == (
        "Delhi",
        "Goa",
        "Bengaluru",
        "XYZ",
    )


# --- travel links -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("link", "trip"),
    [
        (
            "https://www.makemytrip.com/flight/search?itinerary=DEL-GOI-14/02/2027_GOI-DEL-18/02/2027&tripType=R"
            "&paxType=A-2_C-0_I-0&intl=false&cabinClass=E",
            THERE_AND_BACK | {"people": 2},
        ),
        (
            "https://www.makemytrip.com/flight/search?itinerary=DEL-BOM-14%2F02%2F2027&tripType=O&paxType=A-1_C-0_I-0",
            {"origin": "Delhi", "place": "Mumbai", "starts_on": "2027-02-14"},
        ),
        (
            "https://www.skyscanner.co.in/transport/flights/del/goi/270214/270218/?adultsv2=3",
            THERE_AND_BACK | {"people": 3},
        ),
        (
            "https://www.skyscanner.co.in/transport/flights/blr/ixe/270214/",
            {"origin": "Bengaluru", "place": "Mangaluru", "starts_on": "2027-02-14"},
        ),
        (
            "https://www.kayak.co.in/flights/DEL-GOI/2027-02-14/2027-02-18/2adults?sort=price_a",
            THERE_AND_BACK | {"people": 2},
        ),
        (
            "https://www.google.com/travel/flights?q=nonstop%20Flights%20from%20DEL%20to%20GOX%20on%202027-02-14"
            "%20through%202027-02-18%20for%202%20adults&curr=INR",
            THERE_AND_BACK | {"people": 2,
             "nonstop": True},
        ),
    ],
    ids=["MakeMyTrip", "MakeMyTrip one way", "Skyscanner", "Skyscanner one way", "Kayak", "Google Flights"],
)  # fmt: skip
def test_a_flight_search_is_read_from_its_link(link, trip):
    assert read_travel_link(link) == SearchTrip(**NOTHING | {"kind": "flight"} | trip)


@pytest.mark.parametrize(
    ("link", "trip"),
    [
        (
            "https://www.booking.com/searchresults.html?ss=Goa&checkin=2027-02-14&checkout=2027-02-16&group_adults=3",
            {"place": "Goa", "starts_on": "2027-02-14", "ends_on": "2027-02-16", "people": 3},
        ),
        (
            "https://www.booking.com/hotel/in/taj-fort-aguada.en-gb.html?checkin=2027-02-14&checkout=2027-02-16",
            {"words": "Taj Fort Aguada", "starts_on": "2027-02-14", "ends_on": "2027-02-16", "people": 2},
        ),
        ("https://www.booking.com/hotel/in/taj-fort-aguada.html", {"words": "Taj Fort Aguada", "people": 2}),
    ],
    ids=["a search", "one hotel", "without days"],
)
def test_a_hotel_is_read_from_its_link(link, trip):
    assert read_travel_link(link) == SearchTrip(**NOTHING | {"kind": "hotel"} | trip)


@pytest.mark.parametrize(
    "link",
    [
        "https://shop.example/lamp",
        "https://www.district.in/events/hugel-india-tour",
        "https://www.makemytrip.com/hotels/goa",
        "https://www.makemytrip.com/flight/search?itinerary=rubbish",
        "https://www.kayak.co.in/flights/DEL-GOI/2027-02-31",
        "https://makemytrip.com.evil.example/flight/search?itinerary=DEL-GOI-14/02/2027",
        "https://[broken",
    ],
)
def test_other_links_are_left_to_the_page_reader(link):
    assert read_travel_link(link) is None


def test_a_travel_link_is_not_watched_as_a_product(store, shops):
    link = "https://www.kayak.co.in/flights/DEL-GOI/2027-02-14"
    wanted = StartWatch(**LINK | {"link": link, "check_every_hours": None})
    with pytest.raises(Problem, match="flight"):
        start_watch(wanted, store, shops.fetcher, SETTINGS)
