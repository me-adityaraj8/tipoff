"""One full check: look up, compare, judge only what's new, save."""

import logging
import threading
import time

import psycopg
import pytest
from conftest import PATIENCE, catalog_item, described, linked

from tipoff.checks import Background, Job
from tipoff.judge import JudgeError
from tipoff.models import Decision

LAMP = "https://shop.example/lamp"


class Judge:
    """Approves everything, and remembers what it was asked."""

    def __init__(self):
        self.asked: list[list[int]] = []
        self.broken = False

    def __call__(self, watch, cases, history):
        self.asked.append([case.listing.price for case in cases])
        if self.broken:
            raise JudgeError("The AI isn't answering.")
        return [Decision(case.listing, True, "Looks right.", "test", "", case.evidence) for case in cases]


@pytest.fixture
def judge():
    return Judge()


@pytest.fixture
def check(store, shops, judge, sql):
    """Run one check now, whatever the schedule says."""
    checker = shops.checker(store, judge)

    def run():
        sql("UPDATE watches SET next_check_at = now() - interval '1 second'")
        return checker.run_next()

    return run


def alerted_prices(store):
    return [[item["price"] for item in alert["items"]] for alert in store.recent_alerts()]


def test_a_listing_under_your_price_is_judged_and_you_are_told(store, shops, check):
    store.add_watch(described(target_price=100_000_00))
    shops.sells(95_000_00)
    check()

    assert alerted_prices(store) == [[95_000_00]]


def test_exactly_your_price_counts(store, shops, check):
    store.add_watch(described(target_price=95_000_00))
    shops.sells(95_000_00)
    check()

    assert alerted_prices(store) == [[95_000_00]]


@pytest.mark.parametrize(
    "item",
    [
        catalog_item(100_001_00),
        catalog_item(95_000_00, availability={"available": False}),
        catalog_item(95_000_00, condition=["secondhand"]),
        catalog_item(1_100_00, currency="USD"),
    ],
    ids=["too expensive", "out of stock", "second-hand", "another currency"],
)
def test_the_judge_is_not_bothered_with_listings_code_can_rule_out(store, shops, judge, check, item):
    store.add_watch(described(target_price=100_000_00, condition="new"))
    shops.found = [item]
    check()

    assert judge.asked == []
    assert store.recent_alerts() == []


def test_second_hand_is_fine_if_you_said_so(store, shops, check):
    store.add_watch(described(condition="any"))
    shops.sells(60_000_00, condition=["secondhand"])
    check()

    assert alerted_prices(store) == [[60_000_00]]


def test_the_judge_wakes_only_when_something_changed(store, shops, judge, check):
    store.add_watch(described())
    shops.sells(95_000_00)
    check()
    check()
    check()
    assert judge.asked == [[95_000_00]]

    shops.sells(94_000_00)  # a little less isn't news
    check()
    assert judge.asked == [[95_000_00]]

    shops.sells(88_000_00)
    check()
    assert judge.asked == [[95_000_00], [88_000_00]]
    assert alerted_prices(store) == [[88_000_00], [95_000_00]]


def test_if_the_judge_is_down_the_deal_waits_for_the_next_check(store, shops, judge, check):
    watch = store.add_watch(described())
    shops.sells(95_000_00)
    judge.broken = True
    check()
    assert store.recent_alerts() == []
    assert store.get_watch(watch.id).last_error == "The AI isn't answering."

    judge.broken = False
    check()
    assert alerted_prices(store) == [[95_000_00]]
    assert store.get_watch(watch.id).failures == 0


def test_if_a_shop_is_down_the_check_is_tried_again(store, shops, check):
    watch = store.add_watch(described())
    shops.sells(95_000_00)
    shops.down = True
    check()
    assert store.get_watch(watch.id).failures == 1

    shops.down = False
    check()
    assert alerted_prices(store) == [[95_000_00]]


def test_a_pasted_link_builds_a_price_history_and_alerts_on_the_drop(store, shops, check):
    watch = store.add_watch(linked(url=LAMP, target_price=2_000_00))
    for price in (2_500_00, 2_400_00, 1_900_00):
        shops.page_shows(LAMP, price)
        check()

    assert [p["price"] for p in store.price_history(watch.id)] == [2_500_00, 2_400_00, 1_900_00]
    assert alerted_prices(store) == [[1_900_00]]


def test_a_link_without_a_target_alerts_on_a_real_drop_only(store, shops, check):
    store.add_watch(linked(url=LAMP, target_price=None))
    for price in (2_500_00, 2_500_00, 2_600_00, 2_550_00, 2_480_00, 2_300_00, 2_290_00):
        shops.page_shows(LAMP, price)
        check()

    assert alerted_prices(store) == [[2_300_00]]


