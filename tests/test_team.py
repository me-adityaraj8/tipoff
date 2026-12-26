"""The judge as a team of agents: who is asked, what they get to see, and who has the last word."""

import json
import subprocess
import sys

import httpx2
import pytest
from conftest import (
    PATIENCE,
    catalog_item,
    described,
    event,
    event_page,
    event_watch,
    flight,
    flight_watch,
    listing,
)
from pretend_claude import says, stops, uses

from tipoff.agent import Claude
from tipoff.cli import ai_judge
from tipoff.evidence import Case, from_listing
from tipoff.judge import JudgeError
from tipoff.settings import Settings
from tipoff.team import JudgeTeam

PLANNER, PRICES, SELLERS = "You plan", "You research prices", "You look into sellers"
JUDGE, CRITIC = "You decide whether", "You challenge"


@pytest.fixture
def judge(claude, shops):
    team = JudgeTeam(claude, shops.catalog, shops.fetcher)

    def decide(watch, listings, history=()):
        evidence = from_listing if watch.kind == "shopping" else lambda watch, item: []
        return team(watch, [Case(item, tuple(evidence(watch, item))) for item in listings], list(history))

    return decide


@pytest.fixture
def watch(store):
    return store.add_watch(described(target_price=100_000_00, wants="Any colour"))


def plans(*assignments):
    return says(
        json.dumps({"assignments": [{"who": w, "listing": n, "question": q} for w, n, q in assignments]})
    )


def verdicts(*answers):
    answers = [{"listing": n, "reason": why, "good": good, "check_first": ""} for n, good, why in answers]
    return says(json.dumps({"verdicts": answers}))


def objects(*objections):
    return says(json.dumps({"objections": [{"listing": n, "problem": why} for n, why in objections]}))


def question(request) -> str:
    return request["messages"][0]["content"]


def test_a_clear_listing_needs_no_research(judge, watch, pretend):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(JUDGE, verdicts((1, True, "A new phone from a normal shop.")))
    pretend.will_as(CRITIC, objects())
    [decision] = judge(watch, [listing()])

    assert (decision.good, decision.reason) == (True, "A new phone from a normal shop.")
    assert decision.judged_by == "claude-opus-5-6"
    assert len(pretend.requests) == 3
    assert pretend.refused == []


def test_the_researchers_look_things_up_and_the_judge_reads_their_reports(judge, watch, pretend, shops):
    shops.found = [catalog_item(119_900_00, title="iPhone 17 Pro 256GB")]
    shops.page_shows("https://shop.example/iphone", 95_000_00)
    pretend.will_as(
        PLANNER,
        plans(("price", 1, "Is this far too cheap?"), ("seller", 1, "Does the page name a warranty?")),
    )
    pretend.will_as(PRICES, uses("compare_prices", words="iPhone 17 Pro 256GB"), says("Others ask 20% more."))
    pretend.will_as(SELLERS, uses("open_listing", listing=1), says("The page names no warranty."))
    pretend.will_as(JUDGE, verdicts((1, False, "No warranty.")))
    [decision] = judge(watch, [listing()])

    prices, sellers = pretend.asked_as(PRICES), pretend.asked_as(SELLERS)
    assert [tool["name"] for tool in prices[0]["tools"]] == ["compare_prices"]
    assert [tool["name"] for tool in sellers[0]["tools"]] == ["open_listing"]
    assert "Is this far too cheap?" in question(prices[0])
    assert "₹1,19,900" in json.dumps(prices[1]["messages"], ensure_ascii=False)
    assert "₹95,000" in json.dumps(sellers[1]["messages"], ensure_ascii=False)
    [asked] = pretend.asked_as(JUDGE)
    assert "Others ask 20% more." in question(asked) and "The page names no warranty." in question(asked)
    assert decision.good is False
    assert pretend.refused == []


