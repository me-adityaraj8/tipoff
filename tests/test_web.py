"""The web API behind the page: three ways to start a watch, and keeping other websites out."""

import asyncio
import gc
import json

import pytest
from conftest import BACK, LEAVE, TICKETS, described, event_page, flight_watch, linked, listing
from fastapi.testclient import TestClient
from pretend_ai import says, stops, uses
from psycopg_pool import PoolTimeout

from tipoff.agent import AI
from tipoff.chat import Chat
from tipoff.deals import DealsNow
from tipoff.models import Decision, Evidence
from tipoff.preview import Preview
from tipoff.rules import RuleJudge
from tipoff.settings import Settings
from tipoff.sources.google import Google
from tipoff.sources.page import read_listing
from tipoff.web import create_app

HOME = "http://127.0.0.1:8321"
LAMP = "https://shop.example/lamp"
POORVIKA = "https://poorvika.example/p/apple-iphone-17-pro-256gb"
CROMA = "https://croma.example/p/apple-iphone-17-pro-256gb"


@pytest.fixture
def settings():
    return Settings(_env_file=None, telegram_token="very-secret-token", telegram_chat_id="42")


@pytest.fixture
def web(ai, store, shops, settings):
    return open_page(ai, store, shops, settings)


def open_page(ai, store, shops, settings, google=None, accounts=None) -> TestClient:
    google = google or shops.google
    chat = Chat(ai, store, shops.catalog, shops.fetcher, google, settings)
    deals_now, preview = DealsNow(store, shops.catalog), Preview(shops.finder(store))
    app = create_app(store, chat, deals_now, preview, shops.fetcher, google, settings, accounts)
    return TestClient(app, base_url=HOME)


def form(**changes):
    fields = {
        "title": "iPhone 17 Pro 256GB",
        "search_words": "iPhone 17 Pro 256GB",
        "link": None,
        "target_price": 100_000,
        "condition": "new",
        "details": [],
        "avoid": [],
        "sellers": "any",
        "wants": "",
        "channels": ["browser"],
        "check_every_hours": None,
    }
    return fields | changes


def state(web) -> dict:
    return web.get("/api/state").json()


async def leave_after_the_first_step(app, text: str) -> None:
    """Do what a browser does when you reload the page while the answer is still coming."""
    body = json.dumps({"text": text}).encode()
    asked, seen = False, asyncio.Event()

    async def receive():
        nonlocal asked
        if not asked:
            asked = True
            return {"type": "http.request", "body": body, "more_body": False}
        await seen.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message.get("body"):
            seen.set()
            await asyncio.sleep(0.2)  # by now the server has noticed

    headers = [(b"host", b"127.0.0.1:8321"), (b"content-type", b"application/json")]
    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "http_version": "1.1", "method": "POST"}
    scope |= {"scheme": "http", "path": "/api/chat", "raw_path": b"/api/chat", "query_string": b""}
    await app(scope | {"root_path": "", "headers": headers}, receive, send)


# --- starting a watch -----------------------------------------------------------


def test_the_form_starts_a_watch(web):
    assert web.post("/api/watches", json=form()).status_code == 200

    [watch] = state(web)["watches"]
    assert (watch["title"], watch["target_price"], watch["status"]) == (
        "iPhone 17 Pro 256GB",
        100_000_00,
        "active",
    )


def test_a_sentence_is_understood_while_you_type(web):
    text = "iPhone 17 256GB black under ₹75,000, not pro"
    wish = web.post("/api/understand", json={"text": text}).json()

    assert (wish["kind"], wish["product"], wish["title"]) == (
        "shopping",
        "iPhone 17",
        "iPhone 17 256 GB Black",
    )
    assert wish["details"] == [{"name": "Storage", "value": "256 GB"}, {"name": "Colour", "value": "Black"}]
    assert (wish["target_price"], wish["avoid"], wish["condition"]) == (75_000_00, ["pro"], "new")
    assert {text[mark["start"] : mark["end"]] for mark in wish["marks"]} >= {"iPhone 17", "256GB", "black"}

    trip = web.post("/api/understand", json={"text": "flights from delhi to goa on 2030-02-14"}).json()
    assert (trip["kind"], trip["origin"], trip["starts_on"]) == ("flight", "Delhi", "2030-02-14")


