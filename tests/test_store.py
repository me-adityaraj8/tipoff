"""The queue, the lock, and saving a check: the parts that must not lose or repeat an alert."""

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import psycopg
import pytest
from conftest import PATIENCE, SERVER, TEST_DB, described, linked, listing

from tipoff.models import Decision, Detail, NoSuchWatch, Problem


def minutes_until_next_check(sql, watch_id):
    return sql(
        "SELECT extract(epoch FROM next_check_at - now()) / 60 AS m FROM watches WHERE id = %s", watch_id
    )[0]["m"]


def good(**changes):
    return Decision(listing(**changes), good=True, reason="New, and under your price.", judged_by="test")


def bad(**changes):
    return Decision(listing(**changes), good=False, reason="It's second-hand.", judged_by="test")


# --- taking turns ---------------------------------------------------------------


def test_a_new_watch_is_checked_right_away(store):
    watch = store.add_watch(described())

    assert store.take_next_check().id == watch.id


def test_a_watch_being_checked_is_not_given_to_anyone_else(store):
    store.add_watch(described())
    store.take_next_check()

    assert store.take_next_check() is None


def test_workers_running_at_the_same_time_get_different_watches(store):
    expected = {store.add_watch(described(title=f"Item {n}", query=f"item {n}")).id for n in range(20)}

    with ThreadPoolExecutor(8) as pool:
        taken = [w.id for w in pool.map(lambda _: store.take_next_check(), range(20))]

    assert sorted(taken) == sorted(expected)


def test_a_watch_that_another_worker_is_taking_is_skipped(store):
    first, second = (store.add_watch(described(query=f"item {n}")) for n in range(2))

    with ThreadPoolExecutor(1) as pool, store.pool.connection() as other_worker:
        other_worker.execute("SELECT 1 FROM watches WHERE id = %s FOR UPDATE", [first.id])
        assert pool.submit(store.take_next_check).result(PATIENCE).id == second.id


def test_the_watch_waiting_longest_goes_first(store, sql):
    store.add_watch(described(title="Newer", query="newer"))
    older = store.add_watch(described(title="Older", query="older"))
    sql("UPDATE watches SET next_check_at = now() - interval '1 hour' WHERE id = %s", older.id)

    assert store.take_next_check().id == older.id


@pytest.mark.parametrize("status", ["paused", "stopped"])
def test_paused_and_stopped_watches_are_not_checked(store, status):
    watch = store.add_watch(described())
    store.change_watch(watch.id, status=status)

    assert store.take_next_check() is None


# --- crashes --------------------------------------------------------------------


def test_if_part_of_a_check_cannot_be_saved_none_of_it_is(store):
    store.add_watch(linked())
    watch = store.take_next_check()
    unsavable = Decision(listing(source="page"), good=True, reason="\x00", judged_by="test")

    with pytest.raises(psycopg.DataError):
        store.finish_check(watch, [good(source="page"), unsavable], seen=listing(source="page"))

    assert store.recent_alerts() == []
    assert store.price_history(watch.id) == []
    assert store.get_watch(watch.id).lock == watch.lock  # so it's repeated once the lock runs out


def test_when_a_worker_crashes_its_watch_is_checked_again_once_the_lock_runs_out(store, sql):
    watch = store.add_watch(described())
    store.take_next_check()  # this worker never reports back
    sql("UPDATE watches SET locked_until = now() - interval '1 second'")

    assert store.take_next_check().id == watch.id


def test_results_from_a_worker_that_lost_its_lock_are_thrown_away(store, sql):
    watch = store.add_watch(described())
    slow = store.take_next_check()
    sql("UPDATE watches SET locked_until = now() - interval '1 second'")
    quick = store.take_next_check()

    assert store.finish_check(slow, [good()]) is False
    assert store.recent_alerts() == []

    assert store.finish_check(quick, [good()]) is True
    assert [a["watch_id"] for a in store.recent_alerts()] == [watch.id]


def test_a_check_is_saved_completely_or_not_at_all(store, sql):
    store.add_watch(linked())
    check = store.take_next_check()
    broken = Decision(listing(id="b", source="page"), good=True, reason=None, judged_by="test")

    with pytest.raises(Exception, match="reason"):
        store.finish_check(check, [good(source="page"), broken], seen=listing(source="page"))

    for table in ("prices", "decisions", "alerts", "deliveries"):
        assert sql(f"SELECT count(*) AS n FROM {table}")[0]["n"] == 0, table


