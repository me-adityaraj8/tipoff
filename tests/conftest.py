"""Tests run against a real Postgres, in separate databases that are emptied before each test."""

import json
import os
import re
from datetime import date, timedelta

import httpx2
import psycopg
import pytest
from pretend_claude import PretendClaude

from tipoff.agent import Claude
from tipoff.checks import Checker
from tipoff.finder import Finder
from tipoff.investigate import Investigator
from tipoff.models import Listing, NewWatch
from tipoff.sources.catalog import Catalog
from tipoff.sources.fetch import Fetcher
from tipoff.sources.google import Google
from tipoff.sources.shops import BigShops, Shop, readable
from tipoff.store import Store

SERVER = os.environ.get("TIPOFF_TEST_SERVER", "postgresql://tipoff:tipoff@127.0.0.1:5434")
# Tests run in several processes at once, so each has a database of its own.
TEST_DB = "_".join(filter(None, ["tipoff_test", os.environ.get("PYTEST_XDIST_WORKER")]))
# Two made-up big shops, whose product addresses end with the product's name.
BIG = [
    Shop(name, f"https://{name.lower()}.example/list.xml", rf"^https://{name.lower()}\.example/p/(.+)$")
    for name in ("Poorvika", "Croma")
]
PATIENCE = 40  # seconds to wait for things that are quick, unless the computer is very busy


@pytest.fixture(scope="session")
def _store():
    with psycopg.connect(f"{SERVER}/tipoff", autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [TEST_DB]).fetchone():
            conn.execute(f"CREATE DATABASE {TEST_DB}")
        conn.execute(f"ALTER DATABASE {TEST_DB} SET synchronous_commit TO off")  # quicker; fine for tests
    store = Store(f"{SERVER}/{TEST_DB}")
    store.create_tables()
    yield store
    store.close()


@pytest.fixture
def store(_store):
    with _store.pool.connection() as conn:
        for table in (
            "people",
            "mail_links",
            "watches",
            "ai_runs",
            "chat_messages",
            "shop_lists",
            "sites",
            "workers",
        ):  # the other tables empty along with these
            conn.execute(f"DELETE FROM {table}")
    return _store


@pytest.fixture
def sql(store):
    """Run raw SQL. Tests use it to make rows older instead of faking the clock."""

    def run(query, *params):
        with store.pool.connection() as conn:
            cursor = conn.execute(query, params)
            return cursor.fetchall() if cursor.description else None

    return run


def described(**changes) -> NewWatch:
    """A watch for something described in words."""
    fields = {"title": "iPhone 17 Pro 256GB", "query": "iPhone 17 Pro 256GB", "target_price": 100_000_00}
    return NewWatch(**(fields | changes))


def linked(**changes) -> NewWatch:
    """A watch for one product page."""
    fields = {"title": "Desk lamp", "url": "https://shop.example/lamp", "target_price": 2_000_00}
    return NewWatch(**(fields | changes))


LEAVE = date.today() + timedelta(days=50)
BACK = LEAVE + timedelta(days=4)
DAILY = {"check_every_hours": 24}


def flight_watch(**changes) -> NewWatch:
    fields = {
        "kind": "flight",
        "title": "Delhi to Goa",
        "query": "flights",
        "origin": "Delhi",
        "place": "Goa",
    }
    return NewWatch(**(fields | {"starts_on": LEAVE, "target_price": 6_000_00} | DAILY | changes))


def hotel_watch(**changes) -> NewWatch:
    fields = {"kind": "hotel", "title": "Hotels in Goa", "query": "hotels", "place": "Goa", "people": 2}
    return NewWatch(
        **(fields | {"starts_on": LEAVE, "ends_on": BACK, "target_price": 4_000_00} | DAILY | changes)
    )


def event_watch(**changes) -> NewWatch:
    fields = {"kind": "event", "title": "Arijit Singh, Mumbai", "query": "Arijit Singh", "place": "Mumbai"}
    return NewWatch(**(fields | DAILY | changes))


