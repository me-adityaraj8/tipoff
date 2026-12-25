"""Judging flights, hotels and events without AI."""

import re

from tipoff.models import Decision, Listing, Watch, format_day, format_length, format_money

LONG_WAIT = 4 * 60  # minutes between two flights
WELL_RATED = 3.5
ENOUGH_GUESTS = 20  # with fewer, a rating means little
RESELLER = re.compile(r"viagogo|stubhub|vividseats|seatgeek|ticombo", re.I)


def judge_trip(watch: Watch, listings: list[Listing], history: list[dict]) -> list[Decision]:
    if watch.kind == "flight":
        before = [row["price"] for row in history if row["price"]]
        cheapest = min((item.price for item in listings if not is_slow(item)), default=0)
        record = cheapest if len(before) >= 5 and cheapest < min(before) else None
        return [_flight(item, is_record=item.price == record) for item in listings]
    if watch.kind == "hotel":
        return [_hotel(item) for item in listings]
    return [_event(watch, item, history) for item in listings]


def is_slow(item: Listing) -> bool:
    """Far slower than the fastest flight that day, so most people wouldn't take it for a lower price."""
    minutes, fastest = item.facts.get("minutes", 0), item.facts.get("fastest", 0)
    return minutes > 2.5 * fastest and minutes > fastest + 6 * 60


def _flight(item: Listing, is_record: bool) -> Decision:
    if is_slow(item):
        length, fastest = format_length(item.facts["minutes"]), format_length(item.facts["fastest"])
        return Decision(item, False, f"It takes {length}, and other flights take {fastest}.", "rules")

    usual = item.facts.get("usual")
    percent = round(100 * (1 - item.price / usual)) if usual else 0
    if percent >= 3:
        reason = f"It's {percent}% less than this trip usually costs."
    elif usual:
        reason = "It's within your price, and about what this trip usually costs."
    else:
        reason = "It's within your price."
    if is_record:
        reason += " This is the lowest fare I've seen."

    doubts = []
    if (wait := item.facts.get("longest wait", 0)) >= LONG_WAIT:
        doubts.append(f"You wait {format_length(wait)} between flights.")
    if "baggage for a fee" in item.description:
        doubts.append("Checked baggage costs extra.")
    return Decision(item, True, reason, "rules", " ".join(doubts))


def _hotel(item: Listing) -> Decision:
    rating, guests = item.facts.get("rating"), item.facts.get("reviews", 0)
    if rating and rating < WELL_RATED:
        return Decision(item, False, f"Guests give it only {rating} out of 5.", "rules")
    deal = re.match(r"(\d+)% less than usual", str(item.facts.get("deal")))
    if deal:
        reason = f"It's {deal[1]}% less than this hotel usually costs."
    elif rating:
        reason = f"It's within your price, and guests give it {rating} out of 5."
    else:
        reason = "It's within your price."
    doubt = ""
    if not rating or not guests:
        doubt = "Nobody has rated it yet."
    elif guests < ENOUGH_GUESTS:
        doubt = f"Only {guests} guest{' has' if guests == 1 else 's have'} rated it."
    return Decision(item, True, reason, "rules", doubt)


def _event(watch: Watch, item: Listing, history: list[dict]) -> Decision:
    last = history[-1] if history else None
    if item.price is None:
        reason = "I found this event."
    elif last and last["available"] and last["price"] and last["price"] > item.price:
        reason = f"Tickets were {format_money(last['price'], item.currency)} when I last looked."
    elif last and not last["available"] or not watch.target_price:
        reason = "Tickets are on sale now."
    else:
        reason = "Tickets are on sale within your price."
    starts, where = item.facts.get("starts"), item.facts.get("where")
    when = ([f"on {format_day(starts)}"] if starts else []) + ([f"at {where}"] if where else [])
    if when:
        reason += f" It's {' '.join(when)}."
    if item.price and (ticket := item.facts.get("ticket")):
        reason += f" The cheapest ticket is “{ticket}”."

    doubts = []
    if item.price is None:
        doubts.append("I couldn't read the ticket price, so look at the page.")
    if RESELLER.search(f"{item.seller} {item.url}"):
        doubts.append("This site resells tickets, often for more.")
    return Decision(item, True, reason, "rules", " ".join(doubts))