# --- when the next check happens ------------------------------------------------


def test_after_a_check_the_next_one_is_a_full_interval_away(store, sql):
    watch = store.add_watch(described(check_every_hours=6))
    store.finish_check(store.take_next_check(), [])

    assert 6 * 60 * 0.89 < minutes_until_next_check(sql, watch.id) < 6 * 60 * 1.11
    assert store.take_next_check() is None


def test_each_failure_in_a_row_waits_longer_but_never_past_the_normal_interval(store, sql):
    watch = store.add_watch(described(check_every_hours=6))
    waits = []
    for _ in range(9):
        store.fail_check(store.take_next_check(), "The shop didn't answer.")
        waits.append(float(minutes_until_next_check(sql, watch.id)))
        sql("UPDATE watches SET next_check_at = now()")

    assert waits[0] < 12
    assert waits[0] < waits[2] < waits[4]
    assert max(waits) < 6 * 60 * 1.11
    after = store.get_watch(watch.id)
    assert (after.failures, after.last_error) == (9, "The shop didn't answer.")


def test_a_successful_check_clears_earlier_failures(store, sql):
    watch = store.add_watch(described())
    store.fail_check(store.take_next_check(), "The shop didn't answer.")
    sql("UPDATE watches SET next_check_at = now()")
    store.finish_check(store.take_next_check(), [])

    after = store.get_watch(watch.id)
    assert (after.failures, after.last_error) == (0, None)


def test_checking_now_moves_the_next_check_up(store):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [])
    store.check_now(watch.id)

    assert store.take_next_check().id == watch.id


# --- judging each listing once --------------------------------------------------


def test_a_listing_is_judged_once_at_each_price(store):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [bad(price=95_000_00)])

    same, cheaper = listing(price=95_000_00), listing(price=90_000_00)
    assert store.not_yet_judged(watch.id, [same, cheaper]) == [cheaper]


def test_one_watch_does_not_affect_what_another_has_judged(store):
    store.add_watch(described())
    store.finish_check(store.take_next_check(), [bad()])
    other = store.add_watch(described(title="For a friend", query="iphone 17 pro"))

    assert store.not_yet_judged(other.id, [listing()]) == [listing()]


def test_a_price_that_comes_back_after_days_away_counts_as_news(store, sql):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [good()])
    sql("UPDATE decisions SET last_seen_at = now() - interval '4 days'")

    assert store.not_yet_judged(watch.id, [listing()]) == [listing()]


def test_a_listing_that_stays_up_keeps_counting_as_judged(store, sql):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [good()])
    sql("UPDATE decisions SET last_seen_at = now() - interval '2 days'")

    store.not_yet_judged(watch.id, [listing()])  # it's still there two days later
    sql("UPDATE decisions SET last_seen_at = last_seen_at - interval '2 days'")

    assert store.not_yet_judged(watch.id, [listing()]) == []


def test_what_the_simple_rules_turned_down_can_be_judged_again(store):
    watch = store.add_watch(described())
    by_rules = [replace(bad(id="a"), judged_by="rules"), replace(good(id="b"), judged_by="rules")]
    store.finish_check(store.take_next_check(), [*by_rules, bad(id="c")])
    store.reopen_what_rules_turned_down()

    # You already heard about the good one, and the AI itself turned down the last one.
    left = store.not_yet_judged(watch.id, [listing(id="a"), listing(id="b"), listing(id="c")])
    assert [item.id for item in left] == ["a"]


def test_a_reason_stays_until_the_listing_is_judged_again(store):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [replace(bad(), reason="It's sold out.", judged_by="rules")])
    store.reopen_what_rules_turned_down()  # as every start with an AI key does
    assert [d["reason"] for d in store.recent_decisions(watch.id)] == ["It's sold out."]

    store.check_now(watch.id)
    store.finish_check(store.take_next_check(), [replace(bad(), reason="It's a case.")])
    assert [d["reason"] for d in store.recent_decisions(watch.id)] == ["It's a case."]


def test_an_alert_stays_when_its_listing_is_judged_again(store):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [good()])
    store.check_now(watch.id)
    store.finish_check(store.take_next_check(), [bad()])

    assert [d["good"] for d in store.recent_decisions(watch.id)] == [False, True]
    assert len(store.recent_alerts()[0]["items"]) == 1


def test_verdicts_from_before_the_shops_were_checked_are_made_again(store, sql):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [good()])
    sql("UPDATE decisions SET offer_id = NULL")  # what the first version saved

    assert store.not_yet_judged(watch.id, [listing()]) == [listing()]


