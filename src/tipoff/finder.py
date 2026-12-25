"""Looking for what someone wants, in every place that could have it, at the same time.

Each place is a step of its own. If one is down, the others still count, and the check only fails when
nothing answered at all.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import NamedTuple
from urllib.parse import urlsplit

from tipoff.matching import compare
from tipoff.models import Listing, NewWatch, Watch, format_money
from tipoff.sources import SourceError
from tipoff.sources.catalog import Catalog
from tipoff.sources.fetch import Fetcher
from tipoff.sources.google import ANY_HOTEL, Google
from tipoff.sources.page import read_listing
from tipoff.sources.shops import BigShops
from tipoff.steps import Steps

AT_THE_SAME_TIME = 8


class Found(NamedTuple):
    listings: list[Listing]  # all that could be it, from every source
    pages: list[Listing] = []  # those of them from big shops, which are followed over time
    misfits: list[Listing] = []  # pages of big shops that turned out to sell something else


class Finder:
    def __init__(self, catalog: Catalog, big_shops: BigShops, google: Google, fetcher: Fetcher):
        self._catalog = catalog
        self._big_shops = big_shops
        self._google = google
        self._fetcher = fetcher

    def __call__(self, watch: Watch | NewWatch, steps: Steps, skip: set[str] = frozenset()) -> Found:
        """`skip` holds pages that are known to sell something else."""
        if watch.url:
            return Found([self._open_page(watch, steps)])
        if watch.kind != "shopping":
            return Found(self._ask_google(watch, steps))

        places: list[Callable[[], Found]] = []
        if watch.sellers == "any":
            places.append(partial(self._search_catalog, watch, steps))
        pages = self._big_shops.pages_for(watch, skip)
        if not pages and self._big_shops.shops:
            with steps.step("search", "Looking through their product lists", who="Big shops") as step:
                loaded = self._big_shops.are_loaded()
                step["says"] = "None of them lists it" if loaded else "Still loading their product lists"
        places += [partial(self._read_shop, watch, steps, shop, links) for shop, links in pages.items()]
        return _ask_all(places)

    def _open_page(self, watch: Watch, steps: Steps) -> Listing:
        website = (urlsplit(watch.url).hostname or "").removeprefix("www.")
        with steps.step("search", "Opening the page", who=website) as step:
            item = read_listing(self._fetcher.get(watch.url), watch.url)
            step["says"] = _prices([item])
        return item

    def _ask_google(self, watch: Watch, steps: Steps) -> list[Listing]:
        with steps.step("search", "Searching", who=f"Google {watch.kind.capitalize()}s") as step:
            # A limit helps Google to find hotels, but it would hide how a single price moves.
            any_hotel = watch.query == ANY_HOTEL
            found = self._google.search(watch, max_price=watch.target_price if any_hotel else None)
            step["says"] = _count(len(found), "offer")
            if prices := [item.price for item in found if item.price]:
                step["says"] += f", from {format_money(min(prices), watch.currency)}"
        return found

    def _search_catalog(self, watch: Watch, steps: Steps) -> Found:
        with steps.step("search", "Searching thousands of small shops", who="Shopify's catalog") as step:
            found = self._catalog.search(
                watch.search_words, max_price=watch.target_price, condition=watch.condition
            )
            step["says"] = _count(len(found), "listing") + (
                " within your limit" if watch.target_price else ""
            )
        return Found(found)

    def _read_shop(self, watch: Watch, steps: Steps, shop: str, links: list[str]) -> Found:
        with steps.step("search", "Reading its pages", who=shop) as step:
            items = self._big_shops.read(shop, links)
            right = [item for item in items if _is_right(watch, item)]
            step["says"] = _prices(right) if right else "Something similar, but not this"
        return Found(right, right, [item for item in items if item not in right])


def _ask_all(places: list[Callable[[], Found]]) -> Found:
    def ask(place: Callable[[], Found]) -> Found | SourceError:
        try:
            return place()
        except SourceError as problem:
            return problem

    with ThreadPoolExecutor(AT_THE_SAME_TIME) as pool:
        answers = list(pool.map(ask, places))
    found = [answer for answer in answers if isinstance(answer, Found)]
    if answers and not found:
        raise answers[0]
    return Found(*([item for one in found for item in one[part]] for part in range(3)))


def _is_right(watch: Watch, item: Listing) -> bool:
    """A web address can say too little. The page's own title settles it."""
    if watch.condition == "new" and item.condition == "used":
        return False
    return all(one.verdict != "no" for one in compare(watch, item.title, item.seller, item.description))


def _prices(items: list[Listing]) -> str:
    """Only for pages that Tipoff reads itself. Prices from Shopify's catalog may not be kept."""
    in_stock = [item for item in items if item.available and item.price]
    if not in_stock:
        return "Sold out" if items[0].kind != "event" else "No tickets on sale"
    cheapest = min(in_stock, key=lambda item: item.price)
    says = format_money(cheapest.price, cheapest.currency)
    return f"From {says}" if any(item.price != cheapest.price for item in in_stock) else says


def _count(number: int, what: str) -> str:
    return f"{number} {what}{'' if number == 1 else 's'}"