def test_exact_criteria_reach_the_watch_and_can_be_changed(web):
    storage = {"name": "Storage", "value": "256 GB"}
    wanted = form(search_words="iPhone 17", details=[storage], avoid=["pro"], sellers="known")
    number = web.post("/api/watches", json=wanted).json()["id"]
    [watch] = state(web)["watches"]
    assert (watch["query"], watch["details"], watch["avoid"], watch["sellers"]) == (
        "iPhone 17", [storage], ["pro"], "known",
    )  # fmt: skip

    web.patch(f"/api/watches/{number}", json={"avoid": [], "sellers": "any"})
    [watch] = state(web)["watches"]
    assert (watch["details"], watch["avoid"], watch["sellers"]) == ([storage], [], "any")


def test_a_pasted_link_shows_what_it_found_before_you_start(web, shops):
    shops.page_shows(LAMP, 2_499_00)
    found = web.post("/api/links/read", json={"link": LAMP}).json()
    assert (found["title"], found["price"], found["available"]) == ("Desk lamp", 2_499_00, True)
    assert found["picture"] == "https://shop.example/lamp.jpg"

    web.post("/api/watches", json=form(title="Desk lamp", search_words=None, link=LAMP, target_price=None))
    assert state(web)["watches"][0]["url"] == LAMP


@pytest.mark.parametrize(
    ("path", "body", "status", "explanation"),
    [
        ("/api/watches", form(target_price=None), 400, "Set a price to wait for"),
        ("/api/watches", form(target_price="cheap"), 422, "target price"),
        ("/api/watches", form(channels=["email"]), 400, "email isn't set up"),
        ("/api/links/read", {"link": "https://shop.example/gone"}, 400, "doesn't exist"),
        ("/api/links/read", {"link": "file:///etc/passwd"}, 400, "http"),
    ],
)
def test_mistakes_are_explained_in_plain_words(web, path, body, status, explanation):
    response = web.post(path, json=body)

    assert response.status_code == status
    assert explanation in response.json()["error"]
    assert "pydantic" not in response.text


# --- managing watches -----------------------------------------------------------


def test_a_watch_can_be_paused_and_given_a_new_price(web, store):
    watch = store.add_watch(described(wants="Any colour"))
    assert web.patch(f"/api/watches/{watch.id}", json={"status": "paused", "target_price": 90_000}).is_success

    watch = store.get_watch(watch.id)
    assert (watch.status, watch.target_price, watch.wants) == ("paused", 90_000_00, "Any colour")


def test_changing_a_watch_that_does_not_exist(web):
    assert web.patch("/api/watches/999", json={"status": "paused"}).status_code == 404
    assert web.get("/api/watches/999").status_code == 404
    assert web.post("/api/watches/999/check").status_code == 404


def test_check_now_makes_it_due(web, store):
    watch = store.add_watch(described())
    store.finish_check(store.take_next_check(), [])
    assert store.take_next_check() is None
    web.post(f"/api/watches/{watch.id}/check")

    assert store.take_next_check().id == watch.id


def test_a_watch_shows_what_it_saw_and_why_it_stayed_quiet(web, store):
    watch = store.add_watch(linked())
    seen = listing(price=1_900_00, source="page")
    store.finish_check(
        store.take_next_check(), [Decision(seen, False, "It's refurbished.", "rules")], seen=seen
    )

    summary = state(web)["watches"][0]
    assert summary["last_decision"]["reason"] == "It's refurbished."
    assert summary["last_price"]["price"] == 1_900_00
    details = web.get(f"/api/watches/{watch.id}").json()
    assert [d["reason"] for d in details["decisions"]] == ["It's refurbished."]
    assert [p["price"] for p in details["prices"]] == [1_900_00]


def test_a_first_look_shows_prices_while_you_decide(web, shops, store):
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 256GB", 119_900)
    body = form(target_price=None)  # not decided yet
    lines = [json.loads(line) for line in web.post("/api/look", json=body).text.splitlines()]

    assert lines[0]["steps"][0]["state"] == "doing"
    [offer] = lines[-1]["offers"]
    assert (offer["shop"], offer["price"]) == ("Poorvika", 119_900_00)
    assert store.list_watches() == []


