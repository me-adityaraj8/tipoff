"""Sending alerts: each channel once, retried by itself, and never showing a secret."""

import json
import logging
import smtplib
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest
from conftest import PATIENCE, described, event_watch, flight_watch, hotel_watch, linked, listing

from tipoff.alerts import Email, Sender, SendError, Telegram, write_message
from tipoff.mail import Smtp
from tipoff.models import Decision

TOKEN = "123456:very-secret-token"


def good(**changes):
    return Decision(listing(**changes), good=True, reason="New, from a known shop.", judged_by="test")


@pytest.fixture
def alert(store):
    """Find a deal, so there's an alert waiting to be sent."""

    def create(*decisions, channels=("browser", "telegram", "email"), **changes):
        store.add_watch(described(channels=list(channels), **changes))
        store.finish_check(store.take_next_check(), list(decisions) or [good()])
        return store.recent_alerts()[0]

    return create


class Channel:
    """Remembers what it sent. Set `problem` to make it fail."""

    def __init__(self):
        self.sent = []
        self.problem = None

    def __call__(self, alert):
        if self.problem:
            raise self.problem
        self.sent.append(alert["id"])


def deliveries(store):
    return {d["channel"]: d for d in store.recent_alerts()[0]["deliveries"]}


# --- each channel once ----------------------------------------------------------


def test_an_alert_goes_to_each_chosen_channel_once(store, alert):
    alert()
    telegram, email = Channel(), Channel()
    sender = Sender(store, {"telegram": telegram, "email": email})
    while sender.run_next():
        pass

    assert (len(telegram.sent), len(email.sent)) == (1, 1)
    assert {name: d["status"] for name, d in deliveries(store).items()} == {
        "telegram": "sent",
        "email": "sent",
    }


def test_one_broken_channel_does_not_hold_up_or_repeat_the_other(store, alert, sql):
    alert()
    telegram, email = Channel(), Channel()
    telegram.problem = SendError("Telegram is down.")
    sender = Sender(store, {"telegram": telegram, "email": email})
    while sender.run_next():
        pass
    assert len(email.sent) == 1
    assert deliveries(store)["telegram"]["last_error"] == "Telegram is down."

    telegram.problem = None
    sql("UPDATE deliveries SET next_try_at = now()")
    while sender.run_next():
        pass
    assert (len(telegram.sent), len(email.sent)) == (1, 1)


def test_it_waits_longer_after_each_failure_and_then_gives_up(store, alert, sql):
    alert(channels=["telegram"])
    telegram = Channel()
    telegram.problem = SendError("Telegram is down.")
    sender = Sender(store, {"telegram": telegram})
    waits = []
    while sender.run_next():
        [row] = sql("SELECT extract(epoch FROM next_try_at - now()) / 60 AS wait FROM deliveries")
        waits.append(round(row["wait"]))
        sql("UPDATE deliveries SET next_try_at = now() - interval '1 second'")

    assert waits[:4] == [1, 2, 4, 8]
    assert len(waits) == 8
    assert deliveries(store)["telegram"]["status"] == "failed"


def test_two_workers_never_send_the_same_alert(store, alert):
    alert(channels=["telegram"])

    assert store.take_next_delivery() is not None
    assert store.take_next_delivery() is None


def test_workers_running_at_the_same_time_get_different_alerts(store, alert):
    for n in range(10):
        alert(query=f"item {n}")

    with ThreadPoolExecutor(8) as pool:
        taken = list(pool.map(lambda _: store.take_next_delivery(), range(20)))

    assert None not in taken
    assert len({(d["alert_id"], d["channel"]) for d in taken}) == 20


def test_an_alert_that_another_worker_is_taking_is_skipped(store, alert, sql):
    alert(channels=["telegram", "email"])
    sql("UPDATE deliveries SET next_try_at = next_try_at - interval '1 second' WHERE channel = 'telegram'")

    with ThreadPoolExecutor(1) as pool, store.pool.connection() as other_worker:
        other_worker.execute("SELECT 1 FROM deliveries WHERE channel = 'telegram' FOR UPDATE")
        assert pool.submit(store.take_next_delivery).result(PATIENCE)["channel"] == "email"


