"""Finding flights, hotels and events on Google, through SerpApi."""

from datetime import timedelta

import httpx2
import pytest
from conftest import (
    BACK,
    LEAVE,
    TICKETS,
    event,
    event_page,
    event_watch,
    flight,
    flight_watch,
    hotel,
    hotel_watch,
)

from tipoff.sources import SourceError
from tipoff.sources.google import Google


@pytest.fixture
def google(shops):
    return shops.google


def finds(shops, engine, **answer):
    shops.google_finds[engine] = answer


# --- flights --------------------------------------------------------------------


def test_a_flight_becomes_a_listing(shops, google):
    finds(shops, "google_flights", best_flights=[flight(5_899)])
    [found] = google.search(flight_watch())

    assert (found.price, found.currency, found.available) == (5_899_00, "INR", True)
    assert found.title == f"{LEAVE.day} {LEAVE:%b}, 06:10 to 08:45, non-stop"
    assert (found.seller, found.kind, found.source) == ("IndiGo", "flight", "google")
    assert "2 h 35 min" in found.description


def test_a_layover_is_a_stop_even_if_only_one_leg_is_listed(shops, google):
    finds(shops, "google_flights", best_flights=[flight(5_899, layovers=[{"duration": 90, "id": "BOM"}])])

    assert google.search(flight_watch())[0].title.endswith(", 1 stop")


def test_the_question_covers_every_airport_of_a_city(shops, google):
    google.search(flight_watch(ends_on=BACK, people=2, nonstop=True))
    [asked] = shops.searches

    assert (asked["departure_id"], asked["arrival_id"]) == ("DEL", "GOI,GOX")
    assert (asked["outbound_date"], asked["return_date"], asked["type"]) == (str(LEAVE), str(BACK), "1")
    assert (asked["adults"], asked["stops"], asked["currency"], asked["gl"]) == ("2", "1", "INR", "in")


def test_a_one_way_flight_is_asked_for_as_one(shops, google):
    google.search(flight_watch())
    [asked] = shops.searches

    assert asked["type"] == "2"
    assert "return_date" not in asked


def test_the_link_opens_the_same_search_on_google_flights(shops, google):
    finds(shops, "google_flights", best_flights=[flight(5_899)])
    [one_way] = google.search(flight_watch())
    [both_ways] = google.search(flight_watch(ends_on=BACK, people=2, nonstop=True))

    # Checked by hand on 25 December 2026: Google fills in its form from words like these.
    words = httpx2.URL(one_way.url).params["q"]
    assert words == f"Flights from DEL to GOX on {LEAVE} one way"
    words = httpx2.URL(both_ways.url).params["q"]
    assert words == f"nonstop Flights from DEL to GOX on {LEAVE} through {BACK} for 2 adults"


def test_stops_and_waits_are_told(shops, google):
    first = flight(4_900)["flights"][0]
    second = first | {"arrival_airport": {"id": "GOI", "time": f"{LEAVE + timedelta(days=1)} 01:15"}}
    wait = {"duration": 310, "name": "Rajiv Gandhi International Airport", "id": "HYD"}
    finds(shops, "google_flights", other_flights=[
        flight(4_900, flights=[first, second], layovers=[wait], total_duration=1145)
    ])  # fmt: skip
    [found] = google.search(flight_watch())

    assert found.title.endswith("06:10 to 01:15 the next day, 1 stop")
    assert "19 h 5 min, with 5 h 10 min in Hyderabad" in found.description
    assert found.facts["minutes"] == 1145


def test_the_cheapest_flight_comes_first(shops, google):
    finds(shops, "google_flights", best_flights=[flight(7_000), flight(6_500)], other_flights=[flight(5_000)])

    assert [item.price for item in google.search(flight_watch())] == [5_000_00, 6_500_00, 7_000_00]