def test_a_first_look_at_nonsense_is_explained(web):
    answer = web.post("/api/look", json=form(search_words="", target_price=None))

    assert answer.status_code == 400
    assert answer.json()["error"]


def test_a_watch_shows_every_shop_and_what_was_done(web, store, shops):
    shops.big_shop_sells(store, POORVIKA, "Apple iPhone 17 Pro 256GB", 119_900)
    shops.big_shop_sells(store, CROMA, "Apple iPhone 17 Pro 256GB", 121_900)
    watch = web.post("/api/watches", json=form()).json()["id"]
    shops.checker(store, RuleJudge()).run_next()

    [overview] = state(web)["watches"]
    assert [(shop["shop"], shop["price"]) for shop in overview["shops"]] == [
        ("Poorvika", 119_900_00),
        ("Croma", 121_900_00),
    ]
    details = web.get(f"/api/watches/{watch}").json()
    assert [page["prices"][0]["price"] for page in details["pages"]] == [119_900_00, 121_900_00]
    assert details["runs"][0]["outcome"] == "Nothing new"
    assert details["usual"] == details["lowest"] == 119_900_00


def test_what_was_turned_down_can_be_seen_with_its_evidence(web, store):
    watch = store.add_watch(described())
    fake = Evidence("seller", "no", "Its web address is only 9 months old.")
    turned_down = Decision(listing(), False, fake.says, "rules", evidence=(fake,))
    good = Decision(listing(id="b", url="https://b.example/x"), True, "A real one.", "rules")
    store.finish_check(store.take_next_check(), [turned_down, good])

    [row] = web.get("/api/turned-down").json()
    assert (row["watch_id"], row["watch_title"], row["reason"]) == (watch.id, watch.title, fake.says)
    assert row["evidence"] == [{"about": "seller", "verdict": "no", "says": fake.says}]


def test_an_offer_that_was_accepted_later_isnt_listed_as_turned_down(web, store, sql):
    store.add_watch(described())
    for good, price in ((False, 95_000_00), (True, 80_000_00)):
        sql("UPDATE watches SET next_check_at = now()")
        store.finish_check(store.take_next_check(), [Decision(listing(price=price), good, "So.", "rules")])

    assert web.get("/api/turned-down").json() == []


def test_the_activity_of_all_watches_is_listed(web, store, shops):
    shops.sells(95_000_00)
    store.add_watch(described())
    shops.checker(store, RuleJudge()).run_next()

    [run] = web.get("/api/activity").json()
    assert run["watch_title"] == "iPhone 17 Pro 256GB"
    assert run["steps"][0]["who"]


def test_alerts_stay_new_until_you_have_seen_them(web, store):
    store.add_watch(described())
    store.finish_check(store.take_next_check(), [Decision(listing(), True, "A real one.", "test")])
    [alert] = state(web)["alerts"]
    assert alert["read_at"] is None
    assert alert["items"][0]["reason"] == "A real one."

    web.post("/api/alerts/read")
    assert state(web)["alerts"][0]["read_at"] is not None


def test_a_deal_is_priced_again_when_you_open_the_page(web, store, shops, sql):
    store.add_watch(described())
    store.finish_check(store.take_next_check(), [Decision(listing(), True, "A real one.", "test")])
    sql("UPDATE decisions SET price = NULL")  # as it is after ten minutes
    shops.sells(93_500_00)

    [alert] = state(web)["alerts"]
    deal = alert["items"][0]["id"]
    assert web.get("/api/deals/now").json()[str(deal)]["price"] == 93_500_00

    shops.down = True
    store.add_watch(described(query="Kindle"))
    store.finish_check(store.take_next_check(), [Decision(listing(id="k", url=LAMP), True, "Good.", "test")])
    assert set(web.get("/api/deals/now").json()) == {str(deal)}  # nothing is known about the Kindle


def test_the_page_can_tell_when_checks_are_late(web, store, sql):
    store.add_watch(described())
    assert state(web)["minutes_late"] < 1

    sql("UPDATE watches SET next_check_at = now() - interval '20 minutes'")
    assert 19 < state(web)["minutes_late"] < 21