def test_a_link_without_a_target_alerts_when_it_is_back_in_stock(store, shops, check):
    store.add_watch(linked(url=LAMP, target_price=None))
    shops.page_shows(LAMP, 2_500_00, in_stock=False)
    check()
    assert store.recent_alerts() == []

    shops.page_shows(LAMP, 2_500_00, in_stock=True)
    check()
    assert alerted_prices(store) == [[2_500_00]]


def test_a_bug_during_a_check_is_recorded_without_showing_its_details(store, shops, sql):
    def broken_judge(*_):
        raise ZeroDivisionError("secret internals")

    watch = store.add_watch(described())
    shops.sells(95_000_00)
    assert shops.checker(store, broken_judge).run_next() is True

    error = store.get_watch(watch.id).last_error
    assert error
    assert "secret" not in error


def test_a_check_that_cannot_be_saved_is_reported(store, shops):
    store.add_watch(described())
    shops.sells(95_000_00)
    unsavable = lambda watch, cases, history: [Decision(cases[0].listing, True, "\x00", "test")]  # noqa: E731
    shops.checker(store, unsavable).run_next()

    [watch] = store.list_watches()
    assert (watch.failures, watch.last_error) == (1, "Something went wrong inside Tipoff.")
    assert watch.lock is None  # it waits its turn like any other failed check


def test_a_listing_with_broken_characters_does_not_block_the_others(store, shops, check):
    store.add_watch(described())
    shops.found = [
        catalog_item(95_000_00, id="odd", title="iPhone\x00 17 Pro", seller={"name": "Sh\x00op"}),
        catalog_item(96_000_00, id="normal"),
    ]
    check()

    assert alerted_prices(store) == [[95_000_00, 96_000_00]]
    assert store.recent_alerts()[0]["items"][0]["title"] == "iPhone 17 Pro"


# --- several sources --------------------------------------------------------------------


POORVIKA = "https://poorvika.example/p/apple-iphone-17-pro-256gb-black"
POORVIKA_BLUE = "https://poorvika.example/p/apple-iphone-17-pro-256gb-blue"
CROMA = "https://croma.example/p/apple-iphone-17-pro-256gb"


def test_every_big_shops_price_is_kept_even_if_its_too_expensive(store, shops, check):
    watch = store.add_watch(described(target_price=90_000_00))
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 256GB", 119_000)
    shops.big_shop_sells(store, CROMA, "Apple iPhone 17 Pro 256GB", 121_000)
    check()
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 256GB", 112_000)
    check()

    pages = {page["shop"]: page for page in store.followed_pages(watch.id)}
    assert [row["price"] for row in pages["Poorvika"]["prices"]] == [119_000_00, 112_000_00]
    assert pages["Croma"]["price"] == 121_000_00
    assert [row["price"] for row in store.price_history(watch.id)] == [119_000_00, 112_000_00]
    assert store.recent_alerts() == []


def test_a_big_shop_with_two_colours_is_one_offer(store, shops, judge, check):
    store.add_watch(described())
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 256GB (Black)", 96_000)
    shops.big_shop_sells(store, POORVIKA_BLUE, "Apple iPhone 17 Pro 256GB (Blue)", 95_000)
    check()

    assert alerted_prices(store) == [[95_000_00]]


def test_a_page_that_sells_something_else_isnt_opened_again(store, shops, check):
    watch = store.add_watch(described())
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 512GB", 95_000)
    check()

    assert store.recent_alerts() == []
    assert store.pages_to_skip(watch.id) == {POORVIKA}


# --- what the page can show about a check --------------------------------------------------


def test_each_check_leaves_a_record_of_what_was_done(store, shops, check):
    watch = store.add_watch(described(target_price=100_000_00))
    shops.found = [
        catalog_item(95_000_00, id="good"),
        catalog_item(99_999_00, id="gone", availability={"available": False}, seller={"name": "B"}),
    ]
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 256GB", 119_000)
    check()

    [run] = store.recent_runs(watch.id)
    assert (run["looked"], run["failed"], run["outcome"]) == (3, False, "1 new deal")
    assert [(step["about"], step["state"]) for step in run["steps"]] == [
        ("search", "done"),
        ("search", "done"),
        ("compare", "done"),
        ("verify", "done"),
        ("judge", "done"),
    ]
    said = [step["says"] for step in run["steps"]]
    assert "Prices aren't kept" not in " ".join(said)
    assert said[2] == "1 sold out, 1 over your limit, 1 could fit"
    assert said[4] == "1 worth telling you, 0 turned down"


