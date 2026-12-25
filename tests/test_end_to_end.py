"""The whole of Tipoff at work: its web address, its background jobs, its database and a mail server.

Only the internet is made up. Everything else is what runs for you, connected the way cli.py connects it.
"""

import json
import socketserver
import ssl
import subprocess
import threading
import time
from datetime import date, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage

import httpx2
import pytest
import uvicorn
from conftest import SERVER, TEST_DB, catalog_item, product_page

import tipoff.cli as cli
from tipoff.settings import Settings

POORVIKA = "https://poorvika.example/p/apple-iphone-17-256gb-black"
CROMA = "https://croma.example/p/apple-iphone-17-256gb-black"
LANTERN = "https://lantern.example/products/iphone-17?variant=1"
PATIENCE = 20  # seconds. Everything here takes one or two
SENTENCE = "iPhone 17 256GB black under 90k, email me"


# --- a mail server ------------------------------------------------------------------


class Mailbox(socketserver.ThreadingTCPServer):
    """A small mail server that speaks real SMTP with real encryption, and keeps what it gets."""

    daemon_threads = True

    def __init__(self, certificate: str, key: str):
        super().__init__(("localhost", 0), Conversation)
        self.mails: list[EmailMessage] = []
        self.encryption = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.encryption.load_cert_chain(certificate, key)
        self.port = self.server_address[1]


class Conversation(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        lines, answer = self.rfile, self.request.sendall
        answer(b"220 ready\r\n")
        while line := lines.readline():
            match line.split()[0].upper():
                case b"EHLO":
                    answer(b"250-localhost\r\n250 STARTTLS\r\n")
                case b"STARTTLS":
                    answer(b"220 go ahead\r\n")
                    encrypted = self.server.encryption.wrap_socket(self.request, server_side=True)
                    lines, answer = encrypted.makefile("rb"), encrypted.sendall
                case b"DATA":
                    answer(b"354 go ahead\r\n")
                    mail = b"".join(iter(lines.readline, b".\r\n"))
                    self.server.mails.append(message_from_bytes(mail, policy=policy.default))
                    answer(b"250 kept\r\n")
                case b"QUIT":
                    answer(b"221 bye\r\n")
                    return
                case _:
                    answer(b"250 fine\r\n")


@pytest.fixture(scope="session")
def certificate(tmp_path_factory):
    folder = tmp_path_factory.mktemp("mail")
    made = [str(folder / "certificate.pem"), str(folder / "key.pem")]
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost", "-out", made[0], "-keyout", made[1]],
        check=True, capture_output=True,
    )  # fmt: skip
    return made


@pytest.fixture
def mailbox(certificate, monkeypatch):
    server = Mailbox(*certificate)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("SSL_CERT_FILE", certificate[0])  # the only server that Tipoff trusts here
    yield server
    server.shutdown()
    server.server_close()


# --- Tipoff -------------------------------------------------------------------------


class Running:
    """All of Tipoff in this process. Without the page it's what `tipoff worker` runs."""

    def __init__(self, settings: Settings, page: bool):
        self.tipoff = cli.Tipoff(settings)
        self.tipoff.background.start()
        self.server = None
        if page:
            listener = cli.take_port("127.0.0.1", 0)
            self.home = f"http://127.0.0.1:{listener.getsockname()[1]}"
            self.server = uvicorn.Server(uvicorn.Config(self.tipoff.web, log_config=None))
            self.thread = threading.Thread(target=self.server.run, args=([listener],))
            self.thread.start()
            wait_for(lambda: self.server.started)

    def call(self, method: str, path: str, body=None):
        answer = httpx2.request(method, self.home + path, json=body, timeout=PATIENCE)
        assert answer.is_success, answer.text
        if path == "/api/look":  # one line for each step
            return [json.loads(line) for line in answer.text.splitlines()]
        return answer.json()

    def stop(self) -> None:
        if self.server:
            self.server.should_exit = True
            self.thread.join()
        self.tipoff.background.stop()
        self.tipoff.store.close()


