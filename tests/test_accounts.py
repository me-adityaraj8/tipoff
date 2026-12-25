"""Accounts: signing up by email, and never seeing what belongs to someone else."""

import re

import pytest
from conftest import described, linked, listing
from fastapi.testclient import TestClient
from test_web import form, open_page

from tipoff import accounts as accounts_module
from tipoff.accounts import Accounts
from tipoff.alerts import Email, Sender, SendError
from tipoff.models import Decision, NoSuchWatch, Problem
from tipoff.settings import Settings

ADDRESS = "https://tipoff.example"
PASSWORD = "correct horse battery"


class Mailbox:
    """Keeps what was sent instead of sending it. Set `problem` to make it fail."""

    def __init__(self):
        self.sent: list[dict] = []
        self.problem = None

    def __call__(self, to, subject, text, message_id=None):
        if self.problem:
            raise self.problem
        self.sent.append({"to": to, "subject": subject, "text": text})

    @property
    def token(self) -> str:
        return re.search(rf"{ADDRESS}/password#(\S+)", self.sent[-1]["text"])[1]


@pytest.fixture
def mailbox():
    return Mailbox()


@pytest.fixture
def settings():
    return Settings(
        _env_file=None, address=ADDRESS, accounts=True, brevo_key="a-key", email_from="hi@tipoff.example",
        telegram_token="t", telegram_chat_id="1",
    )  # fmt: skip


@pytest.fixture
def accounts(store, mailbox):
    return Accounts(store, mailbox, ADDRESS, owner="Owner@example.com", most_people=3)


@pytest.fixture
def visit(claude, store, shops, settings, accounts):
    """A new browser each time, all on the same site."""
    app = open_page(claude, store, shops, settings, accounts=accounts).app
    return lambda: TestClient(app, base_url=ADDRESS, headers={"origin": ADDRESS})


@pytest.fixture
def join(visit, mailbox):
    def sign_up(email: str) -> TestClient:
        browser = visit()
        assert browser.post("/api/join", json={"email": email}).status_code == 200
        answer = browser.post("/api/password", json={"token": mailbox.token, "password": PASSWORD})
        assert answer.status_code == 200, answer.text
        return browser

    return sign_up


def deal(**changes) -> Decision:
    return Decision(listing(**changes), good=True, reason="New.", judged_by="test")


def seen_by(browser) -> dict:
    return browser.get("/api/state").json()


# --- nobody sees what belongs to someone else -----------------------------------


@pytest.fixture
def two(store, join):
    """Asha has a watch with a deal, a rejected offer and a chat. Ben has just signed up."""
    asha, ben = join("asha@example.com"), join("ben@example.com")
    watch = asha.post("/api/watches", json=form()).json()["id"]
    bad = Decision(listing(id="2", title="A case"), good=False, reason="Only a case.", judged_by="test")
    taken = store.take_next_check()
    store.finish_check(taken, [deal(), bad], run=store.start_run(taken), outcome="1 new deal")
    [person] = [row for row in people(store) if row["email"] == "asha@example.com"]
    store.of(person["id"]).save_chat_turn("Hello", "Hi Asha", [])
    return asha, ben, watch


def people(store) -> list[dict]:
    with store.pool.connection() as conn:
        return conn.execute("SELECT id, email FROM people ORDER BY id").fetchall()


def test_you_only_see_your_own_things(two):
    asha, ben, watch = two
    assert [one["id"] for one in seen_by(asha)["watches"]] == [watch]
    assert len(seen_by(asha)["alerts"]) == 1
    for path in ("/api/turned-down", "/api/activity", "/api/chat", "/api/deals/now"):
        assert asha.get(path).json(), path
        assert not ben.get(path).json(), path
    assert seen_by(ben)["watches"] == seen_by(ben)["alerts"] == []


