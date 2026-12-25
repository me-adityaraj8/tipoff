"""What a deal looks like now.

You may open the page hours after a deal was found. By then the database has forgotten its price, because
Shopify lets apps keep prices for 10 minutes. So the deal is looked up again. That's also more useful than
the old price: it shows what the item costs today, or that it's gone.
"""

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from tipoff.models import Listing
from tipoff.sources import SourceError
from tipoff.sources.catalog import Catalog
from tipoff.store import Store

log = logging.getLogger("tipoff")

KEEP = timedelta(minutes=10)


class Look(NamedTuple):
    listing: Listing | None  # None if the shop took it down
    at: datetime


class DealsNow:
    def __init__(
        self, store: Store, catalog: Catalog, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ):
        self._store = store
        self._catalog = catalog
        self._clock = clock
        self._looks: dict[str, Look] = {}  # by link, and never in the database
        self._lock = threading.Lock()  # two open tabs shouldn't both ask

    def __call__(self, store: Store | None = None) -> dict[int, dict]:
        """The price, stock and picture of every deal that `store` hasn't marked as seen, by its number.

        A deal is left out if nothing is known, so the page never calls it sold out by mistake.
        """
        deals = (store or self._store).unread_deals()
        looks = self._look_up([deal["url"] for deal in deals if deal["source"] == "catalog"])
        now = {}
        for deal in deals:
            # Pages are visited at every check and Google searches are limited, so the last check has to do.
            if deal["source"] != "catalog":
                now[deal["id"]] = _as_last_seen(deal)
            elif look := looks.get(deal["url"]):
                now[deal["id"]] = _as_found(deal, *look)
        return now

    def forget_old(self) -> None:
        with self._lock:
            self._forget_old()

    def _look_up(self, links: list[str]) -> dict[str, Look]:
        with self._lock:
            self._forget_old()
            missing = [link for link in dict.fromkeys(links) if link not in self._looks]
            if missing:
                try:
                    found = self._catalog.look_up(missing)
                except SourceError as problem:
                    log.warning("Couldn't look at the deals again. %s", problem)
                else:
                    at = self._clock()
                    self._looks |= {link: Look(found.get(link), at) for link in missing}
            return dict(self._looks)

    def _forget_old(self) -> None:
        oldest = self._clock() - KEEP
        self._looks = {link: look for link, look in self._looks.items() if look.at > oldest}


def _as_found(deal: dict, listing: Listing | None, at: datetime) -> dict:
    if listing is None:
        return {"price": None, "currency": None, "available": False, "changed": True, "picture": "",
                "checked_at": at}  # fmt: skip
    return {
        "price": listing.price,
        "currency": listing.currency,
        "available": listing.available,
        "changed": listing.fingerprint != deal["fingerprint"],
        "picture": listing.picture,
        "checked_at": at,
    }


def _as_last_seen(deal: dict) -> dict:
    return {
        "price": deal["last_price"],
        "currency": deal["currency"],
        "available": deal["available"],
        "changed": deal["last_price"] != deal["price"],
        "picture": deal["picture"] or "",
        "checked_at": deal["checked_at"],
    }