@pytest.fixture
def start(store, shops, mailbox, monkeypatch):
    monkeypatch.setattr(cli, "Catalog", lambda country, currency, **_: shops.catalog)
    monkeypatch.setattr(cli, "Fetcher", lambda **_: shops.fetcher)
    monkeypatch.setattr(cli, "BigShops", lambda store, fetcher, listed: shops.big_shops(store))
    settings = Settings(
        _env_file=None, database_url=f"{SERVER}/{TEST_DB}", smtp_host="localhost", smtp_port=mailbox.port,
        email_to="me@example.com",
    )  # fmt: skip
    running = []

    def begin(page: bool = True) -> Running:
        running.append(Running(settings, page))
        return running[-1]

    def end(one: Running) -> None:
        running.remove(one)
        one.stop()

    begin.end = end
    yield begin
    for one in running:
        one.stop()


@pytest.fixture
def market(shops, store):
    """Two big shops and a small one, which all sell the phone for more than 90,000."""
    for url, rupees in ((POORVIKA, 93_900), (CROMA, 94_900)):
        shops.big_shop_sells(store, url, "Apple iPhone 17 (Black, 256GB)", rupees)
    since(shops, "lantern.example", 3000)
    lantern_asks(shops, 92_000)
    return shops


def since(shops, address: str, days: int) -> None:
    event = {"eventAction": "registration", "eventDate": f"{date.today() - timedelta(days=days)}T00:00:00Z"}
    shops.pages[f"https://rdap.org/domain/{address}"] = json.dumps({"events": [event]})


def lantern_asks(shops, rupees: int) -> None:
    name = "Apple iPhone 17 256GB Black"
    lantern = {"title": name, "url": LANTERN, "id": "lantern", "seller": {"name": "Lantern Mobiles"}}
    shops.found = [catalog_item(rupees * 100, **lantern)]
    shops.pages[LANTERN] = product_page(name, rupees, description="Sealed in its box, with Apple's warranty.")


def wait_for(something):
    deadline = time.monotonic() + PATIENCE
    while time.monotonic() < deadline:
        if found := something():
            return found
        time.sleep(0.05)
    raise AssertionError("waited too long")


def as_request(wish: dict, **changes) -> dict:
    """What the form sends after it was filled in from a sentence."""
    same = ("details", "avoid", "wants", "condition", "sellers", "channels", "check_every_hours")
    fields = {name: wish[name] for name in same} | {"title": wish["title"], "search_words": wish["product"]}
    return fields | {"link": None, "target_price": wish["target_price"] / 100} | changes


def watch_the_phone(tipoff: Running, **changes) -> int:
    wish = tipoff.call("POST", "/api/understand", {"text": SENTENCE})
    return tipoff.call("POST", "/api/watches", as_request(wish, **changes))["id"]


def checks_done(store, watch: int) -> int:
    return len([run for run in store.recent_runs(watch) if run["finished_at"]])


def time_passes(sql, store, watch: int) -> None:
    """Six hours later: the next check is due, and nobody pressed anything."""
    done = checks_done(store, watch)
    sql("UPDATE watches SET next_check_at = now() WHERE id = %s", watch)
    wait_for(lambda: checks_done(store, watch) > done)


# --- the tests ----------------------------------------------------------------------


def test_a_sentence_becomes_a_deal_in_your_mailbox(start, market, mailbox, store, sql):
    tipoff = start()
    wish = tipoff.call("POST", "/api/understand", {"text": SENTENCE})
    assert (wish["product"], wish["target_price"], wish["channels"]) == ("iPhone 17", 90_000_00, ["email"])

    look = tipoff.call("POST", "/api/look", as_request(wish, target_price=None))
    assert {offer["shop"]: offer["price"] for offer in look[-1]["offers"]} == {
        "Lantern Mobiles": 92_000_00,
        "Poorvika": 93_900_00,
        "Croma": 94_900_00,
    }

    watch = tipoff.call("POST", "/api/watches", as_request(wish))["id"]
    wait_for(lambda: checks_done(store, watch) == 1)
    seen = tipoff.call("GET", f"/api/watches/{watch}")
    assert [price["price"] for price in seen["prices"]] == [93_900_00]
    assert mailbox.mails == []  # everything is over the limit, so it stays quiet

    lantern_asks(market, 87_490)
    time_passes(sql, store, watch)
    [mail] = wait_for(lambda: mailbox.mails)
    assert mail["To"] == "me@example.com"
    assert "iPhone 17" in mail["Subject"]
    assert LANTERN in mail.get_content()

    [alert] = tipoff.call("GET", "/api/state")["alerts"]
    [deal] = alert["items"]
    assert deal["seller"] == "Lantern Mobiles"
    assert {one["about"] for one in deal["evidence"] if one["verdict"] == "yes"} >= {
        "product", "version", "condition", "price", "stock", "page", "market"
    }  # fmt: skip