def test_guessing_the_number_of_someone_elses_watch_does_not_help(two):
    asha, ben, watch = two
    for answer in (
        ben.get(f"/api/watches/{watch}"),
        ben.patch(f"/api/watches/{watch}", json={"status": "stopped"}),
        ben.post(f"/api/watches/{watch}/check"),
    ):
        assert (answer.status_code, answer.json()) == (404, {"error": f"There's no watch number {watch}."})
    assert seen_by(asha)["watches"][0]["status"] == "active"


def test_what_one_person_clears_stays_for_the_other(two):
    asha, ben, _ = two
    ben.post("/api/alerts/read")
    ben.delete("/api/chat")
    assert seen_by(asha)["alerts"][0]["read_at"] is None
    assert len(asha.get("/api/chat").json()) == 2


def test_two_people_can_watch_the_same_thing(two):
    asha, ben, watch = two
    other = ben.post("/api/watches", json=form(target_price=50_000)).json()["id"]
    assert other != watch
    assert seen_by(asha)["watches"][0]["target_price"] == 100_000_00


def test_the_chat_agent_only_reaches_your_own_watches(store, shops, claude, settings, two):
    from tipoff.chat import Chat

    _, _, watch = two
    ben = people(store)[1]["id"]
    chat = Chat(claude, store, shops.catalog, shops.fetcher, shops.google, settings).of(store.of(ben))
    assert "iPhone" not in chat._opening([], "hello")
    with pytest.raises(NoSuchWatch):
        chat._explanation(watch)


def test_every_way_in_needs_you_to_sign_in(visit):
    browser = visit()
    # Every address the app answers, so that a new one can't be forgotten here.
    open_to_all = {
        "/", "/login", "/join", "/forgot", "/password", "/privacy",
        "/api/login", "/api/join", "/api/password", "/static",
    }  # fmt: skip
    routes = [
        (method, route.path)
        for route in browser.app.routes
        for method in getattr(route, "methods", None) or ()
    ]
    assert len(routes) > 20
    for method, path in routes:
        if path not in open_to_all:
            answer = browser.request(method, path.replace("{watch_id}", "1"))
            assert answer.status_code == 401, (method, path)


# --- signing up and in ------------------------------------------------------------


def test_signing_up_takes_a_link_from_your_own_mailbox(visit, mailbox):
    browser = visit()
    answer = browser.post("/api/join", json={"email": " Asha@Example.com "})
    assert (answer.status_code, answer.json()) == (200, {})
    assert mailbox.sent[-1]["to"] == "asha@example.com"
    assert mailbox.token not in answer.text
    assert browser.get("/api/state").status_code == 401

    answer = browser.post("/api/password", json={"token": mailbox.token, "password": PASSWORD})
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    state = seen_by(browser)
    assert state["account"] == {"email": "asha@example.com"}
    assert state["channels"] == ["browser", "email"]  # Telegram is the owner's own chat
    assert "page.js" in browser.get("/").text


def test_you_can_sign_in_again_and_out(visit, join):
    join("asha@example.com")
    browser = visit()
    wrong = browser.post("/api/login", json={"email": "asha@example.com", "password": "not this one"})
    assert (wrong.status_code, wrong.json()) == (403, {"error": "That email and password don't match."})
    assert (
        browser.post("/api/login", json={"email": "ASHA@example.com", "password": PASSWORD}).status_code
        == 200
    )
    cookie = browser.cookies["tipoff"]
    assert browser.get("/login", follow_redirects=False).headers["location"] == "/"

    browser.delete("/api/login")
    old = visit().get("/api/state", headers={"cookie": f"tipoff={cookie}"})
    assert old.status_code == 401  # it's over on the server too, not only in this browser


def test_nobody_can_find_out_who_has_an_account(visit, join):
    join("asha@example.com")
    browser = visit()
    known, unknown = (
        browser.post("/api/login", json={"email": email, "password": "not this one"})
        for email in ("asha@example.com", "nobody@example.com")
    )
    assert (known.status_code, known.text) == (unknown.status_code, unknown.text)
    known, unknown = (
        browser.post("/api/join", json={"email": email}) for email in ("asha@example.com", "new@example.com")
    )
    assert (known.status_code, known.text) == (unknown.status_code, unknown.text)


