"""Reading the price from a shop's own page, or from the page that sells tickets for an event.

Most shops describe each product in a hidden block of data for search engines (schema.org JSON-LD).
Reading that is far more reliable than hunting for a "₹" in the text, and it needs no AI.
If a page has no such data, we say so. We never guess a price.
"""

import json
import re
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

from tipoff.models import TOO_EXPENSIVE, Listing, without_broken_characters
from tipoff.sources import SourceError

HIDDEN = {"script", "style", "noscript", "template", "svg"}
OTHER_PRODUCTS = {"itemListElement", "isRelatedTo", "isSimilarTo", "isAccessoryOrSparePartFor", "review"}
IN_STOCK = {"instock", "limitedavailability", "onlineonly", "preorder"}


class _Page(HTMLParser):
    """Collects the product data, the header tags and the visible words of a page."""

    def __init__(self, html: str):
        super().__init__()
        self.data: list[str] = []
        self.meta: dict[str, str] = {}
        self.words: list[str] = []
        self._hidden = 0
        self._in_data = False
        self.feed(without_broken_characters(html))
        self.close()

    def handle_starttag(self, tag, attrs):
        given = {name: value or "" for name, value in attrs}
        if tag == "meta":
            name = given.get("property") or given.get("name") or ""
            self.meta.setdefault(name.lower(), given.get("content", ""))
        elif tag in HIDDEN:
            self._hidden += 1
            self._in_data = given.get("type", "").lower() == "application/ld+json"
            if self._in_data:
                self.data.append("")

    def handle_endtag(self, tag):
        if tag in HIDDEN:
            self._hidden = max(0, self._hidden - 1)
            self._in_data = False

    def handle_data(self, data):
        if self._in_data:
            self.data[-1] += data
        elif not self._hidden:
            self.words += data.split()


def plain_text(html: str) -> str:
    """Drop the tags and tidy the spaces."""
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", html)).split())


def visible_text(html: str) -> str:
    return " ".join(_Page(html).words)


def read_listing(html: str, url: str) -> Listing:
    """Turn a product page into a Listing, or raise SourceError if it has no clear price."""
    page = _Page(html)
    shop = (urlsplit(url).hostname or "").removeprefix("www.")
    versions = [
        (product, offer)
        for product in _things(page.data, _is_product)
        for offer in _offers(product)
        if _price(offer)
    ]
    if not versions and (events := list(_things(page.data, _is_event))):
        return _read_event(_chosen_event(events, url), page, url, shop)
    if versions:
        product, offer = _chosen_version(versions, url)
        price, currency = _price(offer)
        seller = offer.get("seller")
        condition = _last_word(offer.get("itemCondition") or product.get("itemCondition"))
        return Listing(
            id=url,
            title=plain_text(str(product.get("name") or page.meta.get("og:title") or shop)),
            price=price,
            currency=currency,
            available=_last_word(offer.get("availability") or "InStock") in IN_STOCK,
            url=url,
            source="page",
            seller=str(seller.get("name") or shop) if isinstance(seller, dict) else shop,
            condition="unknown" if not condition else "new" if condition == "newcondition" else "used",
            description=plain_text(str(product.get("description") or ""))[:1500],
            picture=_picture(product.get("image"), url) or _picture(page.meta.get("og:image"), url),
        )

    amount = page.meta.get("product:price:amount") or page.meta.get("og:price:amount")
    currency = page.meta.get("product:price:currency") or page.meta.get("og:price:currency")
    if tagged := _price({"price": amount, "priceCurrency": currency}):
        stock = page.meta.get("product:availability") or page.meta.get("og:availability") or "instock"
        return Listing(
            id=url,
            title=plain_text(page.meta.get("og:title") or shop),
            price=tagged[0],
            currency=tagged[1],
            available=stock.lower().replace(" ", "") in IN_STOCK,
            url=url,
            source="page",
            seller=shop,
            description=plain_text(page.meta.get("og:description", ""))[:1500],
            picture=_picture(page.meta.get("og:image"), url),
        )
    raise SourceError("I couldn't find a price on that page.")


def _things(blocks: list[str], wanted: Callable[[str], bool]) -> Iterator[dict]:
    """The products or the events that a page describes."""
    for block in blocks:
        try:
            yield from _find(json.loads(block, strict=False), wanted)
        except (json.JSONDecodeError, RecursionError):
            continue


def _find(data, wanted: Callable[[str], bool]) -> Iterator[dict]:
    if isinstance(data, list):
        for item in data:
            yield from _find(item, wanted)
    elif isinstance(data, dict):
        kinds = data.get("@type")
        if any(wanted(str(kind)) for kind in (kinds if isinstance(kinds, list) else [kinds])):
            yield data
        else:
            for name, value in data.items():
                if name not in OTHER_PRODUCTS:
                    yield from _find(value, wanted)


def _is_product(kind: str) -> bool:
    return kind == "Product"


def _is_event(kind: str) -> bool:
    return kind.endswith(("Event", "Festival"))  # MusicEvent, SportsEvent and so on


def _offers(product: dict) -> Iterator[dict]:
    offers = product.get("offers")
    for offer in offers if isinstance(offers, list) else [offers]:
        if isinstance(offer, dict):
            if offer.get("offers"):
                yield from _offers(offer)
            else:
                yield offer