def test_googles_usual_price_is_kept_only_if_it_is_about_the_same_thing(shops, google):
    insights = {"lowest_price": 5_899, "typical_price_range": [6_500, 9_000]}
    finds(shops, "google_flights", best_flights=[flight(5_899)], price_insights=insights)
    assert google.search(flight_watch())[0].facts["usual"] == 6_500_00

    # For two people the flights cost twice as much, and this range may be for one.
    finds(shops, "google_flights", best_flights=[flight(11_798)], price_insights=insights)
    assert "usual" not in google.search(flight_watch(people=2))[0].facts


# --- hotels ---------------------------------------------------------------------


def test_a_hotel_becomes_a_listing_priced_for_one_night(shops, google):
    finds(
        shops,
        "google_hotels",
        properties=[hotel(3_200, hotel_class="3-star hotel", deal="21% less than usual")],
    )
    [found] = google.search(hotel_watch(), max_price=4_000_00)

    assert (found.title, found.price, found.seller) == ("Sea View Inn", 3_200_00, "Booking.com")
    assert (found.kind, found.picture) == ("hotel", "https://img.example/sea.jpg")
    assert found.facts == {"rating": 4.3, "reviews": 1204, "deal": "21% less than usual"}
    assert "₹12,800 for 4 nights" in found.description
    assert "3-star hotel" in found.description and "Pool" in found.description
    [asked] = shops.searches
    assert (asked["q"], asked["check_in_date"], asked["check_out_date"]) == (
        "hotels in Goa",
        str(LEAVE),
        str(BACK),
    )
    assert (asked["adults"], asked["max_price"]) == ("2", "4000")


def test_a_long_rating_is_shortened(shops, google):
    finds(shops, "google_hotels", properties=[hotel(3_200, overall_rating=4.4355693)])

    assert google.search(hotel_watch())[0].facts["rating"] == 4.4


def test_a_hotel_can_be_asked_for_by_name(shops, google):
    finds(shops, "google_hotels", **hotel(9_000, name="Taj Fort Aguada Resort & Spa"))
    [found] = google.search(hotel_watch(query="Taj Fort Aguada"))  # Google answers with just that hotel

    assert found.title == "Taj Fort Aguada Resort & Spa"
    assert shops.searches[0]["q"] == "Taj Fort Aguada Goa"


def test_a_full_hotel_has_no_price_and_is_left_out(shops, google):
    finds(shops, "google_hotels", properties=[hotel(None, name="Full"), hotel(3_000)])

    assert [item.title for item in google.search(hotel_watch())] == ["Sea View Inn"]


# --- events ---------------------------------------------------------------------


def test_an_event_gets_its_price_from_the_ticket_page(shops, google):
    finds(shops, "google_events", events_results=[event()])
    shops.pages[TICKETS] = event_page(2_999)
    [found] = google.search(event_watch())

    assert (found.title, found.price, found.url) == ("Arijit Singh Live", 2_999_00, TICKETS)
    assert (found.kind, found.source, found.seller) == ("event", "google", "tickets.example")
    assert found.facts["starts"] == LEAVE
    assert found.picture == "https://img.example/arijit.jpg"
    assert shops.searches[0]["q"] == "Arijit Singh Mumbai"


def test_other_events_are_not_even_opened(shops, google):
    finds(shops, "google_events", events_results=[event(title="Tribute night: songs of Kishore Kumar")])

    assert google.search(event_watch()) == []


def test_an_event_whose_price_cannot_be_read_is_still_told(shops, google):
    finds(shops, "google_events", events_results=[event()])  # and the ticket page doesn't open
    [found] = google.search(event_watch())

    assert found.price is None
    assert found.available is True
    assert found.url == TICKETS
    assert "Sat, Feb 20, 7 PM" in found.description


def test_a_ticket_link_is_read_without_its_tracking_but_kept_as_it_was(shops, google):
    tracked = f"{TICKETS}?cid=aff_google"
    finds(shops, "google_events", events_results=[event(tickets=tracked)])
    shops.pages[TICKETS] = event_page(2_999)  # the address with the tracking isn't there
    [found] = google.search(event_watch())

    assert (found.price, found.url) == (2_999_00, tracked)