def test_a_worker_that_crashed_while_sending_is_replaced(store, alert, sql):
    alert(channels=["telegram"])
    store.take_next_delivery()
    sql("UPDATE deliveries SET next_try_at = next_try_at - interval '61 seconds'")

    assert store.take_next_delivery() is not None


def test_a_bug_in_one_channel_counts_as_a_failure(store, alert):
    alert(channels=["telegram"])
    telegram = Channel()
    telegram.problem = ZeroDivisionError("secret internals")
    Sender(store, {"telegram": telegram}).run_next()

    error = deliveries(store)["telegram"]["last_error"]
    assert error
    assert "secret" not in error


def test_a_channel_that_was_switched_off_is_explained(store, alert):
    alert(channels=["telegram"])
    Sender(store, {}).run_next()

    assert "isn't set up" in deliveries(store)["telegram"]["last_error"]


# --- what an alert says ---------------------------------------------------------


def test_an_alert_has_the_price_the_shop_the_reason_and_the_link(alert):
    subject, body = write_message(alert(good()))

    assert subject == "iPhone 17 Pro 256GB for ₹95,000"
    for detail in ("₹95,000 at Example Shop", "New, from a known shop.", "https://shop.example/iphone"):
        assert detail in body


def test_several_deals_are_one_message_cheapest_first(alert):
    subject, body = write_message(alert(good(id="a", price=97_000_00), good(id="b", price=91_000_00)))

    assert subject == "2 deals on iPhone 17 Pro 256GB, from ₹91,000"
    assert body.index("₹91,000") < body.index("₹97,000")


def test_a_message_says_what_to_check_first(alert):
    doubtful = Decision(listing(), True, "Cheaper than elsewhere.", "test", "The warranty is only 6 months.")
    _, body = write_message(alert(doubtful, good(id="b", price=99_000_00)))

    assert body.count("Check first") == 1  # only where there is something to check
    assert body.index("Cheaper than") < body.index("Check first: The warranty is only 6 months.")


def test_a_late_alert_does_not_show_an_expired_price(store, alert, sql):
    alert(target_price=100_000_00)
    sql("UPDATE decisions SET decided_at = now() - interval '2 hours'")
    store.wipe_expired_details()
    subject, body = write_message(store.recent_alerts()[0])

    assert "95,000" not in subject + body
    assert "under your ₹1,00,000 limit" in subject
    assert "https://shop.example/iphone" in body


def test_a_drop_without_a_target_still_makes_sense(store):
    store.add_watch(linked(target_price=None))
    store.finish_check(store.take_next_check(), [good(title="Desk lamp", price=1_900_00, source="page")])

    assert write_message(store.recent_alerts()[0])[0] == "Desk lamp for ₹1,900"


# --- Telegram -------------------------------------------------------------------


def telegram(answer):
    return Telegram(TOKEN, "42", transport=httpx2.MockTransport(answer))


def test_telegram_gets_plain_text(alert):
    requests = []

    def answer(request):
        requests.append(request)
        return httpx2.Response(200, json={"ok": True})

    telegram(answer)(alert(good(title="*Bold* <b>phone</b>")))
    body = json.loads(requests[0].content)

    assert requests[0].url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert body["chat_id"] == "42"
    assert "*Bold* <b>phone</b>" in body["text"]
    assert "parse_mode" not in body


def test_a_very_long_alert_still_fits_in_a_telegram_message(alert):
    sizes = []

    def answer(request):
        sizes.append(len(json.loads(request.content)["text"]))
        return httpx2.Response(200, json={"ok": True})

    telegram(answer)(alert(*[good(id=str(n), title="phone " * 100) for n in range(20)]))
    assert sizes[0] <= 4096