# --- the chat -------------------------------------------------------------------


def chat_lines(web, text):
    response = web.post("/api/chat", json={"text": text})
    return [json.loads(line) for line in response.text.splitlines()]


def test_the_chat_shows_its_steps_and_then_the_answer(web, pretend):
    pretend.will(uses("search_shops", words="lamp", max_price=None, condition="any"), says("Found none."))

    assert chat_lines(web, "Any lamps?") == [
        {"step": "Searching shops for “lamp”"},
        {"answer": "Found none."},
    ]
    assert [m["text"] for m in web.get("/api/chat").json()] == ["Any lamps?", "Found none."]


def test_the_page_can_ask_first_and_send_the_answer(web, pretend, store):
    watch = store.add_watch(described())
    pretend.will(uses("pause_or_stop", watches=[watch.id], to="paused"), says("Paused."))
    asked = chat_lines(web, "Pause it")[-1]["ask"]
    waiting = web.get("/api/chat/question").json()  # after reloading the page
    assert (waiting["id"], waiting["questions"]) == (asked["id"], asked["questions"])

    response = web.post("/api/chat/answer", json={"id": asked["id"], "yes": True})
    assert json.loads(response.text.splitlines()[-1]) == {"answer": "Paused."}
    assert store.get_watch(watch.id).status == "paused"
    assert web.get("/api/chat/question").json() is None


def test_a_chat_problem_is_shown_as_a_message(web, pretend):
    pretend.will(stops("content_filter"))

    [line] = chat_lines(web, "Something odd")
    assert "declined" in line["error"]


def test_the_chat_can_be_cleared(web, pretend):
    pretend.will(says("Hi."))
    chat_lines(web, "hello")
    web.delete("/api/chat")

    assert web.get("/api/chat").json() == []


def test_reloading_the_page_in_the_middle_does_not_block_the_chat(web, pretend):
    pretend.will(uses("search_shops", words="lamp", max_price=None, condition="any"), says("Done."))

    async def reload_and_ask_again():
        await leave_after_the_first_step(web.app, "Any lamps?")
        return await asyncio.to_thread(web.post, "/api/chat", json={"text": "hi"})

    gc.disable()  # Python's clean-up would unblock it too, but only at some later moment
    try:
        assert "still working" not in asyncio.run(reload_and_ask_again()).text
    finally:
        gc.enable()


@pytest.mark.parametrize("text", ["", "   ", "x" * 5000], ids=["empty", "spaces", "far too long"])
def test_messages_that_make_no_sense_are_refused(web, pretend, text):
    assert web.post("/api/chat", json={"text": text}).status_code == 422
    assert pretend.requests == []


def test_without_a_key_the_page_knows_and_the_chat_explains(store, shops, settings):
    web = open_page(AI(None, store, "openai/gpt-oss-120b", 100), store, shops, settings)

    assert state(web)["ai"]["on"] is False
    assert "no AI key" in chat_lines(web, "hello")[0]["error"]


def test_if_the_database_stops_the_page_says_how_to_start_it(web, store, monkeypatch, caplog):
    def gone():
        raise PoolTimeout("couldn't get a connection after 5.00 sec")

    monkeypatch.setattr(store, "overview", gone)
    response = web.get("/api/state")

    assert response.status_code == 503
    assert "docker compose up" in response.json()["error"]
    assert not caplog.records  # the page asks every few seconds, and the background work already said it


def test_the_page_shows_how_much_of_the_free_ai_is_used(web, store):
    store.record_ai_run("chat", "openai/gpt-oss-120b", 1000, 200)

    ai = state(web)["ai"]
    assert (ai["on"], ai["used"], ai["limit"]) == (True, 1200, 100_000)


# --- keeping other websites out -------------------------------------------------


def test_other_websites_cannot_control_it(web, store):
    watch = store.add_watch(described())
    for origin in ("https://evil.example", "http://127.0.0.1:9999", "null"):
        response = web.patch(
            f"/api/watches/{watch.id}", json={"status": "stopped"}, headers={"origin": origin}
        )
        assert response.status_code == 403
    assert store.get_watch(watch.id).status == "active"

    own = web.patch(f"/api/watches/{watch.id}", json={"status": "paused"}, headers={"origin": HOME})
    assert own.is_success


