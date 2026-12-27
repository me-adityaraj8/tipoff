"""Asking first. Tipoff pauses or stops a watch only after the person said yes to exactly that."""

import pytest
from conftest import SERVER, TEST_DB, described
from pretend_ai import says, stops, uses, uses_all
from test_chat import change_watch

from tipoff.agent import AI, AgentError
from tipoff.chat import Chat
from tipoff.settings import Settings
from tipoff.store import Store

KEPT = ("chat_runs", "checkpoints", "checkpoint_blobs", "checkpoint_writes")


def new_chat(ai, store, shops):
    return Chat(ai, store, shops.catalog, shops.fetcher, shops.google, Settings(_env_file=None))


@pytest.fixture
def chat(ai, store, shops):
    return new_chat(ai, store, shops)


@pytest.fixture
def phone(store):
    return store.add_watch(described(title="iPhone 17"))


@pytest.fixture
def lamp(store):
    return store.add_watch(described(title="Desk lamp", query="Desk lamp"))


def pause(*watches, to="paused"):
    return uses("pause_or_stop", watches=[watch.id for watch in watches], to=to)


def status(store, watch):
    return store.get_watch(watch.id).status


def question(events) -> dict:
    """What it asked, after it stopped to wait."""
    *_, last = events
    return last["ask"]


def answer(events) -> str:
    *_, last = events
    return last["answer"]


def kept(sql) -> str:
    """Everything that's stored about messages that aren't finished."""
    found = ""
    for table in KEPT:
        if sql("SELECT to_regclass(%s) AS there", table)[0]["there"]:
            for row in sql(f"SELECT * FROM {table}"):
                found += "".join(
                    v.decode("utf-8", "ignore") if isinstance(v, bytes) else str(v) for v in row.values()
                )
    return found


# --- asking -----------------------------------------------------------------------


def test_it_asks_before_it_pauses_anything(chat, pretend, store, phone, lamp):
    pretend.will(pause(phone, lamp))
    asked = question(chat.send("Pause everything, no money till January"))

    [one] = asked["questions"]
    assert (one["text"], one["items"], one["yes"]) == (
        "Pause 2 watches?",
        ["iPhone 17", "Desk lamp"],
        "Pause",
    )
    assert (status(store, phone), status(store, lamp)) == ("active", "active")
    assert len(pretend.requests) == 1  # it really waits


def test_yes_does_it(chat, pretend, store, phone, lamp):
    pretend.will(pause(phone, to="stopped"), says("Stopped."))
    asked = question(chat.send("Stop the iPhone"))
    assert asked["questions"][0]["text"] == "Stop this watch?"

    assert answer(chat.reply(asked["id"], True)) == "Stopped."
    assert (status(store, phone), status(store, lamp)) == ("stopped", "active")
    assert '"status": "stopped"' in pretend.tool_results()[-1]


def test_no_changes_nothing_and_the_ai_hears_it(chat, pretend, store, phone):
    pretend.will(pause(phone), says("OK, I left it alone."))
    asked = question(chat.send("Pause it"))

    assert answer(chat.reply(asked["id"], False)) == "OK, I left it alone."
    assert status(store, phone) == "active"
    assert "said no" in pretend.tool_results()[-1]


def test_the_whole_exchange_is_in_the_chat_afterwards(chat, pretend, store, phone):
    pretend.will(pause(phone), says("Paused."))
    asked = question(chat.send("Pause it"))
    assert store.chat_messages() == []
    assert list(chat.reply(asked["id"], True)) == [{"step": "You said yes"}, {"answer": "Paused."}]

    first, second = store.chat_messages()
    assert (first["text"], second["text"]) == ("Pause it", "Paused.")
    assert second["steps"] == ["Asking you first", "You said yes"]


def test_nothing_to_pause_needs_no_question(chat, pretend, store, phone):
    store.change_watch(phone.id, status="paused")
    pretend.will(pause(phone), uses("pause_or_stop", watches=[999], to="stopped"), says("Nothing to do."))
    assert answer(chat.send("Pause it")) == "Nothing to do."

    already, missing = pretend.tool_results()
    assert "already" in already
    assert "999" in missing


