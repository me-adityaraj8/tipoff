"""What Tipoff remembers of a check: every followed page, the best price, the evidence and each step."""

import threading

import pytest
from conftest import described, linked, listing

from tipoff.models import Decision, Evidence
from tipoff.store import Store


def sold_by(shop: str, price: int, **changes):
    url = f"https://{shop.lower()}.example/iphone"
    return listing(**({"id": url, "url": url, "seller": shop, "source": "shop", "price": price} | changes))


@pytest.fixture
def phone(store):
    return store.add_watch(described())


@pytest.fixture
def checked(store, phone, sql):
    """Save one check of the phone, a while after the one before."""

    def save(*pages, **more):
        sql("UPDATE prices SET seen_at = seen_at - interval '6 hours'")
        sql("UPDATE pages SET seen_at = seen_at - interval '6 hours'")
        sql("UPDATE watches SET next_check_at = now()")
        assert store.finish_check(store.take_next_check(), more.pop("decisions", []), pages=pages, **more)

    return save


# --- the pages of big shops -----------------------------------------------------------


def test_every_page_has_a_history_and_the_watch_has_the_best_price(store, phone, checked):
    checked(sold_by("Poorvika", 94_000_00), sold_by("Apple", 99_900_00))
    checked(sold_by("Poorvika", 95_000_00), sold_by("Apple", 93_900_00))

    assert [row["price"] for row in store.price_history(phone.id)] == [94_000_00, 93_900_00]
    pages = {page["shop"]: page for page in store.followed_pages(phone.id)}
    assert [row["price"] for row in pages["Poorvika"]["prices"]] == [94_000_00, 95_000_00]
    assert (pages["Apple"]["price"], pages["Apple"]["available"]) == (93_900_00, True)


def test_a_page_that_cant_be_read_today_still_counts_for_the_best_price(store, phone, checked, sql):
    checked(sold_by("Poorvika", 94_000_00), sold_by("Apple", 99_900_00))
    checked(sold_by("Apple", 99_900_00))
    assert store.price_history(phone.id)[-1]["price"] == 94_000_00

    sql("UPDATE pages SET seen_at = seen_at - interval '3 days' WHERE shop = 'Poorvika'")
    checked(sold_by("Apple", 99_900_00))
    assert store.price_history(phone.id)[-1]["price"] == 99_900_00  # nobody has seen the other for days


def test_what_is_sold_out_is_never_the_best_price(store, phone, checked):
    checked(sold_by("Poorvika", 94_000_00, available=False), sold_by("Apple", 99_900_00))
    checked(sold_by("Poorvika", 94_000_00, available=False), sold_by("Apple", 99_900_00, available=False))

    assert [(row["price"], row["available"]) for row in store.price_history(phone.id)] == [
        (99_900_00, True),
        (94_000_00, False),
    ]


def test_a_page_with_something_else_is_skipped_from_then_on(store, phone, checked):
    other = sold_by("Croma", 12_000_00, title="Apple iPhone 17 Pro Max 256GB")
    checked(sold_by("Poorvika", 94_000_00), misfits=[other])

    assert store.pages_to_skip(phone.id) == {other.url}
    assert [page["shop"] for page in store.followed_pages(phone.id)] == ["Poorvika"]
    assert store.price_history(phone.id)[-1]["price"] == 94_000_00


def test_another_item_starts_with_an_empty_history(store, phone, checked):
    checked(sold_by("Poorvika", 94_000_00))
    store.change_watch(phone.id, query="iPhone 17")

    assert store.followed_pages(phone.id) == []
    assert store.price_history(phone.id) == []


def test_the_best_shop_is_part_of_the_overview(store, phone, checked):
    checked(
        sold_by("Poorvika", 94_000_00), sold_by("Apple", 93_900_00, picture="https://apple.example/a.jpg")
    )
    [watch] = store.overview()

    assert [(shop["shop"], shop["price"]) for shop in watch["shops"]] == [
        ("Apple", 93_900_00),
        ("Poorvika", 94_000_00),
    ]
    assert watch["picture"] == "https://apple.example/a.jpg"
    assert [point["price"] for point in watch["recent_prices"]] == [93_900_00]


# --- the evidence ---------------------------------------------------------------------


def test_the_evidence_is_kept_with_the_decision(store, phone, checked):
    evidence = (Evidence("price", "yes", "It's within your limit."), Evidence("page", "no", "It's sold out."))
    checked(decisions=[Decision(listing(), False, "It's sold out.", "rules", evidence=evidence)])

    assert store.recent_decisions(phone.id)[0]["evidence"] == [
        {"about": "price", "verdict": "yes", "says": "It's within your limit."},
        {"about": "page", "verdict": "no", "says": "It's sold out."},
    ]


