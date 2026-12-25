"""What code can tell from a listing itself, before anyone opens a page or asks an AI.

Each check writes down what it found, good or bad. The person sees these as the reasons for a decision, so
they are whole sentences. They're kept, and Shopify doesn't let apps keep prices, so none of them names one.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from tipoff.matching import compare, says_used
from tipoff.models import Evidence, Listing, Watch

UNBOXED = re.compile(r"\bunboxed\b", re.I)
PART_PAYMENT = re.compile(r"\b(emi|instal?lments?|per month|monthly|down ?payment|booking amount)\b", re.I)
TRADE_IN = re.compile(
    r"\btrade-? ?in\b|\bexchange (?:bonus|value|price|offer)\b"
    r"|\b(?:with|after|on) (?:an? )?exchange\b(?! (?:or|and) (?:return|refund))",
    re.I,
)

PERIOD = r"(\d+|one|two|three|six|twelve)[\s-]*(day|week|month|mth|year|yr)s?"
WARRANTY = re.compile(  # "6 months shop warranty", or "Warranty: 6 months"
    rf"\b{PERIOD}(?:\s+(?!and\b|return|\d)[\w']+){{0,3}}\s+warranty\b"
    rf"|\bwarranty(?:\s+period)?\s*(?::|-|–|of|for|is)\s*{PERIOD}",
    re.I,
)
NO_WARRANTY = re.compile(r"\b(?:no|without)\s+(?:[\w']+\s+){0,2}warranty\b", re.I)
IN_MONTHS = {"day": 1 / 30, "week": 1 / 4, "month": 1, "mth": 1, "year": 12, "yr": 12}
NUMBERS = {"one": 1, "two": 2, "three": 3, "six": 6, "twelve": 12}


@dataclass(frozen=True)
class Case:
    """A listing, and everything that's known about it."""

    listing: Listing
    evidence: tuple[Evidence, ...] = ()

    @property
    def problem(self) -> Evidence | None:
        """The first thing that rules it out."""
        return next((one for one in self.evidence if one.verdict == "no"), None)

    @property
    def is_settled(self) -> bool:
        """Facts settle it. Whether a title means the same item is a question that an AI may answer better."""
        return any(one.verdict == "no" and one.about != "product" for one in self.evidence)

    def with_more(self, evidence: Iterable[Evidence]) -> "Case":
        return replace(self, evidence=(*self.evidence, *evidence))


def from_listing(watch: Watch, item: Listing) -> list[Evidence]:
    """Is it the right item, new, within the limit and in stock, and is there anything odd about it?"""
    if watch.url:
        found = [Evidence("product", "yes", "It's the page you chose.")]
    else:
        found = compare(watch, item.title, item.seller, item.description)
    found += [_condition(watch, item), *_payment(watch, item), *_price(watch, item)]
    found.append(
        Evidence("stock", "yes", "It's in stock.")
        if item.available
        else Evidence("stock", "no", "It's sold out.")
    )
    return found + _seller(watch, item)


def _condition(watch: Watch, item: Listing) -> Evidence:
    # "Unboxed" only counts in a title. Some shops unbox a new phone when they hand it over.
    words = says_used(f"{item.title} {item.description}")
    if not words and (found := UNBOXED.search(item.title)):
        words = found[0].lower()
    if words or item.condition == "used":
        if watch.condition == "any":
            return Evidence("condition", "careful", "It's second-hand.")
        said = f"It says “{words}”" if words else "The shop says it's second-hand"
        return Evidence("condition", "no", f"{said}, and you want a new one.")
    if item.condition == "new" or watch.condition == "any":
        return Evidence("condition", "yes", "It's new.")
    return Evidence("condition", "unknown", "The shop doesn't say whether it's new.")


def _payment(watch: Watch, item: Listing) -> list[Evidence]:
    # On a page they chose, or at a big shop, "EMI available" is only an offer.
    words = item.title if watch.url or item.source == "shop" else f"{item.title} {item.description}"
    if found := PART_PAYMENT.search(words):
        says = f"It says “{found[0].lower()}”, so this may not be the full price."
    elif found := TRADE_IN.search(words):
        says = f"It says “{found[0].lower()}”, so you may have to trade something in."
    else:
        return []
    return [Evidence("payment", "no", says)]


def _price(watch: Watch, item: Listing) -> list[Evidence]:
    if item.currency != watch.currency:
        return [Evidence("price", "no", f"Its price is in {item.currency}, not in {watch.currency}.")]
    if watch.target_price is None or item.price is None:
        return []
    if item.price > watch.target_price:
        return [Evidence("price", "no", "It costs more than your limit.")]
    percent = round(100 * (1 - item.price / watch.target_price))
    if item.price == watch.target_price:
        says = "It's exactly your limit."
    elif percent < 1 or (item.source == "catalog" and percent < 10):
        says = "It's within your limit."
    else:
        says = f"It's {'well' if item.source == 'catalog' else f'{percent}%'} under your limit."
    return [Evidence("price", "yes", says)]


def _seller(watch: Watch, item: Listing) -> list[Evidence]:
    if item.source == "shop":
        return [Evidence("seller", "yes", f"{item.seller} is a big shop I know.")]
    if watch.url:
        return []
    found = []
    if watch.sellers == "known":
        found.append(Evidence("seller", "no", "You only want big shops, and I don't know this one."))
    if not item.description.strip():
        found.append(Evidence("seller", "careful", "The shop doesn't describe it."))
    elif warranty := _short_warranty(item.description):
        found.append(Evidence("seller", "careful", warranty))
    return found


def _short_warranty(description: str) -> str | None:
    periods = []
    for found in WARRANTY.finditer(description):
        number, unit = (part.lower() for part in found.groups() if part)
        periods.append((NUMBERS.get(number) or int(number), {"mth": "month", "yr": "year"}.get(unit, unit)))
    if not periods:
        found = NO_WARRANTY.search(description)
        return f"It says “{found[0].lower()}”." if found else None
    count, unit = max(periods, key=lambda period: period[0] * IN_MONTHS[period[1]])
    if count * IN_MONTHS[unit] >= 12:
        return None
    return f"The warranty is only {count} {unit}{'' if count == 1 else 's'}."