def test_a_stopped_watch_does_not_come_back_as_a_paused_one(chat, pretend, store, phone, lamp):
    store.change_watch(phone.id, status="stopped")
    pretend.will(pause(phone, lamp), says("Paused."))
    asked = question(chat.send("Pause everything"))
    assert asked["questions"][0]["items"] == ["Desk lamp"]
    list(chat.reply(asked["id"], True))

    assert (status(store, phone), status(store, lamp)) == ("stopped", "paused")


def test_no_only_stops_what_was_asked_about(chat, pretend, store, phone, lamp):
    pretend.will(uses_all(change_watch(phone.id, target_price=90_000), pause(lamp)), says("Done."))
    asked = question(chat.send("iPhone at 90k, and pause the lamp"))
    assert store.get_watch(phone.id).target_price == 100_000_00
    list(chat.reply(asked["id"], False))

    assert store.get_watch(phone.id).target_price == 90_000_00
    assert status(store, lamp) == "active"


# --- a yes counts once, and only for what was shown ---------------------------------


def test_a_yes_does_not_cover_the_next_thing(chat, pretend, store, phone, lamp):
    pretend.will(pause(phone), pause(lamp), says("OK."))
    first = question(chat.send("Pause the iPhone"))
    second = question(chat.reply(first["id"], True))
    assert second["questions"][0]["items"] == ["Desk lamp"]
    assert (status(store, phone), status(store, lamp)) == ("paused", "active")

    list(chat.reply(second["id"], False))
    assert status(store, lamp) == "active"


def test_a_yes_counts_even_if_they_close_the_page_right_away(chat, pretend, store, phone):
    pretend.will(pause(phone), says("Paused."))
    asked = question(chat.send("Pause it"))
    working = chat.reply(asked["id"], True)
    next(working)
    working.close()
    assert status(store, phone) == "paused"


def test_a_question_can_only_be_answered_once(chat, pretend, store, phone):
    pretend.will(pause(phone), says("Paused."))
    asked = question(chat.send("Pause it"))
    list(chat.reply(asked["id"], True))
    store.change_watch(phone.id, status="active")

    with pytest.raises(AgentError, match="no longer open"):
        list(chat.reply(asked["id"], True))
    assert status(store, phone) == "active"


def test_two_processes_cannot_both_act_on_one_yes(chat, pretend, store, phone):
    pretend.will(pause(phone))
    asked = question(chat.send("Pause it"))
    assert store.take_chat_question(asked["id"])["asked"] == "Pause it"
    assert store.take_chat_question(asked["id"]) is None


def test_what_changed_since_the_question_is_not_covered(chat, pretend, store, phone, lamp):
    store.change_watch(phone.id, status="paused")
    pretend.will(pause(phone, lamp, to="paused"), says("Something changed."))
    asked = question(chat.send("Pause everything"))  # only about the lamp
    store.change_watch(phone.id, status="active")
    list(chat.reply(asked["id"], True))

    assert (status(store, phone), status(store, lamp)) == ("active", "active")
    assert "changed since" in pretend.tool_results()[-1]


def test_nobody_else_can_answer(chat, pretend, store, sql, phone):
    ben = sql("INSERT INTO people (email, password) VALUES ('ben@example.com', 'x') RETURNING id")[0]["id"]
    pretend.will(pause(phone))
    asked = question(chat.send("Pause it"))

    assert store.of(ben).chat_question() is None
    with pytest.raises(AgentError, match="no longer open"):
        list(chat.of(store.of(ben)).reply(asked["id"], True))
    assert status(store, phone) == "active"


# --- waiting ----------------------------------------------------------------------


