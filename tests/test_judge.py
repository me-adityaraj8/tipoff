"""The judge agent: what it can see, what it can do, and what it can't."""

import json

import httpx2
import pytest
from conftest import (
    LEAVE,
    TICKETS,
    catalog_item,
    described,
    event,
    event_page,
    event_watch,
    flight,
    flight_watch,
    listing,
)
from pretend_ai import says, stops, uses

from tipoff.evidence import Case, from_listing
from tipoff.judge import JudgeAgent, JudgeError


@pytest.fixture
def judge(ai, shops):
    agent = JudgeAgent(ai, shops.catalog, shops.fetcher)

    def decide(watch, listings, history):
        evidence = from_listing if watch.kind == "shopping" else lambda watch, item: []
        return agent(watch, [Case(item, tuple(evidence(watch, item))) for item in listings], history)

    return decide


@pytest.fixture
def watch(store):
    return store.add_watch(described(target_price=100_000_00, wants="Any colour"))


def verdicts(*answers):
    """For each listing: its number, yes or no, why, and maybe something to check first."""
    answers = [
        {"listing": number, "reason": why, "good": good, "check_first": "".join(check)}
        for number, good, why, *check in answers
    ]
    return says(json.dumps({"verdicts": answers}))


def test_it_approves_and_turns_down_with_reasons(judge, watch, pretend):
    pretend.will(
        verdicts((1, True, "A new phone from a normal shop."), (2, False, "That's a monthly payment."))
    )
    decisions = judge(watch, [listing(id="a"), listing(id="b", price=4_999_00)], [])

    assert [(d.listing.id, d.good, d.reason) for d in decisions] == [
        ("a", True, "A new phone from a normal shop."),
        ("b", False, "That's a monthly payment."),
    ]
    assert {d.judged_by for d in decisions} == {"openai/gpt-oss-120b"}


def test_it_sees_what_the_shop_wrote_and_what_the_person_wants(judge, watch, pretend):
    pretend.will(verdicts((1, False, "A display model.")))
    judge(watch, [listing(description="Was on our shelf. 6 months warranty")], [])

    question = pretend.requests[0]["messages"][1]["content"]
    for detail in ("Was on our shelf", "Any colour", "₹1,00,000", "₹95,000", "Example Shop"):
        assert detail in question
    assert "seller, be careful: The warranty is only 6 months." in question  # what the code found out


def test_facts_are_settled_by_code(judge, watch, pretend):
    decisions = judge(
        watch,
        [
            listing(id="dear", price=100_001_00),
            listing(id="gone", available=False),
            listing(id="used", description="Certified refurbished by experts"),
            listing(id="cable", title="Cable for iPhone 17 Pro 256GB", price=499_00),
        ],
        [],
    )

    assert pretend.requests == []  # so this cost nothing
    assert {(d.good, d.judged_by) for d in decisions} == {(False, "rules")}
    assert all(d.reason and d.evidence for d in decisions)


def test_a_title_that_only_looks_wrong_is_asked_about(judge, watch, pretend):
    odd = listing(title="Apple 17 Pro smartphone, 256GB")
    pretend.will(verdicts((1, True, "The shop left out the word iPhone, but it's the Pro.")))
    [decision] = judge(watch, [odd], [])

    assert (decision.good, decision.judged_by) == (True, "openai/gpt-oss-120b")
    assert any(one.verdict == "no" for one in decision.evidence)  # so it still gets a second look


def test_a_listing_it_forgets_is_left_for_the_next_check(judge, watch, pretend):
    pretend.will(verdicts((2, True, "Fine."), (7, True, "No such listing.")))
    decisions = judge(watch, [listing(id="a"), listing(id="b")], [])

    assert [d.listing.id for d in decisions] == ["b"]


def test_if_it_contradicts_itself_the_answer_is_no(judge, watch, pretend):
    pretend.will(verdicts((1, True, "Fine."), (1, False, "It's a fake.")))
    [decision] = judge(watch, [listing()], [])

    assert decision.good is False


def test_a_tricked_judge_cannot_put_its_own_link_in_an_alert(judge, watch, pretend):
    pretend.will(verdicts((1, True, "Great deal! Pay at https://evil.example/pay or www.evil.example now")))
    [decision] = judge(watch, [listing()], [])

    assert "evil" not in decision.reason
    assert decision.listing == listing()