def test_the_critic_can_make_the_judge_think_again_but_only_once(judge, watch, pretend):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(JUDGE, verdicts((1, True, "Looks fine.")), verdicts((1, False, "It's a display model.")))
    pretend.will_as(CRITIC, objects((1, "The title says demo unit.")))
    [decision] = judge(watch, [listing()])

    assert (decision.good, decision.reason) == (False, "It's a display model.")
    first, second = pretend.asked_as(JUDGE)
    assert "The title says demo unit." in question(second)
    assert "The title says demo unit." not in question(first)
    assert len(pretend.asked_as(CRITIC)) == 1


def test_the_judge_has_the_last_word(judge, watch, pretend):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(JUDGE, verdicts((1, True, "Fine.")), verdicts((1, True, "Fine, and I checked again.")))
    pretend.will_as(CRITIC, objects((1, "The shop is unknown.")))
    [decision] = judge(watch, [listing()])

    assert decision.good is True


def test_a_second_look_at_one_listing_keeps_the_verdicts_on_the_others(judge, watch, pretend):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(
        JUDGE, verdicts((1, True, "Fine."), (2, True, "Also fine.")), verdicts((2, False, "A copy."))
    )
    pretend.will_as(CRITIC, objects((2, "The brand is misspelled.")))
    decisions = judge(watch, [listing(id="a"), listing(id="b")])

    assert [(d.listing.id, d.good) for d in decisions] == [("a", True), ("b", False)]


@pytest.mark.parametrize("wrong", [2, 9], ids=["one that was turned down", "one that doesn't exist"])
def test_only_approvals_can_be_challenged(judge, watch, pretend, wrong):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(JUDGE, verdicts((1, True, "Fine."), (2, False, "A case.")))
    pretend.will_as(CRITIC, objects((wrong, "This one should be approved.")))
    decisions = judge(watch, [listing(id="a"), listing(id="b")])

    assert [d.good for d in decisions] == [True, False]
    assert len(pretend.asked_as(JUDGE)) == 1


def test_there_is_nothing_to_challenge_when_nothing_is_approved(judge, watch, pretend):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(JUDGE, verdicts((1, False, "A case for the phone.")))
    judge(watch, [listing()])

    assert pretend.asked_as(CRITIC) == []


def test_a_plan_cannot_send_researchers_anywhere_or_without_end(judge, watch, pretend):
    pretend.will_as(
        PLANNER, plans(("seller", 7, "Open this"), *[("price", 1, f"Question {n}") for n in range(9)])
    )
    pretend.will_as(PRICES, *[says("Nothing found.")] * 9)
    pretend.will_as(JUDGE, verdicts((1, False, "Can't tell.")))
    judge(watch, [listing()])

    assert pretend.asked_as(SELLERS) == []
    assert len(pretend.asked_as(PRICES)) == 4


def test_a_researcher_stops_after_a_few_steps_and_the_judge_still_decides(judge, watch, pretend):
    pretend.will_as(PLANNER, plans(("price", 1, "Is it too cheap?")))
    pretend.will_as(PRICES, *[uses("compare_prices", words=f"phone {n}") for n in range(20)])
    pretend.will_as(JUDGE, verdicts((1, False, "Can't tell.")))
    [decision] = judge(watch, [listing()])

    assert len(pretend.asked_as(PRICES)) == 4
    assert decision.good is False