def test_a_deal_says_when_a_later_look_turned_it_down(store, sql):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [good(id="a"), good(id="b")])
    store.check_now(watch.id)
    store.finish_check(store.take_next_check(), [replace(bad(id="a"), reason="The shop is too new.")])

    items = {item["offer_id"]: item["turned_down"] for item in store.recent_alerts()[0]["items"]}
    assert items == {"a": "The shop is too new.", "b": None}

    sql("UPDATE decisions SET offer_id = NULL WHERE good")  # the first version saved no offer
    items = [item["turned_down"] for item in store.recent_alerts()[0]["items"]]
    assert items == ["The shop is too new.", None]


# --- alerts ---------------------------------------------------------------------


def test_good_listings_from_one_check_share_one_alert_cheapest_first(store):
    store.add_watch(described())
    store.finish_check(
        store.take_next_check(),
        [good(id="a", price=96_000_00), bad(id="b", price=80_000_00), good(id="c", price=91_000_00)],
    )

    alerts = store.recent_alerts()
    assert len(alerts) == 1
    assert [item["price"] for item in alerts[0]["items"]] == [91_000_00, 96_000_00]


def test_an_alert_keeps_what_to_check_first(store):
    watch = store.add_watch(described())
    deal = Decision(listing(), True, "Cheaper than elsewhere.", "test", check_first="The warranty is short.")
    store.finish_check(store.take_next_check(), [deal])

    [item] = store.recent_alerts()[0]["items"]
    assert (item["check_first"], item["source"]) == ("The warranty is short.", "catalog")
    assert store.recent_decisions(watch.id)[0]["check_first"] == "The warranty is short."


def test_a_check_that_finds_nothing_good_sends_no_alert(store):
    store.add_watch(described())
    store.finish_check(store.take_next_check(), [bad()])

    assert store.recent_alerts() == []


def test_an_alert_is_queued_for_each_channel_except_the_browser(store, sql):
    store.add_watch(described(channels=["browser", "telegram", "email"]))
    store.finish_check(store.take_next_check(), [good()])

    assert sorted(r["channel"] for r in sql("SELECT channel FROM deliveries")) == ["email", "telegram"]


# --- Shopify's rules on keeping data --------------------------------------------


def test_catalog_prices_are_wiped_after_ten_minutes_and_titles_after_a_day(store, sql):
    store.add_watch(described())
    store.finish_check(store.take_next_check(), [good(source="catalog")])

    sql("UPDATE decisions SET decided_at = now() - interval '9 minutes'")
    store.wipe_expired_details()
    assert store.recent_alerts()[0]["items"][0]["price"] == 95_000_00

    sql("UPDATE decisions SET decided_at = now() - interval '11 minutes'")
    store.wipe_expired_details()
    item = store.recent_alerts()[0]["items"][0]
    assert (item["price"], item["title"]) == (None, "Apple iPhone 17 Pro 256GB")

    sql("UPDATE decisions SET decided_at = now() - interval '25 hours'")
    store.wipe_expired_details()
    item = store.recent_alerts()[0]["items"][0]
    assert (item["price"], item["title"]) == (None, None)
    assert item["reason"] == "New, and under your price."


def test_details_read_from_a_shops_own_page_are_kept(store, sql):
    store.add_watch(linked())
    store.finish_check(store.take_next_check(), [good(source="page")], seen=listing(source="page"))
    sql("UPDATE decisions SET decided_at = now() - interval '30 days'")
    store.wipe_expired_details()

    assert store.recent_alerts()[0]["items"][0]["price"] == 95_000_00


def test_price_history_is_kept_for_pages_but_never_for_the_catalog(store):
    page = store.add_watch(linked())
    store.finish_check(store.take_next_check(), [], seen=listing(price=2_500_00, source="page"))
    found = store.add_watch(described())
    store.finish_check(store.take_next_check(), [], seen=listing(source="catalog"))

    assert [p["price"] for p in store.price_history(page.id)] == [2_500_00]
    assert store.price_history(found.id) == []


# --- managing watches -----------------------------------------------------------


def test_starting_the_same_watch_twice_returns_the_first_one(store):
    first = store.add_watch(described())
    again = store.add_watch(described(target_price=90_000_00))

    assert again.id == first.id
    assert len(store.list_watches()) == 1
    assert again.target_price == 90_000_00