def listing(**changes) -> Listing:
    fields = {
        "id": "listing-1",
        "title": "Apple iPhone 17 Pro 256GB",
        "price": 95_000_00,
        "currency": "INR",
        "available": True,
        "url": "https://shop.example/iphone",
        "seller": "Example Shop",
        "condition": "new",
        "source": "catalog",
    }
    return Listing(**(fields | changes))


class PretendShops:
    """The internet for a test: what the catalog finds, and what's on each page. Change it between checks."""

    def __init__(self):
        self.found: list[dict] = []
        self.pages: dict[str, str] = {}
        self.down = False
        self.asked: list[str] = []  # which of the catalog's tools were used
        self.google_finds: dict[str, dict | httpx2.Response] = {}  # what SerpApi answers for each engine
        self.searches: list[dict] = []  # what SerpApi was asked
        self.catalog_words: list[str] = []  # what the catalog was asked for
        self.lists: dict[str, dict[str, str]] = {}  # the products that each big shop lists

    def sells(self, price: int, **changes) -> None:
        """Put one listing in the catalog, in place of what was there."""
        self.found = [catalog_item(price, **changes)]

    def page_shows(self, url: str, price: int, in_stock: bool = True, currency: str = "INR") -> None:
        offer = {
            "@type": "Offer",
            "price": price / 100,
            "priceCurrency": currency,
            "availability": "InStock" if in_stock else "OutOfStock",
        }
        product = {"@type": "Product", "name": "Desk lamp", "image": "/lamp.jpg", "offers": offer}
        data = json.dumps(product)
        self.pages[url] = f'<script type="application/ld+json">{data}</script><p>Desk lamp</p>'

    def big_shop_sells(self, store: Store, url: str, name: str, rupees: int, **changes) -> None:
        """Put a product page in one of the BIG shops, and in the shop's product list."""
        self.pages[url] = product_page(name, rupees, **changes)
        [shop] = [shop for shop in BIG if re.search(shop.page, url)]
        self.lists.setdefault(shop.name, {})[url] = readable(url.rsplit("/", 1)[1])
        store.take_shop_list([shop.name])
        store.save_shop_list(shop.name, self.lists[shop.name])

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            return httpx2.Response(503)
        if request.method == "POST":
            asked, found = json.loads(request.content)["params"], self.found
            self.asked.append(asked["name"])
            if asked["name"] == "search_catalog":
                self.catalog_words.append(asked["arguments"]["catalog"]["query"])
            if asked["name"] == "lookup_catalog":
                links = asked["arguments"]["catalog"]["ids"]
                found = [item | {"inputs": [{"id": item["url"]}]} for item in found if item["url"] in links]
            products = [{"title": item["title"], "variants": [item]} for item in found]
            return httpx2.Response(200, json={"result": {"structuredContent": {"products": products}}})
        if request.url.host == "serpapi.com":
            self.searches.append(dict(request.url.params))
            answer = self.google_finds.get(request.url.params["engine"], NOTHING_FOUND)
            return answer if isinstance(answer, httpx2.Response) else httpx2.Response(200, json=answer)
        url = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        return httpx2.Response(200, html=self.pages[url]) if url in self.pages else httpx2.Response(404)

    @property
    def catalog(self) -> Catalog:
        return Catalog("IN", "INR", transport=httpx2.MockTransport(self.answer))

    def big_shops(self, store: Store) -> BigShops:
        return BigShops(store, self.fetcher, BIG, rest=0)

    def finder(self, store: Store) -> Finder:
        return Finder(self.catalog, self.big_shops(store), self.google, self.fetcher)

    def investigator(self) -> Investigator:
        return Investigator(self.catalog, self.fetcher, lambda link: date(2015, 5, 1))

    def checker(self, store: Store, judge) -> Checker:
        return Checker(store, self.finder(store), self.investigator(), judge)

    @property
    def google(self) -> Google:
        return Google("a-test-key", "IN", "INR", self.fetcher, transport=httpx2.MockTransport(self.answer))

    @property
    def fetcher(self) -> Fetcher:
        return Fetcher(transport=httpx2.MockTransport(self.answer), lookup=lambda host: ["93.184.216.34"])