def test_you_hear_about_a_deal_once_until_it_gets_better(start, market, mailbox, store, sql):
    lantern_asks(market, 87_490)
    watch = watch_the_phone(start())
    wait_for(lambda: len(mailbox.mails) == 1)

    for rupees in (87_490, 87_300):  # the same, and then a little less
        lantern_asks(market, rupees)
        time_passes(sql, store, watch)
        assert [alert["watch_id"] for alert in store.recent_alerts()] == [watch]

    lantern_asks(market, 79_990)
    time_passes(sql, store, watch)
    wait_for(lambda: len(mailbox.mails) == 2)


def test_it_goes_on_without_the_page_and_after_a_restart(start, market, mailbox, store, sql):
    with_page = start()
    watch = watch_the_phone(with_page)
    wait_for(lambda: checks_done(store, watch) == 1)
    start.end(with_page)  # the computer restarts, and nobody opens the page again

    lantern_asks(market, 87_490)
    worker = start(page=False)
    time_passes(sql, store, watch)
    wait_for(lambda: len(mailbox.mails) == 1)
    start.end(worker)

    start(page=False)
    time_passes(sql, store, watch)
    assert len(mailbox.mails) == 1  # the new one knows what the old one has told you


def test_bad_offers_never_reach_you_but_you_can_see_why(start, market, mailbox, store):
    def offer(name: str, rupees: int, title: str = "Apple iPhone 17 256GB Black") -> dict:
        url = f"https://{name}.example/phone?variant=1"
        market.pages[url] = product_page(title, rupees)
        since(market, f"{name}.example", 3000)
        return catalog_item(rupees * 100, title=title, url=url, id=name, seller={"name": name})

    market.found = [
        offer("cases", 899, "Case for iPhone 17 256GB Black"),
        offer("oldstock", 80_000, "Apple iPhone 16 256GB Black"),
        offer("smaller", 82_000, "Apple iPhone 17 128GB Black"),
        offer("openbox", 71_000, "Apple iPhone 17 256GB Black (Open Box)"),
        offer("newborn", 52_000),
        offer("moved", 85_000),
    ]
    since(market, "newborn.example", 40)
    market.pages["https://moved.example/phone?variant=1"] = product_page(
        "Apple iPhone 17 256GB Black", 97_000
    )
    tipoff = start()
    watch = watch_the_phone(tipoff)
    wait_for(lambda: checks_done(store, watch) == 1)

    reasons = {one["seller"]: one["reason"] for one in tipoff.call("GET", "/api/turned-down")}
    assert set(reasons) == {"cases", "oldstock", "smaller", "openbox", "newborn", "moved"}
    for seller, word in {
        "cases": "case", "oldstock": "17", "smaller": "128", "openbox": "open box", "newborn": "address",
        "moved": "own page",
    }.items():  # fmt: skip
        assert word in reasons[seller].lower()
    assert tipoff.call("GET", "/api/state")["alerts"] == []
    assert mailbox.mails == []


def test_when_the_shops_are_down_it_tries_again_by_itself(start, market, mailbox, store, sql):
    lantern_asks(market, 87_490)
    market.down = True
    tipoff = start()
    watch = watch_the_phone(tipoff)
    wait_for(lambda: store.get_watch(watch).last_error)
    assert tipoff.call("GET", "/api/state")["watches"][0]["next_check_at"]  # it hasn't given up

    market.down = False
    time_passes(sql, store, watch)
    wait_for(lambda: len(mailbox.mails) == 1)
    assert store.get_watch(watch).last_error is None


def test_two_workers_share_the_work_without_sending_anything_twice(start, market, mailbox, store, sql):
    lantern_asks(market, 87_490)
    first, _ = start(), start(page=False)
    storage, colour = {"name": "Storage", "value": "256 GB"}, {"name": "Colour", "value": "Black"}
    wanted = [[], [storage], [colour], [storage, colour]]  # four watches that one offer suits
    watches = [watch_the_phone(first, details=details) for details in wanted]
    wait_for(lambda: len(mailbox.mails) == 4)

    assert [checks_done(store, watch) for watch in watches] == [1] * 4
    sent = sql("SELECT attempts FROM deliveries WHERE status = 'sent'")
    assert [one["attempts"] for one in sent] == [1] * 4