def test_exact_criteria_are_kept(store):
    black = [Detail(name="Storage", value="256 GB"), Detail(name="Colour", value="Black")]
    watch = store.add_watch(described(query="iPhone 17", details=black, avoid=["pro"], sellers="known"))

    assert store.get_watch(watch.id) == watch
    assert (watch.details, watch.avoid, watch.sellers) == (black, ["pro"], "known")
    assert watch.search_words == "iPhone 17 256 GB Black"


def test_another_version_of_the_same_item_is_another_watch(store):
    small, big = [Detail(name="Storage", value="256 GB")], [Detail(name="Storage", value="512 GB")]
    first = store.add_watch(described(query="iPhone 17", details=small))
    other = store.add_watch(described(query="iPhone 17", details=big))
    again = store.add_watch(described(query="iphone 17", details=small, target_price=80_000_00))

    assert other.id != first.id
    assert (again.id, again.target_price) == (first.id, 80_000_00)


def test_a_stopped_watch_is_hidden_but_can_be_started_again(store):
    watch = store.add_watch(described())
    store.change_watch(watch.id, status="stopped")
    assert store.list_watches() == []

    store.change_watch(watch.id, status="active")
    assert [w.id for w in store.list_watches()] == [watch.id]


def test_changing_a_watch_that_does_not_exist_says_so(store):
    with pytest.raises(NoSuchWatch):
        store.change_watch(999, status="paused")


def test_changing_a_watch_throws_away_a_check_that_was_using_the_old_settings(store):
    watch = store.add_watch(described(target_price=100_000_00))
    running = store.take_next_check()
    store.change_watch(watch.id, target_price=80_000_00)

    assert store.finish_check(running, [good(price=95_000_00)]) is False
    assert store.recent_alerts() == []
    assert store.take_next_check().target_price == 80_000_00


def test_stopping_a_watch_during_a_check_means_no_alert(store):
    watch = store.add_watch(described())
    running = store.take_next_check()
    store.change_watch(watch.id, status="stopped")
    store.finish_check(running, [good()])

    assert store.recent_alerts() == []


def test_there_is_a_limit_on_how_many_watches_you_can_have(store):
    for n in range(25):
        store.add_watch(described(title=f"Item {n}", query=f"item {n}"))

    with pytest.raises(Problem, match="Stop one"):
        store.add_watch(described(title="One more", query="one more"))


# --- checking changes -----------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"target_price": -5},
        {"target_price": None},
        {"check_every_hours": 0},
        {"url": "https://shop.example/x"},
    ],
    ids=["a negative price", "no price for a described item", "every 0 hours", "words and a link"],
)
def test_a_change_that_makes_no_sense_is_refused(store, changes):
    watch = store.add_watch(described())

    with pytest.raises(ValueError):
        store.change_watch(watch.id, **changes)
    assert store.get_watch(watch.id) == watch


# --- why a watch stayed quiet ---------------------------------------------------


def test_recent_decisions_show_the_newest_first_with_reasons(store):
    watch = store.add_watch(described())
    for reason in ("Wrong model.", "It's a case."):
        store.finish_check(store.take_next_check(), [Decision(listing(id=reason), False, reason, "rules")])
        store.check_now(watch.id)

    assert [d["reason"] for d in store.recent_decisions(watch.id)] == ["It's a case.", "Wrong model."]
    assert len(store.recent_decisions(watch.id, limit=1)) == 1


def test_the_cheapest_listing_of_a_check_is_the_last_to_be_left_out(store):
    watch = store.add_watch(described())
    prices = [52_000_00, 4_199_00, 91_000_00]
    store.finish_check(store.take_next_check(), [bad(id=str(price), price=price) for price in prices])

    assert [d["price"] for d in store.recent_decisions(watch.id, limit=2)] == [4_199_00, 52_000_00]


@pytest.mark.parametrize("busy", [1, 6], ids=["one connection", "after a busy moment"])
def test_a_database_that_paused_and_came_back_goes_unnoticed(store, busy):
    """Free databases pause when nobody asks them anything, and close every connection."""
    store.add_watch(described())
    all_at_once = threading.Barrier(busy, timeout=PATIENCE)

    def ask():
        with store.pool.connection() as conn:
            conn.execute("SELECT 1")
            all_at_once.wait()

    with ThreadPoolExecutor(busy) as pool:
        for asked in [pool.submit(ask) for _ in range(busy)]:
            asked.result()
    with psycopg.connect(f"{SERVER}/{TEST_DB}") as outside:
        outside.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )

    assert len(store.overview()) == 1
