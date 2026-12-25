"""When is a price news, and when is a drop a real one?

Shops change prices all day, often by very little, and some raise one first to lower it later. So Tipoff
compares with what it has seen itself, and stays quiet about small changes.
"""

from datetime import UTC, datetime, timedelta
from statistics import median

from tipoff.models import Evidence, Listing, Watch, format_money

USUAL_DAYS = timedelta(days=90)
A_DROP = 0.05  # under the usual price
A_RECORD = 0.02  # under the lowest price so far
LOWER_AGAIN = 0.02  # than the price you've already heard about
LEVELS = 20  # steps of 5%
ENOUGH_LOOKS = 5  # with fewer, "usually" and "the lowest price" mean little


def usual_price(history: list[dict]) -> int | None:
    """What it costs most of the time: the middle one of all prices seen in the last 90 days."""
    prices = _prices(history)
    return int(median(prices)) if prices else None


def lowest_price(history: list[dict]) -> int | None:
    return min(_prices(history), default=None)


def is_a_real_drop(price: int, history: list[dict]) -> bool:
    before = _prices(history)
    if not before:
        return False
    return price <= usual_price(history) * (1 - A_DROP) or price <= lowest_price(history) * (1 - A_RECORD)


def is_wanted_price(watch: Watch, item: Listing, history: list[dict]) -> bool:
    if item.price is None or (watch.query and watch.target_price is None):
        return True  # an event found by its name. That it's there is news already
    if watch.target_price is not None:
        return item.price <= watch.target_price
    if not history:
        return False  # first look at this page, so there's nothing to compare with
    return not history[-1]["available"] or is_a_real_drop(item.price, history)


def is_news(watch: Watch, item: Listing, told: list[dict]) -> bool:
    """Whether to tell them, after what they've been told: only a clearly lower price is news again."""
    # For someone who wants to fly on a day, every flight is an answer to the same question.
    before = [row for row in told if item.kind == "flight" or row["offer_id"] == item.offer]
    if not before:
        return True
    if item.source == "catalog":
        levels = [row["level"] for row in before]
        return None in levels or (level(item, watch.target_price) or 0) > max(levels)
    prices = [row["price"] for row in before]
    return None not in [*prices, item.price] and item.price <= min(prices) * (1 - LOWER_AGAIN)


def level(item: Listing, limit: int | None) -> int | None:
    """How far under the limit, in steps of 5%. A rough idea that may be kept when a price may not."""
    if item.source != "catalog" or not limit or not item.price:
        return None
    return int(LEVELS * (limit - item.price) / limit)


def from_history(item: Listing, history: list[dict]) -> list[Evidence]:
    """What the prices seen on this page before say about today's."""
    before = _prices(history)
    if not history or item.price is None:
        return []
    found = []
    if not history[-1]["available"]:
        found.append(Evidence("history", "yes", "It's back in stock."))
    if not before:
        return found
    usual, last = usual_price(history), before[-1]
    percent = round(100 * (1 - item.price / usual))
    if item.price <= usual * (1 - A_DROP):
        says = f"It's {percent}% under its usual price, {format_money(usual, item.currency)}."
        found.append(Evidence("history", "yes", says))
    elif item.price < last:
        says = f"It was {format_money(last, item.currency)} when I last looked."
        found.append(Evidence("history", "yes", says))
    elif item.price >= usual * (1 + A_DROP) and len(before) >= ENOUGH_LOOKS:
        says = f"It usually costs less: {format_money(usual, item.currency)}."
        found.append(Evidence("history", "careful", says))
    if item.price < min(before) and len(before) >= ENOUGH_LOOKS:
        found.append(Evidence("history", "yes", "It's the lowest price I've seen there."))
    return found


def _prices(history: list[dict]) -> list[int]:
    """The prices it could be bought for lately."""
    oldest = datetime.now(UTC) - USUAL_DAYS
    return [row["price"] for row in history if row["available"] and row["price"] and _day(row) > oldest]


def _day(row: dict) -> datetime:
    seen_at = row["seen_at"]
    return datetime.fromisoformat(seen_at) if isinstance(seen_at, str) else seen_at