def test_a_link_works_once_and_for_an_hour(visit, mailbox, sql):
    browser = visit()

    def choose(token):
        return browser.post("/api/password", json={"token": token, "password": PASSWORD})

    browser.post("/api/join", json={"email": "asha@example.com"})
    first = mailbox.token
    assert choose(first).status_code == 200
    assert choose(first).status_code == 400
    assert "doesn't work any more" in choose("made-up").json()["error"]

    browser.post("/api/join", json={"email": "asha@example.com"})
    sql("UPDATE mail_links SET created_at = created_at - interval '61 minutes'")
    assert choose(mailbox.token).status_code == 400


def test_a_short_password_does_not_use_up_the_link(visit, mailbox):
    browser = visit()
    browser.post("/api/join", json={"email": "asha@example.com"})
    short = browser.post("/api/password", json={"token": mailbox.token, "password": "short"})
    assert short.status_code == 400 and "10 characters" in short.json()["error"]
    good = browser.post("/api/password", json={"token": mailbox.token, "password": PASSWORD})
    assert good.status_code == 200


def test_a_new_password_signs_every_browser_out(visit, join, mailbox):
    before = join("asha@example.com")
    browser = visit()
    browser.post("/api/join", json={"email": "asha@example.com"})
    assert "new" in mailbox.sent[-1]["subject"]
    browser.post("/api/password", json={"token": mailbox.token, "password": "another long one"})
    assert before.get("/api/state").status_code == 401
    assert browser.get("/api/state").status_code == 200
    assert (
        visit().post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code
        == 403
    )


def test_the_database_holds_no_password_link_or_cookie(join, mailbox, sql):
    browser = join("asha@example.com")
    stored = str([sql(f"SELECT * FROM {table}") for table in ("people", "sessions", "mail_links")])
    for secret in (PASSWORD, mailbox.token, browser.cookies["tipoff"]):
        assert secret not in stored


def test_you_stay_signed_in_for_thirty_days(join, sql):
    browser = join("asha@example.com")
    sql("UPDATE sessions SET created_at = created_at - interval '29 days'")
    assert browser.get("/api/state").status_code == 200
    sql("UPDATE sessions SET created_at = created_at - interval '2 days'")
    assert browser.get("/api/state").status_code == 401


@pytest.mark.parametrize(
    "email", ["", "asha", "a@b", "a b@example.com", "a@example.com\nBcc: b@example.com", "a@x.com,b@x.com"]
)
def test_only_an_email_address_will_do(visit, mailbox, email):
    answer = visit().post("/api/join", json={"email": email})
    assert answer.status_code == 400 and "email address" in answer.json()["error"]
    assert mailbox.sent == []


# --- what strangers could try ------------------------------------------------------


def test_guessing_a_password_is_slow_and_only_for_that_account(visit, join, monkeypatch):
    join("asha@example.com"), join("ben@example.com")
    now = [1_000.0]
    monkeypatch.setattr(accounts_module, "now", lambda: now[0])
    browser = visit()

    def sign_in(email, password):
        return browser.post("/api/login", json={"email": email, "password": password}).status_code

    assert [sign_in("asha@example.com", "a wrong one") for _ in range(11)] == [403] * 10 + [429]
    assert sign_in("asha@example.com", PASSWORD) == 429
    assert sign_in("ben@example.com", PASSWORD) == 200
    now[0] += 15 * 60 + 1
    assert sign_in("asha@example.com", PASSWORD) == 200