def test_a_web_address_pointed_at_this_computer_is_refused(web):
    # "DNS rebinding": evil.example can be made to resolve to 127.0.0.1, so check the name too.
    assert web.get("/api/state", headers={"host": "evil.example"}).status_code == 400


def test_the_page_can_only_run_its_own_scripts(web):
    response = web.get("/")

    assert response.status_code == 200
    allowed = response.headers["content-security-policy"].split("; ")
    assert "script-src 'self'" in allowed
    assert f"img-src https: {HOME} http://localhost:8321" in allowed  # photos in the shops' own pages
    assert response.headers["x-content-type-options"] == "nosniff"


def test_secrets_never_reach_the_page(web):
    assert "very-secret" not in web.get("/api/state").text


# --- the practice shop ----------------------------------------------------------


def test_the_practice_shop_can_be_read_like_a_real_one(web):
    page = f"{HOME}/practice/lamp"
    before = read_listing(web.get("/practice/lamp").text, page)
    assert (before.currency, before.available, before.condition) == ("INR", True, "new")

    changes = {"price": 999, "available": False, "condition": "used", "description": "One careful owner"}
    assert web.put("/practice/lamp", json=changes).is_success
    after = read_listing(web.get("/practice/lamp").text, page)
    assert (after.price, after.available, after.condition) == (999_00, False, "used")
    assert after.description == "One careful owner"


def test_text_typed_into_the_practice_shop_cannot_become_code(web):
    trick = "</script><script>alert(1)</script><img src=x onerror=alert(1)>"
    changes = {"price": 999, "available": True, "condition": "new", "description": trick}
    web.put("/practice/lamp", json=changes)
    html = web.get("/practice/lamp").text

    assert "<script>alert" not in html
    assert "<img src=x" not in html


# --- flights, hotels and events ---------------------------------------------------


def trip_form(kind="flight", **changes):
    fields = {
        "kind": kind, "words": "", "origin": "Delhi", "place": "Goa", "starts_on": str(LEAVE), "ends_on": "",
        "people": 1, "nonstop": False, "target_price": 6000, "wants": "", "channels": ["browser"],
        "check_every_hours": None,
    }  # fmt: skip
    return fields | changes


def test_a_trip_can_be_started_from_the_form(web):
    assert web.post("/api/trips", json=trip_form()).is_success

    [watch] = state(web)["watches"]
    assert (watch["kind"], watch["title"], watch["starts_on"]) == ("flight", "Delhi to Goa", str(LEAVE))
    assert state(web)["trips"] is True


def test_the_page_knows_when_the_search_key_is_missing(ai, store, shops, settings):
    google = Google(None, "IN", "INR", shops.fetcher)
    web = open_page(ai, store, shops, settings, google)

    assert state(web)["trips"] is False
    response = web.post("/api/trips", json=trip_form())
    assert response.status_code == 400
    assert "TIPOFF_SERPAPI_KEY" in response.json()["error"]


def test_a_flight_link_fills_in_the_form(web):
    link = "https://www.skyscanner.co.in/transport/flights/del/goi/270214/?adultsv2=2"
    found = web.post("/api/links/read", json={"link": link}).json()

    assert (found["trip"]["origin"], found["trip"]["place"], found["trip"]["people"]) == ("Delhi", "Goa", 2)


def test_an_event_link_shows_its_day(web, shops):
    shops.pages[TICKETS] = event_page()
    found = web.post("/api/links/read", json={"link": TICKETS}).json()

    assert (found["kind"], found["starts_on"], found["price"]) == ("event", str(LEAVE), 2_999_00)


def test_the_day_of_a_trip_can_be_changed(web, store):
    watch = store.add_watch(flight_watch())
    assert web.patch(f"/api/watches/{watch.id}", json={"starts_on": str(BACK)}).is_success

    assert store.get_watch(watch.id).starts_on == BACK


def test_a_travel_link_that_says_nothing_is_explained(web):
    response = web.post("/api/links/read", json={"link": "https://www.makemytrip.com/hotels/goa"})

    assert "cities and the days" in response.json()["error"]