def test_what_you_were_told_is_known_without_keeping_a_catalog_price(store, phone, checked):
    good = Decision(listing(price=77_000_00), True, "Good.", "rules")
    page = Decision(sold_by("Poorvika", 90_000_00), True, "Good.", "rules")
    checked(decisions=[good, page])
    store.wipe_expired_details()

    told = {row["offer_id"]: row for row in store.already_told(phone.id)}
    assert told["listing-1"]["level"] == 4  # over 20% under the limit, in steps of 5%
    assert told["Poorvika"]["price"] == 90_000_00  # any colour at the same shop is the same offer


def test_another_limit_makes_those_levels_mean_nothing(store, phone, checked):
    checked(decisions=[Decision(listing(price=77_000_00), True, "Good.", "rules")])
    store.change_watch(phone.id, target_price=90_000_00)

    assert store.already_told(phone.id)[0]["level"] is None


# --- what each check did ----------------------------------------------------------------

STEPS = [{"about": "search", "who": "Poorvika", "says": "₹94,000", "state": "done"}]


def test_a_check_can_be_followed_step_by_step(store, phone):
    check = store.take_next_check()
    run = store.start_run(check)
    store.note_steps(run, check, STEPS)

    [going] = store.recent_runs(phone.id)
    assert (going["steps"], going["finished_at"]) == (STEPS, None)
    assert store.overview()[0]["run"]["steps"] == STEPS

    store.finish_check(check, [], run=run, steps=STEPS, looked=12, outcome="Nothing new.")
    [done] = store.recent_runs(phone.id)
    assert (done["outcome"], done["looked"]) == ("Nothing new.", 12)
    assert done["finished_at"]


def test_noting_a_step_also_keeps_the_watch_from_being_taken_again(store, phone, sql):
    check = store.take_next_check()
    run = store.start_run(check)
    sql("UPDATE watches SET locked_until = now() + interval '1 second'")
    store.note_steps(run, check, STEPS)

    assert sql("SELECT locked_until > now() + interval '1 minute' AS safe FROM watches")[0]["safe"]


def test_a_failed_check_says_so(store, phone):
    check = store.take_next_check()
    store.fail_check(check, "That website isn't working right now.", run=store.start_run(check), steps=STEPS)

    [run] = store.recent_runs(phone.id)
    assert (run["outcome"], run["failed"]) == ("That website isn't working right now.", True)


def test_a_check_that_was_cut_off_doesnt_look_busy_forever(store, phone, sql):
    store.start_run(store.take_next_check())  # and then the computer went to sleep
    sql("UPDATE watches SET locked_until = now() - interval '1 second'")
    store.start_run(store.take_next_check())

    now, before = store.recent_runs(phone.id)
    assert now["finished_at"] is None
    assert (before["failed"], before["outcome"]) == (True, "This check was cut off.")


def test_only_the_latest_runs_are_kept(store, phone, sql):
    for _ in range(3):
        sql("UPDATE watches SET next_check_at = now()")
        check = store.take_next_check()
        store.finish_check(check, [], run=store.start_run(check), keep_runs=2)

    assert len(store.recent_runs(phone.id)) == 2


# --- the background --------------------------------------------------------------------


def test_the_page_knows_whether_anyone_is_checking(store, sql):
    assert store.workers() == []
    store.note_worker("page 1")
    assert [worker["name"] for worker in store.workers()] == ["page 1"]

    sql("UPDATE workers SET seen_at = now() - interval '1 minute', back_at = now() - interval '10 seconds'")
    assert store.workers() == []


def test_a_scheduled_round_is_expected_back_later(store, sql):
    store.note_worker("schedule", back_in_minutes=120)
    sql("UPDATE workers SET seen_at = now() - interval '1 hour', back_at = back_at - interval '1 hour'")

    assert [worker["name"] for worker in store.workers()] == ["schedule"]


def test_two_programs_can_start_at_the_same_time(store):
    url = store.pool.conninfo
    problems = []

    def start():
        try:
            one = Store(url)
            one.create_tables()
            one.close()
        except Exception as problem:
            problems.append(problem)

    threads = [threading.Thread(target=start) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert problems == []


def test_links_keep_their_own_history(store, sql):
    lamp = store.add_watch(linked())
    for price in (2_500_00, 2_400_00):
        sql("UPDATE watches SET next_check_at = now()")
        store.finish_check(store.take_next_check(), [], seen=listing(price=price, source="page"))

    assert [row["price"] for row in store.price_history(lamp.id)] == [2_500_00, 2_400_00]
    assert store.followed_pages(lamp.id) == []
