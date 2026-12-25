"""Searching Shopify's open catalog, which covers many shops and needs no key.

Its rules matter here (https://shopify.dev/docs/agents/catalog): ask only for what you need, keep the
shop's link unchanged, and don't keep prices for more than 10 minutes. The store enforces the last one.
"""

import re
import threading
import time

import httpx2

from tipoff.models import TOO_EXPENSIVE, Listing
from tipoff.sources import SourceError
from tipoff.sources.page import plain_text

now = time.monotonic

ADDRESS = "https://catalog.shopify.com/api/ucp/mcp"
# Shopify's example profile, meant for trying things out. Host your own before sharing this widely.
PROFILE = "https://shopify.dev/ucp/agent-profiles/examples/2026-08-25/valid-with-capabilities.json"


class Catalog:
    def __init__(
        self,
        country: str,
        currency: str,
        transport: httpx2.BaseTransport | None = None,
        share_for: float = 0,
    ):
        """People who look for the same thing within `share_for` seconds share one search. Keep that well
        under 10 minutes. It stays in memory only."""
        self._country = country
        self._currency = currency
        self._share_for = share_for
        self._shared: dict[tuple, tuple[float, list[Listing]]] = {}
        self._lock = threading.Lock()
        self._client = httpx2.Client(
            transport=transport, timeout=20, headers={"accept": "application/json, text/event-stream"}
        )

    def search(self, query: str, max_price: int | None = None, condition: str = "any") -> list[Listing]:
        """The best matches, up to 20."""
        question = (" ".join(query.lower().split()), max_price, condition)
        with self._lock:
            oldest = now() - self._share_for
            self._shared = {asked: kept for asked, kept in self._shared.items() if kept[0] > oldest}
            if question in self._shared:
                return list(self._shared[question][1])
        found = self._search(query, max_price, condition)
        if self._share_for:
            with self._lock:
                self._shared[question] = (now(), found)
        return list(found)

    def _search(self, query: str, max_price: int | None, condition: str) -> list[Listing]:
        """Shopify sends the matches on two pages."""
        filters: dict = {"ships_to": {"country": self._country}, "available": True}
        if max_price:
            filters["price"] = {"max": max_price}
        if condition == "new":
            filters["condition"] = ["new"]
        question = {"query": query, "filters": filters}
        versions, next_page = self._ask("search_catalog", question)
        if next_page:
            more, _ = self._ask("search_catalog", question | {"pagination": {"cursor": next_page}})
            versions += more
        return _without_repeats([listing for listing, _ in _read_all(versions)])

    def look_up(self, links: list[str]) -> dict[str, Listing]:
        """How listings found earlier look now, by link. If one is missing, the catalog no longer has it."""
        question = {"ids": links, "filters": {"available": False}}  # sold-out ones too
        versions, _ = self._ask("lookup_catalog", question)
        return {
            link: listing for listing, version in _read_all(versions) for link in _asked_for(version, links)
        }

    def _ask(self, tool: str, question: dict) -> tuple[list[tuple[dict, dict]], str | None]:
        """Each product and version in the answer, and where the next page starts if there is one."""
        context = {"address_country": self._country, "currency": self._currency}
        arguments = {"meta": {"ucp-agent": {"profile": PROFILE}}, "catalog": question | {"context": context}}
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        try:
            response = self._client.post(ADDRESS, json=body)
            response.raise_for_status()
            answer = response.json()["result"]["structuredContent"]
            versions = [
                (product, version)
                for product in answer["products"]
                for version in product.get("variants") or []
            ]
            page = answer.get("pagination") or {}
            return versions, page.get("cursor") if page.get("has_next_page") else None
        except (httpx2.HTTPError, AttributeError, KeyError, TypeError, ValueError) as problem:
            raise SourceError("Shopify's product search isn't answering.") from problem


def _read_all(versions: list[tuple[dict, dict]]) -> list[tuple[Listing, dict]]:
    """Every listing that can be read, next to the data it came from."""
    listings = [
        (listing, version) for product, version in versions if (listing := _to_listing(product, version))
    ]
    if versions and not listings:
        # Said out loud, or a change in Shopify's format would look like "nothing found" forever.
        raise SourceError("Shopify's product search sent only listings that Tipoff can't read.")
    return listings


def _without_repeats(listings: list[Listing]) -> list[Listing]:
    """The same title at the same price in the same shop is one offer, however often it's listed."""
    offers: dict[tuple, Listing] = {}
    for item in listings:
        looks = (item.seller, item.title, item.price, item.currency)
        # Always the same one of them, or the next check would call another one new.
        offers[looks] = min(item, offers.get(looks, item), key=lambda one: one.id)
    return list(offers.values())


def _asked_for(version: dict, links: list[str]) -> list[str]:
    """Which of these links this listing is the answer to. Others from the same shop can come along."""
    inputs = version.get("inputs")
    if not isinstance(inputs, list):
        return []
    return [one["id"] for one in inputs if isinstance(one, dict) and one.get("id") in links]


def _to_listing(product: dict, version: dict) -> Listing | None:
    """Returns None for a listing that can't be used, so a damaged one doesn't hide the others."""
    try:
        return _read(product, version)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _read(product: dict, version: dict) -> Listing | None:
    price, link = version["price"], version["url"]
    if not _is_an_amount(price["amount"]) or not re.fullmatch("[A-Z]{3}", price["currency"]):
        return None
    if not link.startswith(("https://", "http://")):
        return None
    title = version.get("title") or product.get("title") or ""
    for option in version.get("options") or []:
        label = str(option.get("label") or "")
        if label and label != "Default Title" and label.lower() not in title.lower():
            title += f", {label}"
    condition = version.get("condition") or []
    description = (version.get("description") or product.get("description") or {}).get("plain") or ""
    full_price = (version.get("list_price") or {}).get("amount")
    return Listing(
        id=version["id"],
        title=title,
        price=price["amount"],
        currency=price["currency"],
        available=(version.get("availability") or {}).get("available", True),
        url=link,
        source="catalog",
        seller=(version.get("seller") or {}).get("name") or "",
        condition="unknown" if not condition else "new" if set(condition) == {"new"} else "used",
        description=plain_text(description)[:1500],
        full_price=full_price if _is_an_amount(full_price) else None,
        picture=_picture(version.get("media") or product.get("media")),
    )


def _picture(media) -> str:
    """The first photo, in a size that fits the page. An odd one is no reason to drop the listing."""
    for one in media if isinstance(media, list) else []:
        address = one.get("url") if isinstance(one, dict) and one.get("type") == "image" else None
        if isinstance(address, str) and address.startswith("https://"):
            if address.startswith("https://cdn.shopify.com/"):
                address += ("&" if "?" in address else "?") + "width=400"
            return address
    return ""


def _is_an_amount(paise) -> bool:
    return type(paise) is int and 0 < paise < TOO_EXPENSIVE  # isinstance would let True through