def test_an_event_outside_the_days_you_gave_is_left_out(shops, google):
    finds(shops, "google_events", events_results=[event()])
    shops.pages[TICKETS] = event_page(on=LEAVE)

    assert len(google.search(event_watch(starts_on=LEAVE, ends_on=BACK))) == 1
    assert google.search(event_watch(starts_on=LEAVE + timedelta(days=1), ends_on=BACK)) == []


def test_only_a_few_ticket_pages_are_opened(shops, google):
    many = [event(tickets=f"{TICKETS}/{n}") for n in range(20)]
    finds(shops, "google_events", events_results=many)

    assert len(google.search(event_watch())) == 4


# --- when it goes wrong ------------------------------------------------------------


def test_nothing_found_is_not_an_error(google):
    assert google.search(flight_watch()) == []


@pytest.mark.parametrize(
    ("status", "error", "words"),
    [
        (401, "Invalid API key. Your API key should be here: ...", "didn't accept your key"),
        (429, "Your account has run out of searches.", "used up"),
        (429, "You are exceeding the throughput limit.", "slow down"),
        (500, "Oops", "isn't answering"),
        (400, "Unknown parameter near a-test-key.", "Unknown parameter near …"),
    ],
)
def test_what_went_wrong_is_said_without_the_key(shops, google, status, error, words):
    shops.google_finds["google_flights"] = httpx2.Response(status, json={"error": error})

    with pytest.raises(SourceError, match=words) as problem:
        google.search(flight_watch())
    assert "a-test-key" not in str(problem.value)


def test_no_connection_never_shows_the_key(shops):
    def offline(request):
        raise httpx2.ConnectError(f"can't open {request.url}")

    google = Google("a-test-key", "IN", "INR", shops.fetcher, transport=httpx2.MockTransport(offline))
    with pytest.raises(SourceError) as problem:
        google.search(flight_watch())
    assert "a-test-key" not in f"{problem.value} {problem.value.__cause__}"
    assert problem.value.__suppress_context__


def test_an_answer_in_another_shape_is_an_error_and_not_silence(shops, google):
    finds(shops, "google_flights", best_flights=[{"cost": "₹5,899"}])

    with pytest.raises(SourceError, match="can't read"):
        google.search(flight_watch())


def test_without_a_key_it_says_what_is_missing(shops):
    google = Google(None, "IN", "INR", shops.fetcher)

    assert google.has_key is False
    with pytest.raises(SourceError, match="TIPOFF_SERPAPI_KEY"):
        google.search(flight_watch())


@pytest.mark.parametrize(
    ("engine", "watch", "answer"),
    [
        ("google_flights", flight_watch(), {"best_flights": "text"}),
        ("google_flights", flight_watch(), {"other_flights": {"a": 1}}),
        ("google_hotels", hotel_watch(), {"properties": 5}),
        ("google_events", event_watch(), {"events_results": True}),
    ],
)
def test_an_answer_in_a_new_shape_is_said_so(shops, google, engine, watch, answer):
    shops.google_finds[engine] = answer

    with pytest.raises(SourceError, match="can't read it"):
        google.search(watch)


@pytest.mark.parametrize(
    "insights",
    [
        "text",
        5,
        ["text"],
        {"lowest_price": 5_899, "typical_price_range": {"a": 1}},
        {"typical_price_range": 5},
    ],
)
def test_odd_usual_prices_are_left_out(shops, google, insights):
    finds(shops, "google_flights", best_flights=[flight(5_899)], price_insights=insights)
    [found] = google.search(flight_watch())

    assert (found.price, "usual" in found.facts) == (5_899_00, False)


def test_odd_ratings_are_left_out(shops, google):
    finds(shops, "google_hotels", properties=[hotel(3_200, overall_rating="great", reviews=["many"])])
    [found] = google.search(hotel_watch())

    assert found.facts == {}


@pytest.mark.parametrize("link", ["javascript:alert(1)", "\x00", "/relative", 5])
def test_an_event_whose_ticket_link_is_no_link_is_skipped(shops, google, link):
    finds(shops, "google_events", events_results=[event(tickets=link), event(title="Arijit Singh, Pune")])

    assert [found.title for found in google.search(event_watch())] == ["Arijit Singh, Pune"]