def test_a_record_never_holds_a_price_from_the_catalog(store, shops, check, sql):
    store.add_watch(described(target_price=100_000_00))
    shops.sells(95_123_00)
    check()

    assert "95,123" not in str(sql("SELECT steps, outcome FROM runs"))
    assert "95,123" not in str(sql("SELECT reason, check_first, evidence FROM decisions"))


def test_a_failed_check_says_where_it_stopped(store, shops, check):
    watch = store.add_watch(described())
    shops.down = True
    check()

    [run] = store.recent_runs(watch.id)
    assert run["failed"]
    assert [step["who"] for step in run["steps"] if step["state"] == "problem"] == ["Shopify's catalog"]
    assert run["outcome"] == store.get_watch(watch.id).last_error


def test_a_check_with_nothing_new_is_short(store, shops, check):
    watch = store.add_watch(described())
    shops.sells(95_000_00)
    check()
    check()

    latest = store.recent_runs(watch.id)[0]
    assert latest["outcome"] == "Nothing new"
    assert latest["steps"][-1]["says"] == "1 could fit, but nothing changed"


def test_it_says_when_nothing_is_due(store, shops, judge):
    assert shops.checker(store, judge).run_next() is False


def wait_for(something):
    deadline = time.monotonic() + PATIENCE
    while not something() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert something(), "waited too long"


def test_background_work_goes_on_by_itself_and_stops_when_told(store, shops, judge):
    store.add_watch(described())
    shops.sells(95_000_00)
    checker = shops.checker(store, judge)
    background = Background([Job(checker.run_next, rest=0.05, threads=3)])
    background.start()
    wait_for(store.recent_alerts)
    background.stop()

    assert alerted_prices(store) == [[95_000_00]]
    assert len(background.threads) == 3
    assert not any(thread.is_alive() for thread in background.threads)


def test_everything_thats_due_can_be_done_in_one_go(store, shops, judge):
    for number in range(4):
        store.add_watch(described(query=f"iPhone 17 Pro 256GB {'x' * number}".strip()))
    shops.sells(95_000_00)
    checker, after = shops.checker(store, judge), []
    broken = Job(lambda: 1 / 0)
    Background([Job(checker.run_next, threads=3), broken, Job(lambda: after.append(1))]).run_once()

    assert store.take_next_check() is None
    assert len(judge.asked) == 4
    assert after == [1]


def test_one_failing_job_does_not_stop_the_background_work():
    calls = []

    def unlucky():
        calls.append(1)
        raise RuntimeError("the database went away")

    background = Background([Job(unlucky, rest=0.01)])
    background.start()
    wait_for(lambda: len(calls) >= 3)
    background.stop()


def test_the_log_says_once_that_the_database_went_away_and_once_that_it_is_back(caplog):
    caplog.set_level(logging.INFO)
    tries = []

    def look():
        tries.append(1)
        if len(tries) <= 3:
            raise psycopg.OperationalError("connection refused")

    background = Background([Job(look, rest=0.01)])
    background.start()
    wait_for(lambda: len(tries) >= 6)
    background.stop()

    gone, back = caplog.records  # no more than these two, whatever the number of tries
    assert "database isn't answering" in gone.getMessage() and "connection refused" in gone.getMessage()
    assert "database is back" in back.getMessage()
    assert not gone.exc_info  # it isn't a bug, so there's no crash report


def test_all_workers_together_say_it_only_once(caplog):
    tries = []

    def look():
        tries.append(1)
        raise psycopg.OperationalError("connection refused")

    background = Background([Job(look, rest=0.01, threads=4)])
    background.start()
    wait_for(lambda: len(tries) >= 20)
    background.stop()

    assert len(caplog.records) == 1


def test_each_job_rests_for_its_own_time():
    often, rarely = [], []
    background = Background([Job(lambda: often.append(1), rest=0.01), Job(lambda: rarely.append(1), rest=60)])
    background.start()
    wait_for(lambda: len(often) >= 5)
    background.stop()

    assert len(rarely) == 1


def test_a_stuck_job_cannot_keep_the_program_open():
    let_go = threading.Event()
    background = Background([Job(let_go.wait, threads=4)])
    background.start()
    started = time.monotonic()
    background.stop(timeout=0.2)
    took = time.monotonic() - started
    let_go.set()

    assert took < 0.6  # the limit is for all four together, not 0.2 seconds for each