def _chosen_version(versions: list[tuple[dict, dict]], url: str) -> tuple[dict, dict]:
    """A link can point to one version, like ?variant=222. Otherwise the first one is what people see."""
    for wanted in parse_qs(urlsplit(url).query).get("variant", []):
        for product, offer in versions:
            if wanted in f"{offer.get('url')} {product.get('url')} {offer.get('sku')} {product.get('sku')}":
                return product, offer
    return versions[0]


def _chosen_event(events: list[dict], url: str) -> dict:
    """The one this page is about. The next day counts if it's on several days."""

    def same_page(event: dict) -> bool:
        address = event.get("url")
        return isinstance(address, str) and urlsplit(urljoin(url, address)).path == urlsplit(url).path

    events = [event for event in events if same_page(event)] or events
    if len({str(event.get("name")) for event in events}) > 1:
        raise SourceError("That page lists several events. Open the one you want and paste its link.")
    events.sort(key=lambda event: _starts(event) or date.max)
    return next((event for event in events if (_starts(event) or date.max) >= date.today()), events[-1])


def _name_in(url: str) -> str:
    """The part of a link that is made of words: /events/sunset-music-festival/ET0051."""
    parts = [part for part in urlsplit(url).path.split("/") if re.search(r"[a-z]{3,}-", part)]
    return max(parts, key=len, default="").replace("-", " ").title()


def _starts(event: dict) -> date | None:
    try:
        return date.fromisoformat(str(event.get("startDate"))[:10])
    except ValueError:
        return None


def _read_event(event: dict, page: _Page, url: str, shop: str) -> Listing:
    offers = list(_offers(event))
    tickets = [(_price(offer), offer) for offer in offers if _price(offer)]
    if offers and not tickets and any(str(offer.get("price")) in ("0", "0.0", "0.00") for offer in offers):
        raise SourceError("That event is free, so there's no price to watch.")
    status = _last_word(event.get("eventStatus") or "EventScheduled").removeprefix("event")

    def on_sale(offer: dict) -> bool:
        return status != "cancelled" and _last_word(offer.get("availability") or "InStock") in IN_STOCK

    # The cheapest one that you can still buy. Without any ticket, they aren't on sale yet.
    tickets.sort(key=lambda ticket: (not on_sale(ticket[1]), ticket[0][0]))
    (price, currency), offer = tickets[0] if tickets else ((None, ""), {})
    ticket, starts = plain_text(str(offer.get("name") or "")), _starts(event)
    where = event.get("location")
    where = where[0] if isinstance(where, list) and where else where
    where = where if isinstance(where, dict) else {}
    address = where.get("address")
    if isinstance(address, dict):
        address = address.get("addressLocality")
    parts = [
        status in ("cancelled", "postponed", "rescheduled") and status.capitalize(),
        starts and f"On {starts.day} {starts:%B %Y}",
        ", ".join(str(part) for part in (where.get("name"), address) if part),
        ticket and f"Cheapest ticket: {ticket}",
        plain_text(str(event.get("description") or "")),
    ]
    facts = {"starts": starts, "where": plain_text(str(where.get("name") or "")), "ticket": ticket}
    return Listing(
        id=url,
        title=plain_text(str(event.get("name") or page.meta.get("og:title") or _name_in(url) or shop)),
        price=price,
        currency=currency,
        available=bool(tickets) and on_sale(offer),
        url=url,
        source="page",
        kind="event",
        seller=shop,
        description=". ".join(part for part in parts if part)[:1500],
        picture=_picture(event.get("image"), url) or _picture(page.meta.get("og:image"), url),
        facts={fact: value for fact, value in facts.items() if value},
    )


def _price(offer: dict) -> tuple[int, str] | None:
    """The price in paise and its currency, or None if either is missing."""
    detail = offer.get("priceSpecification") or {}
    detail = detail[0] if isinstance(detail, list) else detail
    detail = detail if isinstance(detail, dict) else {}
    text = str(offer.get("price") or offer.get("lowPrice") or detail.get("price") or "")
    currency = str(offer.get("priceCurrency") or detail.get("priceCurrency") or "").strip().upper()

    digits = re.sub(r"[^\d.,]", "", text).strip(".,")
    if re.search(r"^[\d.]*,\d{1,2}$", digits):  # 1.299,00 as written in much of Europe
        digits = digits.replace(".", "").replace(",", ".")
    try:
        paise = int(Decimal(digits.replace(",", "")) * 100)
    except InvalidOperation:
        return None
    return (paise, currency) if 0 < paise < TOO_EXPENSIVE and re.fullmatch("[A-Z]{3}", currency) else None


def _picture(image, url: str) -> str:
    """The address of the first picture. An odd one is no reason to give up on the page."""
    first = image[0] if isinstance(image, list) and image else image
    if isinstance(first, dict):
        first = first.get("url") or first.get("contentUrl")
    try:
        address = urljoin(url, first.strip())  # it can be short, like /lamp.jpg
    except (AttributeError, ValueError):
        return ""
    return address if first.strip() and address.startswith(("https://", "http://")) else ""


def _last_word(value) -> str:
    """https://schema.org/InStock and InStock both mean instock."""
    return str(value or "").rstrip("/").rsplit("/", 1)[-1].lower()