@pytest.mark.parametrize(
    ("answer", "explanation"),
    [
        (httpx2.Response(401, json={"ok": False, "description": "Unauthorized"}), "Unauthorized"),
        (
            httpx2.Response(400, json={"ok": False, "description": "Bad Request: chat not found"}),
            "chat not found",
        ),
        (httpx2.Response(502, text="<html>oops</html>"), "502"),
        (httpx2.ConnectError("no route"), "reach Telegram"),
    ],
    ids=["wrong token", "wrong chat", "Telegram is down", "no internet"],
)
def test_telegram_problems_are_explained_without_showing_the_token(alert, caplog, answer, explanation):
    def respond(request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    caplog.set_level(logging.DEBUG)
    with pytest.raises(SendError, match=explanation) as problem:
        telegram(respond)(alert())

    assert TOKEN not in str(problem.value)
    assert TOKEN not in caplog.text


# --- email ----------------------------------------------------------------------


class PretendMailServer:
    """Stands in for smtplib.SMTP and writes down what happens."""

    log: list = []
    problem: Exception | None = None

    def __init__(self, host, port, timeout=None, context=None):
        PretendMailServer.log = [("connect", host, port, "encrypted" if context else "plain")]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def starttls(self, context=None):
        self.log.append(("starttls", context.check_hostname))

    def login(self, user, password):
        self.log.append(("login", user))
        if self.problem:
            raise self.problem

    def send_message(self, message):
        self.log.append(("send", message))


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", PretendMailServer)
    monkeypatch.setattr(smtplib, "SMTP_SSL", PretendMailServer)
    monkeypatch.setattr(PretendMailServer, "problem", None)
    return PretendMailServer


def email(port=587):
    server = Smtp("mail.example", port, "me@mail.example", "very-secret-password", "me@mail.example")
    return Email(server, "me@example.com")


def test_email_is_encrypted_before_the_password_is_sent(mail, alert):
    email()(alert())

    assert [entry[0] for entry in mail.log] == ["connect", "starttls", "login", "send"]
    assert mail.log[1] == ("starttls", True)
    message = mail.log[-1][1]
    assert message["Subject"] == "iPhone 17 Pro 256GB for ₹95,000"
    assert message["To"] == "me@example.com"
    assert "https://shop.example/iphone" in message.get_content()


def test_port_465_is_encrypted_from_the_start(mail, alert):
    email(port=465)(alert())

    assert mail.log[0] == ("connect", "mail.example", 465, "encrypted")
    assert [entry[0] for entry in mail.log] == ["connect", "login", "send"]


def test_a_repeated_email_can_be_recognised_as_a_repeat(mail, alert):
    found = alert()
    email()(found)
    first = mail.log[-1][1]["Message-ID"]
    email()(found)

    assert mail.log[-1][1]["Message-ID"] == first


def test_a_title_cannot_add_its_own_email_headers(mail, alert):
    email()(alert(good(), title="Phone\nBcc: everyone@example.com"))

    message = mail.log[-1][1]
    assert message["Bcc"] is None
    assert "Phone Bcc: everyone@example.com" in message["Subject"]


@pytest.mark.parametrize(
    ("problem", "explanation"),
    [
        (smtplib.SMTPAuthenticationError(535, b"very-secret-password is wrong"), "password"),
        (smtplib.SMTPServerDisconnected("bye"), "mail server"),
        (TimeoutError(), "mail server"),
    ],
)
def test_email_problems_are_explained_without_showing_the_password(mail, alert, problem, explanation):
    mail.problem = problem

    with pytest.raises(SendError, match=explanation) as shown:
        email()(alert())
    assert "very-secret-password" not in str(shown.value)


def test_a_flight_is_with_an_airline(store):
    store.add_watch(flight_watch())
    title = "13 Feb, 06:10 to 08:45, non-stop"
    fare = good(title=title, price=5_240_00, seller="IndiGo", source="google", kind="flight")
    store.finish_check(store.take_next_check(), [fare])
    subject, body = write_message(store.recent_alerts()[0])

    assert subject == "Delhi to Goa for ₹5,240"
    assert body.startswith(f"₹5,240 with IndiGo\n{title}\n")


def test_a_hotel_price_is_for_a_night(store):
    store.add_watch(hotel_watch())
    store.finish_check(store.take_next_check(), [good(title="Sea View Inn", price=3_200_00, source="google")])
    subject, body = write_message(store.recent_alerts()[0])

    assert subject == "Hotels in Goa for ₹3,200"
    assert body.startswith("₹3,200 a night at ")


def test_an_event_without_a_price_says_where_to_find_it(store):
    store.add_watch(event_watch())
    store.finish_check(
        store.take_next_check(), [good(title="Arijit Singh Live", price=None, source="google")]
    )
    subject, body = write_message(store.recent_alerts()[0])

    assert subject == "Arijit Singh, Mumbai, price on the page"
    assert body.startswith("Price on the page at ")
    assert "None" not in subject + body