def test_nobody_can_flood_a_mailbox(visit, mailbox, sql):
    browser = visit()
    answers = [browser.post("/api/join", json={"email": "asha@example.com"}).status_code for _ in range(4)]
    assert answers == [200, 200, 200, 429]
    assert len(mailbox.sent) == 3
    sql("UPDATE mail_links SET created_at = created_at - interval '61 minutes'")
    assert browser.post("/api/join", json={"email": "asha@example.com"}).status_code == 200


def test_sign_ups_leave_enough_emails_for_alerts(visit, mailbox, monkeypatch):
    monkeypatch.setattr(accounts_module, "LINKS_A_DAY", 2)
    browser = visit()
    answers = [browser.post("/api/join", json={"email": f"{n}@example.com"}).status_code for n in range(3)]
    assert answers == [200, 200, 429]


def test_an_email_that_failed_does_not_count(visit, mailbox):
    browser = visit()
    mailbox.problem = SendError("The email service is down.")
    for _ in range(4):
        answer = browser.post("/api/join", json={"email": "asha@example.com"})
        assert (answer.status_code, answer.json()) == (400, {"error": "The email service is down."})
    mailbox.problem = None
    assert browser.post("/api/join", json={"email": "asha@example.com"}).status_code == 200


def test_it_stops_growing_when_it_is_full(visit, join, mailbox):
    for name in ("a", "b", "c"):
        join(f"{name}@example.com")
    browser = visit()
    assert browser.post("/api/join", json={"email": "d@example.com"}).json() == {}
    assert "full" in mailbox.sent[-1]["subject"] and "/password#" not in mailbox.sent[-1]["text"]
    browser.post("/api/join", json={"email": "a@example.com"})  # who's already in still gets a link
    assert mailbox.token


def test_each_person_has_ten_watches(visit, join, monkeypatch):
    browser = join("asha@example.com")
    monkeypatch.setattr("tipoff.web.SEARCHES_A_MINUTE", 100)
    answers = [
        browser.post("/api/watches", json=form(search_words=f"item {n}", title=f"Item {n}"))
        for n in range(11)
    ]
    assert [one.status_code for one in answers] == [200] * 10 + [400]
    assert "10 watches" in answers[-1].json()["error"]
    other = join("ben@example.com")
    assert other.post("/api/watches", json=form()).status_code == 200


def test_searching_has_a_speed_limit_for_each_person(join):
    asha, ben = join("asha@example.com"), join("ben@example.com")
    link = {"link": "https://shop.example/nothing"}
    answers = [asha.post("/api/links/read", json=link).status_code for _ in range(21)]
    assert answers == [400] * 20 + [429]
    assert ben.post("/api/links/read", json=link).status_code == 400
    assert asha.get("/api/state").status_code == 200


def test_strangers_cannot_write_on_the_practice_page(join):
    browser = join("asha@example.com")
    assert browser.get("/practice/lamp").status_code == 404
    assert browser.put("/practice/lamp", json={}).status_code == 404


# --- leaving, and what was there before ----------------------------------------------


def test_deleting_your_account_removes_everything(two, sql, visit):
    asha, ben, _ = two
    ben.post("/api/watches", json=form())
    wrong = asha.request("DELETE", "/api/account", json={"password": "not this one"})
    assert wrong.status_code == 403
    assert asha.request("DELETE", "/api/account", json={"password": PASSWORD}).status_code == 200
    assert asha.get("/api/state").status_code == 401
    assert [row["email"] for row in sql("SELECT email FROM people")] == ["ben@example.com"]
    assert len(sql("SELECT id FROM watches")) == 1
    for table in ("chat_messages", "alerts", "decisions", "runs"):
        assert sql(f"SELECT * FROM {table}") == [], table
    assert "asha" not in str(sql("SELECT * FROM mail_links"))
    assert ben.get("/api/state").status_code == 200


def test_a_check_that_was_running_does_not_mind(two, store):
    asha, _, watch = two
    asha.post(f"/api/watches/{watch}/check")
    taken = store.take_next_check()
    asha.request("DELETE", "/api/account", json={"password": PASSWORD})
    assert store.finish_check(taken, [deal(id="3")]) is False


