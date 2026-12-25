"""A first look at what something costs, before anyone watches it.

The page shows this while a person decides how much they'd pay. Nothing here is saved.
"""

import queue
import threading
from collections.abc import Iterator
from copy import deepcopy
from statistics import median

from tipoff.evidence import Case, from_listing
from tipoff.finder import Finder
from tipoff.models import Listing, NewWatch
from tipoff.steps import Steps

TOO_CHEAP = 0.7  # of the usual price. Real new things are rarely 30% off everywhere else
ROUND = [(100_000, 1000), (10_000, 500), (1_000, 50), (100, 10)]  # from this price on, to steps of that


class Preview:
    def __init__(self, find: Finder):
        self._find = find

    def __call__(self, watch: NewWatch, steps: Steps | None = None) -> list[Listing]:
        """The offers that fit, cheapest first, and only the best one of each shop."""
        found = [item for item in self._find(watch, steps or Steps()).listings if item.price]
        best: dict[str, Listing] = {}
        for item in sorted(found, key=lambda item: item.price):
            if item.seller not in best and not Case(item, tuple(from_listing(watch, item))).problem:
                best[item.seller] = item
        return list(best.values())

    def live(self, watch: NewWatch) -> Iterator[dict]:
        """The same, as it happens: {"steps": …} after every step, and {"offers": …, "limits": …} at last."""
        news: queue.SimpleQueue = queue.SimpleQueue()

        def look() -> None:
            try:
                news.put(self(watch, Steps(lambda steps: news.put({"steps": deepcopy(steps)}))))
            except Exception as problem:
                news.put(problem)

        # A thread of its own, so that someone who leaves in the middle doesn't have to be waited for.
        threading.Thread(target=look, daemon=True).start()
        while isinstance(event := news.get(), dict):
            yield event
        if isinstance(event, Exception):
            raise event
        usual = _usual(event)
        offers = [_as_offer(item, too_cheap=item.price < TOO_CHEAP * usual) for item in event]
        offers.sort(key=lambda offer: offer["too_cheap"])  # nobody has checked them, so those come last
        yield {"offers": offers, "limits": suggest_limits(usual)}


def suggest_limits(price: int | None) -> list[int]:
    """Two round prices to wait for: about 5% and about 10% less than now."""
    rupees = (price or 0) / 100
    step = next((step for least, step in ROUND if rupees >= least), None)
    return [round(rupees * part / step) * step * 100 for part in (0.95, 0.9)] if step else []


def _usual(offers: list[Listing]) -> int | None:
    """What it costs now. One very cheap small shop says little, so big shops count first."""
    if big := [item.price for item in offers if item.source == "shop"]:
        return min(big)
    return int(median(item.price for item in offers)) if offers else None


def _as_offer(item: Listing, too_cheap: bool) -> dict:
    return {
        "shop": item.seller,
        "known": item.source == "shop",
        "too_cheap": too_cheap,
        "title": item.title,
        "price": item.price,
        "currency": item.currency,
        "url": item.url,
        "picture": item.picture,
    }