def test_it_can_say_what_to_check_first(judge, watch, pretend):
    pretend.will(
        verdicts(
            (1, True, "Cheaper than elsewhere.", "The warranty is short, see evil.example for more."),
            (2, False, "A copy.", "Don't buy it."),
        )
    )
    approved, turned_down = judge(watch, [listing(id="a"), listing(id="b")], [])

    assert approved.check_first == "The warranty is short, see for more."
    assert turned_down.check_first == ""  # nobody gets an alert about that one


def test_it_can_open_a_listing_to_look_closer(judge, watch, pretend, shops):
    shops.page_shows("https://shop.example/iphone", 95_000_00)
    pretend.will(uses("open_listing", listing=1), verdicts((1, True, "The page confirms it.")))
    judge(watch, [listing()], [])

    [result] = pretend.tool_results()
    assert "₹95,000" in result
    assert "Desk lamp" in result


def test_it_can_only_open_the_listings_it_was_given(judge, watch, pretend):
    pretend.will(uses("open_listing", listing=5), verdicts((1, False, "Can't tell.")))
    judge(watch, [listing()], [])

    [result] = pretend.tool_results()
    assert result.startswith("Error: ")


def test_it_can_compare_prices_with_other_shops(judge, watch, pretend, shops):
    shops.found = [
        catalog_item(119_900_00, title="iPhone 17 Pro 256GB"),
        catalog_item(999_00, currency="USD"),
    ]
    pretend.will(
        uses("compare_prices", words="iPhone 17 Pro 256GB"), verdicts((1, True, "Cheaper than others."))
    )
    judge(watch, [listing()], [])

    [result] = pretend.tool_results()
    assert "₹1,19,900" in result
    assert "$999" not in result


@pytest.mark.parametrize(
    "turn",
    [
        stops("content_filter"),
        stops("length"),
        says("I think it's fine"),
        says('{"verdicts": "yes"}'),
        httpx2.Response(500),
    ],
    ids=["declined", "cut off", "not in the right form", "wrong shape", "the AI is down"],
)
def test_without_a_clear_answer_nothing_is_approved(judge, watch, pretend, turn):
    pretend.will(turn, turn)  # an unclear one is asked for again

    with pytest.raises(JudgeError):
        judge(watch, [listing()], [])


# --- flights, hotels and events ---------------------------------------------------


def test_a_flight_is_judged_as_a_flight(judge, store, pretend, shops):
    shops.google_finds["google_flights"] = {
        "best_flights": [flight(5_200, extensions=["Checked baggage for a fee"])],
        "price_insights": {"lowest_price": 5_200, "typical_price_range": [6_500, 9_000]},
    }
    watch = store.add_watch(flight_watch(wants="Not too early"))
    pretend.will(verdicts((1, True, "A normal fare for a direct flight.")))
    [decision] = judge(watch, shops.google.search(watch), [])

    [request] = pretend.requests
    question = request["messages"][1]["content"]
    for detail in (
        "Delhi",
        "Goa",
        str(LEAVE),
        "Not too early",
        "₹5,200",
        "IndiGo",
        "₹6,500",
        "Checked baggage",
    ):
        assert detail in question
    assert "flight" in request["messages"][0]["content"]
    assert not request.get("tools")  # Google doesn't let programs open its pages
    assert decision.good is True


def test_an_event_page_can_be_opened(judge, store, pretend, shops):
    shops.google_finds["google_events"] = {"events_results": [event()]}
    shops.pages[TICKETS] = event_page(2_999) + "<p>Gates open at six</p>"
    watch = store.add_watch(event_watch())
    pretend.will(uses("open_listing", listing=1), verdicts((1, True, "It's the real concert.")))
    judge(watch, shops.google.search(watch), [])

    [result] = pretend.tool_results()
    assert "Gates open at six" in result


def test_an_event_without_a_price_can_be_judged(judge, store, pretend, shops):
    shops.google_finds["google_events"] = {"events_results": [event()]}
    watch = store.add_watch(event_watch())
    pretend.will(verdicts((1, True, "It's the real concert.")))
    [decision] = judge(watch, shops.google.search(watch), [{"price": None, "available": False}])

    assert decision.good is True