def test_the_owner_keeps_what_was_there_before(store, join):
    old = store.add_watch(described(channels=["browser", "telegram"]))
    store.save_chat_turn("Hello", "Hi", [])
    stranger = join("asha@example.com")
    assert seen_by(stranger)["watches"] == []

    owner = join("owner@example.com")
    [watch] = seen_by(owner)["watches"]
    assert (watch["id"], watch["channels"]) == (old.id, ["browser"])
    assert len(owner.get("/api/chat").json()) == 2


# --- alerts ----------------------------------------------------------------------------


def test_each_alert_goes_to_the_person_who_asked(store, join, mailbox):
    for name, words in (("asha", "iPhone 17 Pro"), ("ben", "Desk lamp")):
        wanted = form(search_words=words, title=words, channels=["browser", "email"])
        join(f"{name}@example.com").post("/api/watches", json=wanted)
    mailbox.sent.clear()
    while watch := store.take_next_check():
        store.finish_check(watch, [deal()])
    sender = Sender(store, {"email": Email(mailbox, home=ADDRESS)})
    while sender.run_next():
        pass
    assert {mail["to"]: mail["subject"].split(" for ")[0] for mail in mailbox.sent} == {
        "asha@example.com": "iPhone 17 Pro",
        "ben@example.com": "Desk lamp",
    }
    assert f"{ADDRESS}/#watch/" in mailbox.sent[0]["text"]  # where to stop these emails


def test_someone_elses_alert_never_reaches_the_owners_telegram(store, join, sql):
    join("asha@example.com").post("/api/watches", json=form())
    sql("UPDATE watches SET channels = '{telegram}'")
    store.finish_check(store.take_next_check(), [deal()])
    sent = []
    Sender(store, {"telegram": sent.append}).run_next()
    assert sent == []
    refused = join("ben@example.com").post("/api/watches", json=form(channels=["telegram"]))
    assert refused.status_code == 400


# --- the pages ---------------------------------------------------------------------------


def test_the_landing_page_invites_people_only_when_they_can_join(visit, claude, store, shops):
    browser = visit()
    assert "data-accounts" in browser.get("/").text.split(">")[1]
    for path in ("/login", "/join", "/forgot", "/password", "/privacy"):
        assert browser.get(path).status_code == 200, path
        assert "belongs to one person" not in browser.get(path).text

    private = Settings(_env_file=None, address=ADDRESS, password=PASSWORD)
    other = TestClient(open_page(claude, store, shops, private).app, base_url=ADDRESS)
    assert "data-accounts" not in other.get("/").text.split(">")[1]
    assert other.get("/join").status_code == 401
    assert other.post("/api/join", json={"email": "a@example.com"}).status_code == 401


def test_without_accounts_everything_is_as_before(store):
    watch = store.add_watch(linked())
    assert store.list_watches() == [watch]
    assert store.of(None).get_watch(watch.id) == watch


def test_accounts_need_a_way_to_send_email(monkeypatch, tmp_path):
    from tipoff.settings import read_settings

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIPOFF_ACCOUNTS", "true")
    monkeypatch.setenv("TIPOFF_ADDRESS", ADDRESS)
    with pytest.raises(Problem, match="TIPOFF_BREVO_KEY"):
        read_settings()
    monkeypatch.setenv("TIPOFF_BREVO_KEY", "a-key")
    monkeypatch.setenv("TIPOFF_EMAIL_FROM", "hi@tipoff.example")
    assert read_settings().accounts  # and no TIPOFF_PASSWORD


def test_deleting_with_the_wrong_password_only_talks_about_the_password(two):
    asha, *_ = two
    refused = asha.request("DELETE", "/api/account", json={"password": "not her password"})
    assert (refused.status_code, refused.json()["error"]) == (403, "That isn't your password.")
    assert asha.get("/api/state").status_code == 200