def test_the_question_survives_a_restart(chat, pretend, phone, shops):
    pretend.will(pause(phone), says("Paused."))
    asked = question(chat.send("Pause it"))

    store = Store(f"{SERVER}/{TEST_DB}")  # as if Tipoff had been asleep in between
    try:
        ai = AI(pretend.client, store, model="openai/gpt-oss-120b", tokens_per_day=100_000)
        waiting = store.chat_question()
        assert (waiting["id"], waiting["asked"]) == (asked["id"], "Pause it")
        assert waiting["questions"] == asked["questions"]
        assert answer(new_chat(ai, store, shops).reply(waiting["id"], True)) == "Paused."
        assert status(store, phone) == "paused"
    finally:
        store.close()


@pytest.mark.parametrize(("typed", "after"), [("Yes.", "paused"), ("no", "active")])
def test_typing_yes_or_no_answers_it_too(chat, pretend, store, phone, typed, after):
    pretend.will(pause(phone), says("OK."))
    question(chat.send("Pause it"))
    assert answer(chat.send(typed)) == "OK."
    assert status(store, phone) == after


def test_saying_something_else_instead_drops_the_question(chat, pretend, store, phone):
    pretend.will(pause(phone), says("Hello!"))
    asked = question(chat.send("Pause it"))
    assert answer(chat.send("Hi there")) == "Hello!"

    assert store.chat_question() is None
    with pytest.raises(AgentError, match="no longer open"):
        list(chat.reply(asked["id"], True))
    assert "didn't answer" in store.chat_messages()[1]["text"]
    assert "Pause it" in pretend.requests[-1]["messages"][1]["content"]


def test_an_old_question_goes_away(chat, pretend, store, sql, phone):
    pretend.will(pause(phone))
    question(chat.send("Pause it"))
    sql("UPDATE chat_runs SET created_at = now() - interval '8 days'")
    store.wipe_expired_details()

    assert store.chat_question() is None
    assert kept(sql) == ""


def test_if_the_ai_fails_after_a_yes_you_still_hear_that_it_was_done(chat, pretend, store, phone):
    pretend.will(pause(phone), stops("length"))
    asked = question(chat.send("Pause it"))
    told = answer(chat.reply(asked["id"], True))

    assert status(store, phone) == "paused"
    assert told.startswith("Done.")
    assert store.chat_messages()[-1]["text"] == told


# --- what's kept while it waits -----------------------------------------------------


def test_shop_prices_are_not_kept_while_it_waits(chat, pretend, sql, shops, phone):
    # Shopify allows keeping them for 10 minutes, and an answer can take days.
    shops.sells(95_123_00, title="A very particular phone")
    pretend.will(
        uses("search_shops", words="phone", max_price=None, condition="any"), pause(phone), says("OK.")
    )
    asked = question(chat.send("Pause mine if there's a cheaper one"))
    assert "particular" in pretend.tool_results()[0]

    assert "Pause mine" in kept(sql)  # so this does find what's there
    assert "particular" not in kept(sql) and "95,123" not in kept(sql)
    list(chat.reply(asked["id"], True))


@pytest.mark.parametrize("reply", [None, True, False])
def test_nothing_is_kept_once_it_is_over(chat, pretend, sql, phone, reply):
    if reply is None:
        pretend.will(says("Hi."))
        list(chat.send("Hello"))
    else:
        pretend.will(pause(phone), says("OK."))
        asked = question(chat.send("Pause it"))
        list(chat.reply(asked["id"], reply))
    assert kept(sql) == ""


def test_clearing_the_chat_drops_the_question(chat, pretend, store, sql, phone):
    pretend.will(pause(phone))
    question(chat.send("Pause it"))
    store.clear_chat()

    assert store.chat_question() is None
    assert kept(sql) == ""


def test_deleting_a_person_deletes_their_question(chat, pretend, store, sql):
    ann = sql("INSERT INTO people (email, password) VALUES ('ann@example.com', 'x') RETURNING id")[0]["id"]
    watch = store.of(ann).add_watch(described())
    pretend.will(pause(watch))
    question(chat.of(store.of(ann)).send("Pause it"))
    assert kept(sql) != ""

    sql("DELETE FROM people WHERE id = %s", ann)
    assert kept(sql) == ""