def sitemap(*addresses: str, index: bool = False) -> str:
    """The list of pages that a shop publishes for search engines, or a list of such lists."""
    kind, item = ("sitemapindex", "sitemap") if index else ("urlset", "url")
    entries = "".join(f"<{item}><loc>{address}</loc></{item}>" for address in addresses)
    return f'<?xml version="1.0"?><{kind}>{entries}</{kind}>'


def product_page(name: str, rupees: int, stock: str = "InStock", condition: str = "", **changes) -> str:
    """A big shop's product page, with its data in the form that search engines read."""
    offer = {"@type": "Offer", "price": rupees, "priceCurrency": "INR", "availability": stock}
    if condition:
        offer["itemCondition"] = f"https://schema.org/{condition}Condition"
    data = {"@type": "Product", "name": name, "image": "/photo.jpg", "offers": offer} | changes
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


NOTHING_FOUND = {"error": "Google hasn't returned any results for this query."}


def flight(price: int, leaves="06:10", lands="08:45", **changes) -> dict:
    """One flight, the way SerpApi describes it. Prices there are in whole rupees."""
    day = str(LEAVE)
    leg = {
        "departure_airport": {"name": "Indira Gandhi Airport", "id": "DEL", "time": f"{day} {leaves}"},
        "arrival_airport": {"name": "Manohar International Airport", "id": "GOX", "time": f"{day} {lands}"},
        "duration": 155,
        "airline": "IndiGo",
        "flight_number": f"6E {leaves.replace(':', '')}",
    }  # fmt: skip
    return {"flights": [leg | changes.pop("leg", {})], "total_duration": 155, "price": price} | changes


def hotel(price: int | None, name="Sea View Inn", **changes) -> dict:
    rates = {
        "rate_per_night": {"extracted_lowest": price},
        "total_rate": {"extracted_lowest": (price or 0) * 4},
    }
    return {
        "type": "hotel",
        "name": name,
        "description": "Bright rooms near the beach.",
        "overall_rating": 4.3,
        "reviews": 1204,
        "images": [{"thumbnail": "https://img.example/sea.jpg"}],
        "amenities": ["Pool", "Free Wi-Fi"],
        "prices": [{"source": "Booking.com"}],
    } | (rates if price else {}) | changes  # fmt: skip


TICKETS = "https://tickets.example/arijit"


def event(title="Arijit Singh Live", tickets=TICKETS, **changes) -> dict:
    return {
        "title": title,
        "date": {"start_date": "Feb 20", "when": "Sat, Feb 20, 7 PM"},
        "venue": {"name": "Jio World Garden"},
        "address": ["Jio World Garden", "Mumbai, Maharashtra"],
        "ticket_info": [{"source": "tickets.example", "link": tickets, "link_type": "tickets"}],
        "thumbnail": "https://img.example/arijit.jpg",
    } | changes


def event_page(
    price: int | None = 2_999, on: date = LEAVE, name="Arijit Singh Live", stock="InStock", **changes
):
    """A ticket page, with its data in the form that search engines read."""
    offer = {
        "@type": "Offer",
        "price": price,
        "priceCurrency": "INR",
        "availability": f"https://schema.org/{stock}",
    }
    data = {
        "@type": "MusicEvent",
        "name": name,
        "startDate": f"{on}T19:00:00+05:30",
        "location": {"@type": "Place", "name": "Jio World Garden", "address": "BKC, Mumbai"},
        "offers": offer,
    } | changes  # fmt: skip
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def catalog_item(amount: int, currency: str = "INR", **changes) -> dict:
    return {
        "id": "gid://shopify/ProductVariant/1",
        "title": "Apple iPhone 17 Pro 256GB",
        "url": "https://shop.example/iphone",
        "price": {"amount": amount, "currency": currency},
        "availability": {"available": True},
        "seller": {"name": "Example Shop"},
        "condition": ["new"],
    } | changes


@pytest.fixture
def shops():
    return PretendShops()


@pytest.fixture
def pretend():
    claude = PretendClaude()
    yield claude
    assert claude.refused == [], "the real API would have refused a request"


@pytest.fixture
def claude(pretend, store):
    return Claude(pretend.client, store, model="claude-opus-5-6", limit_per_day=0.50)