def test_a_researcher_can_correct_itself_after_a_mistake(judge, watch, pretend):
    pretend.will_as(PLANNER, plans(("seller", 1, "Is it really new?")))
    pretend.will_as(SELLERS, uses("open_listing", listing=5), says("I couldn't open it."))
    pretend.will_as(JUDGE, verdicts((1, False, "Can't tell.")))
    judge(watch, [listing()])

    result = pretend.asked_as(SELLERS)[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert "no listing number 5" in result["content"]


def test_facts_are_still_settled_by_code(judge, watch, pretend):
    [decision] = judge(watch, [listing(price=100_001_00)])

    assert pretend.requests == []  # so this cost nothing
    assert decision.judged_by == "rules"


def test_a_flight_goes_straight_to_the_judge(judge, store, pretend, shops):
    shops.google_finds["google_flights"] = {"best_flights": [flight(5_200)]}
    watch = store.add_watch(flight_watch())
    pretend.will_as(JUDGE, verdicts((1, True, "A normal fare.")))
    pretend.will_as(CRITIC, objects())
    [decision] = judge(watch, shops.google.search(watch))

    assert decision.good is True
    assert pretend.asked_as(PLANNER) == []  # Google doesn't let programs open its pages
    assert "traveller" in pretend.asked_as(JUDGE)[0]["system"]


def test_nobody_researches_prices_for_an_event(judge, store, pretend, shops):
    shops.google_finds["google_events"] = {"events_results": [event()]}
    [offer] = shops.google.search(watch := store.add_watch(event_watch()))
    shops.pages[offer.url] = event_page(2_999) + "<p>Gates open at six</p>"
    pretend.will_as(PLANNER, plans(("price", 1, "Compare"), ("seller", 1, "Is it the real concert?")))
    pretend.will_as(SELLERS, uses("open_listing", listing=1), says("It's the real one."))
    pretend.will_as(JUDGE, verdicts((1, True, "The real concert.")))
    pretend.will_as(CRITIC, objects())
    judge(watch, [offer])

    assert pretend.asked_as(PRICES) == []
    assert len(pretend.asked_as(SELLERS)) == 2


def test_every_request_is_paid_for_under_the_name_of_its_agent(judge, watch, pretend, sql):
    pretend.will_as(PLANNER, plans(("price", 1, "Is it too cheap?")))
    pretend.will_as(PRICES, says("No."))
    pretend.will_as(JUDGE, verdicts((1, True, "Fine.")))
    pretend.will_as(CRITIC, objects())
    judge(watch, [listing()])

    rows = sql("SELECT purpose, cost_usd FROM ai_runs ORDER BY purpose")
    assert [row["purpose"] for row in rows] == ["judge", "judge: critic", "judge: planner", "judge: price"]
    assert all(float(row["cost_usd"]) == pytest.approx(0.006) for row in rows)


def test_the_daily_limit_stops_the_team_halfway(store, shops, watch, pretend):
    team = JudgeTeam(
        Claude(pretend.client, store, "claude-opus-5-6", limit_per_day=0.005), shops.catalog, shops.fetcher
    )
    pretend.will_as(PLANNER, plans())
    with pytest.raises(JudgeError, match="daily AI limit"):
        team(watch, [Case(listing())], [])

    assert len(pretend.requests) == 1


@pytest.mark.parametrize("role", [PLANNER, PRICES, JUDGE, CRITIC])
@pytest.mark.parametrize(
    "turn",
    [stops("refusal"), stops("max_tokens"), httpx2.Response(500)],
    ids=["declined", "cut off", "Claude is down"],
)
def test_if_anyone_fails_nothing_is_approved(judge, watch, pretend, role, turn):
    answers = {
        PLANNER: plans(("price", 1, "Is it too cheap?")),
        PRICES: says("No."),
        JUDGE: verdicts((1, True, "Fine.")),
        CRITIC: objects(),
    }
    for one, answer in (answers | {role: turn}).items():
        pretend.will_as(one, answer)

    with pytest.raises(JudgeError):
        judge(watch, [listing()])


@pytest.mark.parametrize("text", ["I think it's fine", '{"verdicts": "yes"}'])
def test_an_unclear_verdict_approves_nothing(judge, watch, pretend, text):
    pretend.will_as(PLANNER, plans())
    pretend.will_as(JUDGE, says(text))

    with pytest.raises(JudgeError, match="wasn't clear"):
        judge(watch, [listing()])


@pytest.mark.parametrize("chosen, kind", [("single", "JudgeAgent"), ("team", "JudgeTeam")])
def test_the_settings_choose_the_judge(chosen, kind, claude, shops):
    settings = Settings(_env_file=None, judge=chosen)
    assert type(ai_judge(settings, claude, shops.catalog, shops.fetcher)).__name__ == kind


def test_langgraph_is_only_loaded_for_the_team():
    code = (
        "import sys, tipoff.cli; print([m for m in sys.modules if m.startswith(('langgraph', 'langchain'))])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=PATIENCE)
    assert done.stdout.strip() == "[]"
