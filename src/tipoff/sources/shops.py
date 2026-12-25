"""Big shops, read page by page.

Shops publish the addresses of everything they sell, so that search engines can find it. Tipoff keeps those
lists (only addresses, never prices), picks the pages whose address fits a watch, and reads the price from
the page itself. It asks each shop for a few pages per check, and only for what its robots.txt allows.

To add a shop, add a line to SHOPS. Its pages must have the hidden product data that page.py reads.
"""

import re
import time
from dataclasses import replace
from html import unescape
from typing import NamedTuple
from urllib.parse import unquote

from tipoff.matching import closest, says_used, wanted_words
from tipoff.models import Listing, Watch
from tipoff.sources import SourceError
from tipoff.sources.fetch import Fetcher
from tipoff.sources.page import read_listing
from tipoff.store import Store
from tipoff.words import words

PAGES_PER_CHECK = 3  # for each shop
TRIES = 5
BIGGEST_LIST = 25_000_000  # bytes


class Shop(NamedTuple):
    name: str
    list: str  # where the shop publishes its product addresses
    page: str  # what such an address looks like. The first group names the product


SHOPS = [
    Shop(
        "Vijay Sales",
        "https://www.vijaysales.com/products-sitemap.xml",
        r"^https://www\.vijaysales\.com/p/(?:P?\d+/)+([^/?]+)$",
    ),
    Shop(
        "Poorvika",
        "https://www.poorvika.com/sitemap_product.xml",
        r"^https://www\.poorvika\.com/([^/]+)/p$",
    ),
    Shop(
        "Reliance Digital",
        "https://www.reliancedigital.in/sitemap.xml",
        r"^https://www\.reliancedigital\.in/product/(.+?)(?:-(?=[a-z]*\d)[a-z0-9]{6})?(?:-\d{6,9})?$",
    ),
    Shop(
        "Apple",
        "https://www.apple.com/in/shop/sitemaps/buy.xml",
        r"^https://www\.apple\.com/in/shop/buy-[a-z]+/(.+)$",
    ),
    Shop(
        "Decathlon",
        "https://www.decathlon.in/sitemap-products.xml",
        r"^https://www\.decathlon\.in/p/\d+/([^/?]+)$",
    ),
    Shop(
        "Nike",
        "https://www.nike.in/sitemap-v2/sitemap-products-index.xml",
        r"^https://www\.nike\.in/([^/]+)/p/\d+$",
    ),
    Shop(
        "MD Computers",
        "https://mdcomputers.in/feed_products.xml",
        r"^https://mdcomputers\.in/product/([^/?]+)$",
    ),
]


class BigShops:
    def __init__(self, store: Store, fetcher: Fetcher, shops: list[Shop] = SHOPS, rest: float = 1.0):
        self.shops = shops
        self._store = store
        self._fetcher = fetcher
        self._rest = rest  # seconds between two pages of the same shop

    # --- the lists ----------------------------------------------------------------

    def refresh(self) -> bool:
        """Load one list that's missing or a few days old. Returns False when all are fresh."""
        name = self._store.take_shop_list([shop.name for shop in self.shops])
        if name is None:
            return False
        shop = next(shop for shop in self.shops if shop.name == name)
        try:
            self._store.save_shop_list(name, self._load(shop))
        except SourceError as problem:
            self._store.note_shop_problem(name, f"Its product list couldn't be loaded. {problem}")
        return True

    def _load(self, shop: Shop) -> dict[str, str]:
        """Every product's address and its name in plain words."""
        text = self._fetcher.get(shop.list, most=BIGGEST_LIST)
        addresses = _addresses(text)
        if "<sitemapindex" in text:  # a list of lists
            parts = [part for part in addresses if "product" in part]
            addresses = []
            for part in parts:
                time.sleep(self._rest)
                addresses += _addresses(self._fetcher.get(part, most=BIGGEST_LIST))
        return {
            address: readable(found[1]) for address in addresses if (found := re.search(shop.page, address))
        }

    def are_loaded(self) -> bool:
        return self._store.has_shop_pages([shop.name for shop in self.shops])

    # --- the pages ----------------------------------------------------------------

    def pages_for(self, watch: Watch, skip: set[str] = frozenset()) -> dict[str, list[str]]:
        """The addresses that fit in each shop, best first. Shops without any are left out."""
        needed, _ = wanted_words(watch.query or "")
        by_shop: dict[str, dict[str, str]] = {}
        for row in self._store.shop_pages_with(needed, [shop.name for shop in self.shops]):
            if row["url"] not in skip:
                by_shop.setdefault(row["shop"], {}).setdefault(row["name"], row["url"])
        pages = {
            shop: [names[name] for name in closest(watch, list(names))] for shop, names in by_shop.items()
        }
        return {shop: addresses for shop, addresses in pages.items() if addresses}

    def read(self, shop: str, addresses: list[str], most: int = PAGES_PER_CHECK) -> list[Listing]:
        """Open the first few pages. Raises SourceError if none of them can be read."""
        found, problem = [], None
        for number, address in enumerate(addresses[:TRIES]):
            if len(found) == most:
                break
            if number:
                time.sleep(self._rest)
            try:
                found.append(_as_sold_by(shop, read_listing(self._fetcher.get(address), address)))
            except SourceError as one:
                problem = one
        if not found and problem:
            raise problem
        return found


def _addresses(xml: str) -> list[str]:
    found = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</loc>", xml, re.S)
    return [unescape(address) for address in found]


def readable(address: str) -> str:
    """ "lg-1-5-ton-split-ac" → "lg 1.5ton split ac", ready to be compared with what someone wants."""
    text = unquote(address).lower()
    text = re.sub(r"\b((?:wo)?men|kid|boy|girl)-s\b", r"\1s", text)
    text = re.sub(r"(?<![\d.])(\d{1,2})-(\d)(?=-(?:ton|inch|cm|l|ltr|litres?|kg)\b)", r"\1.\2", text)
    return " ".join(words(re.sub(r"[-_/]+", " ", text)))


def _as_sold_by(shop: str, item: Listing) -> Listing:
    """These shops sell new things, and say so in the title when something isn't."""
    condition = "used" if item.condition == "used" or says_used(item.title) else "new"
    return replace(item, seller=shop, source="shop", condition=condition)
