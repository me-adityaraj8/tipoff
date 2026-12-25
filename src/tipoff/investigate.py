"""The second look at listings that could become an alert.

A search result is only a claim. So before anyone is interrupted, Tipoff compares the price with what other
shops ask, looks up how long the shop's web address has existed, and opens the listing's own page. Pages are
visited last and only for a few listings per check, the cheapest first, because most drop out before that.
"""

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from statistics import median

from tipoff.ages import own_address
from tipoff.drops import from_history
from tipoff.evidence import Case, from_listing
from tipoff.matching import compare, says_used, sizes
from tipoff.models import Decision, Evidence, Listing, Watch
from tipoff.sources import SourceError
from tipoff.sources.catalog import Catalog
from tipoff.sources.fetch import Fetcher
from tipoff.sources.page import read_listing
from tipoff.steps import Steps

ENOUGH_DEALS = 3  # from small shops, in one check. More of them wait for the next one
MOST_VISITS = 6  # to small shops, in one check
ENOUGH_SHOPS = 3  # with fewer small ones, "the usual price" means little
YOUNG = 365  # days
A_LOT_LESS = 25  # percent
BRANDS = re.compile(  # names that small shops like to borrow
    r"\b(apple|samsung|sony|oneplus|google|xiaomi|realme|oppo|vivo|motorola|nike|adidas|puma|reebok|asics|"
    r"skechers|lenovo|dell|asus|acer|hp|lg|bose|jbl|dyson|philips|canon|nikon|nintendo|lego)\b",
    re.I,
)


@dataclass(frozen=True)
class Investigation:
    cases: list[Case]
    offers: list[Listing]  # what the prices were compared with
    later: int = 0  # how many are left for the next check


class Investigator:
    def __init__(self, catalog: Catalog, fetcher: Fetcher, age_of: Callable[[str], date | None]):
        self._catalog = catalog
        self._fetcher = fetcher
        self._age_of = age_of

    def __call__(
        self,
        watch: Watch,
        new: list[Listing],
        found: list[Listing],
        histories: dict[str, list[dict]],
        steps: Steps,
    ) -> Investigation:
        """`new` is what hasn't been judged yet, `found` everything that this check found, and `histories`
        the prices seen before on each page."""
        if watch.kind != "shopping":
            return Investigation([Case(item) for item in new], [])
        cases = [
            Case(item, (*from_listing(watch, item), *from_history(item, histories.get(item.url, []))))
            for item in new
        ]
        fine = [case for case in cases if not case.problem]
        if watch.url or not fine:
            return Investigation(cases, [])

        with steps.step("verify", f"Taking a second look at {len(fine)} of them") as step:
            offers = self._offers_to_compare(watch, found)
            compared = [case.with_more(compare_with_others(watch, case.listing, offers)) for case in fine]
            compared.sort(key=lambda case: case.listing.price)
            waiting = [case for case in compared if not case.problem and case.listing.source != "shop"]
            checked = [case for case in compared if case not in waiting]
            visits = passed = 0
            with ThreadPoolExecutor(ENOUGH_DEALS) as pool:
                while waiting and passed < ENOUGH_DEALS and visits < MOST_VISITS:
                    size = min(ENOUGH_DEALS - passed, MOST_VISITS - visits)
                    batch, waiting = waiting[:size], waiting[size:]
                    batch = list(pool.map(lambda case: self._visit(watch, case, offers), batch))
                    visits += len(batch)
                    passed += sum(not case.problem for case in batch)
                    checked += batch
            step["says"] = _summary(checked, visits)
        unfit = [case for case in cases if case.problem]
        return Investigation(checked + unfit, offers, later=len(waiting))

    def double_check(self, watch: Watch, decisions: list[Decision], offers: list[Listing]) -> list[Decision]:
        """The AI may approve a listing whose title looked wrong. Its facts still have to be right."""
        return [
            self._after_all(watch, decision, offers)
            if decision.good and Case(decision.listing, decision.evidence).problem
            else decision
            for decision in decisions
        ]

    def _after_all(self, watch: Watch, decision: Decision, offers: list[Listing]) -> Decision:
        accepted = Evidence("product", "yes", "The title looked wrong, but the AI says it's the right item.")
        evidence = [one for one in decision.evidence if one.verdict != "no"]
        case = Case(decision.listing, (accepted, *evidence))
        case = self._visit(watch, case.with_more(compare_with_others(watch, case.listing, offers)), offers)
        if case.problem:
            return Decision(case.listing, False, case.problem.says, "rules", evidence=case.evidence)
        return replace(decision, evidence=case.evidence)

    def _offers_to_compare(self, watch: Watch, found: list[Listing]) -> list[Listing]:
        """Big shops are the best yardstick. Without one, small shops have to do, at any price: the search
        for this watch left out what's over the limit."""
        if watch.sellers == "known" or any(item.source == "shop" and item.available for item in found):
            return found
        try:
            return [*found, *self._catalog.search(watch.search_words, condition=watch.condition)]
        except SourceError:
            return found  # judging without comparing beats losing the deal

    def _visit(self, watch: Watch, case: Case, offers: list[Listing]) -> Case:
        item = case.listing
        case = case.with_more([self._its_address(watch, item, offers), *_borrowed_name(item)])
        return case if case.problem else case.with_more([self._its_own_page(watch, case.listing)])

    def _its_own_page(self, watch: Watch, item: Listing) -> Evidence:
        try:
            page = read_listing(self._fetcher.get(item.url), item.url)
        except SourceError:
            return Evidence("page", "unknown", "I couldn't read its own page to double-check.")
        if not page.available:
            return Evidence("page", "no", "Its own page says it's sold out.")
        if watch.condition == "new" and (used := says_used(f"{page.title} {page.description}")):
            return Evidence("page", "no", f"Its own page says “{used}”, and you want a new one.")
        if page.currency != item.currency or page.price is None:
            return Evidence("page", "unknown", "Its own page shows a price in another currency.")
        if page.price > item.price * 1.01:
            return Evidence("page", "no", "Its own page asks more than the search said.")
        if page.price < item.price * 0.99:
            return Evidence("page", "yes", "Its own page asks even less than the search said.")
        return Evidence("page", "yes", "Its own page shows the same price.")

    def _its_address(self, watch: Watch, item: Listing, offers: list[Listing]) -> Evidence:
        """Young shops with very low prices are often fake. Either one alone is only worth a warning."""
        if own_address(item.url) is None:
            return Evidence("seller", "careful", "The shop has no web address of its own.")
        since = self._age_of(item.url)
        if since is None:
            return Evidence("seller", "unknown", "I couldn't find out how old its web address is.")
        days = (date.today() - since).days
        if days >= YOUNG:
            return Evidence("seller", "yes", f"Its web address has existed since {since.year}.")
        says = f"Its web address is only {_how_long(days)} old"
        big = [offer.price for offer in _rivals(watch, item, offers) if offer.source == "shop"]
        if big and item.price <= min(big) * 0.9:
            says += ", and it asks far less than any big shop. Fake shops look like that."
            return Evidence("seller", "no", says)
        return Evidence("seller", "careful", f"{says}.")


def _borrowed_name(item: Listing) -> list[Evidence]:
    brand, address = BRANDS.search(item.seller), own_address(item.url) or ""
    if not brand or address.split(".")[0] == brand[0].lower():
        return []
    name = brand[0].capitalize() if brand[0].islower() else brand[0]
    says = f"Its name sounds like {name}'s own shop"
    return [
        Evidence("seller", "careful", f"{says}, but its address is {address}." if address else f"{says}.")
    ]


def _summary(checked: list[Case], visits: int) -> str:
    passed = sum(not case.problem for case in checked)
    says = f"{passed} of {len(checked)} passed. Compared prices"
    if visits:
        says += f", and opened {visits} page{'' if visits == 1 else 's'}"
    return says


# --- prices elsewhere ---------------------------------------------------------------


def compare_with_others(watch: Watch, item: Listing, offers: list[Listing]) -> list[Evidence]:
    """Is it cheap, and is it too cheap?

    The prices of small shops come from Shopify, which doesn't let apps keep them. So the sentences say how
    much less it is in percent, and roughly.
    """
    return [*_elsewhere(watch, item, offers), *_odd_in_its_own_shop(watch, item, offers)]


def _elsewhere(watch: Watch, item: Listing, offers: list[Listing]) -> list[Evidence]:
    rivals = _rivals(watch, item, offers)
    big = sorted((offer for offer in rivals if offer.source == "shop"), key=lambda offer: offer.price)
    small = _believable(watch, [offer.price for offer in rivals if offer.source != "shop"])
    if big:
        usual, where = big[0].price, f"at {big[0].seller}"
        if len(big) > 1:
            where += f", the cheapest of {len(big)} big shops"
    elif len(small) >= ENOUGH_SHOPS:
        usual, where = median(small), f"the usual price at {len(small)} other shops"
    elif watch.target_price and item.price < watch.target_price / 2:
        return [_market("no", "It's under half your limit, so it may be a part payment, a spare or a fake.")]
    else:
        return [_market("unknown", "I couldn't compare it with enough other shops.")]

    less = 100 * (1 - item.price / usual)
    if less > 50:
        return [_market("no", "Others ask more than twice as much, so it may be a fake or a mistake.")]
    if big and less <= -1:
        if item.source != "shop":
            return [_market("no", f"{big[0].seller}, a big shop, sells it for less.")]
        return [_market("careful", f"{big[0].seller} asks {round(100 * (1 - usual / item.price))}% less.")]
    if less <= -3:
        cheaper = sum(price < item.price for price in small)
        return [_market("careful", f"{cheaper} of {len(small)} other shops ask less.")]
    if less < 3:
        found = [_market("yes", f"It costs about the same as {where}.")]
        if item.full_price and item.full_price >= item.price * 1.2:
            found.append(_market("careful", "The shop calls it a big discount, but others ask that too."))
        return found
    amount = f"{round(less)}%" if item.source == "shop" else f"about {max(5, 5 * round(less / 5))}%"
    found = [_market("yes", f"It's {amount} less than {where}.")]
    if less >= A_LOT_LESS:
        found.append(_market("careful", "It costs a lot less than elsewhere, so look twice."))
    return found


def _odd_in_its_own_shop(watch: Watch, item: Listing, offers: list[Listing]) -> list[Evidence]:
    """A shop that asks more for one that sounds the same has a reason. The cheap one may be opened."""
    for offer in offers:
        if (
            offer.seller == item.seller
            and item.source != "shop"
            and offer.available
            and offer.currency == item.currency
            and (offer.price or 0) >= item.price * 1.1
            and _is_the_same(watch, item, offer)
        ):
            return [_market("careful", "The same shop sells one like it for more, so ask what's different.")]
    return []


def _is_the_same(watch: Watch, item: Listing, offer: Listing) -> bool:
    size, other = set(sizes(item.title).storage), set(sizes(offer.title).storage)
    return (
        (not size or not other or size == other)
        and is_used(offer) == is_used(item)
        and all(one.verdict != "no" for one in compare(watch, offer.title, offer.seller))
    )


def _market(verdict: str, says: str) -> Evidence:
    return Evidence("market", verdict, says)


def _rivals(watch: Watch, item: Listing, offers: list[Listing]) -> list[Listing]:
    """The best offer of each other shop for the same thing: same model, version and condition."""
    best: dict[str, Listing] = {}
    for offer in offers:
        if (
            offer.seller != item.seller
            and offer.available
            and offer.currency == item.currency
            and offer.price is not None
            and (offer.seller not in best or offer.price < best[offer.seller].price)
            and _is_the_same(watch, item, offer)
        ):
            best[offer.seller] = offer
    return list(best.values())


def _believable(watch: Watch, prices: list[int]) -> list[int]:
    """A search can find more cheap copies than real ones. So prices under half the limit only count as
    normal if nobody asks more, which means that the limit was set far too high."""
    return [price for price in prices if price >= (watch.target_price or 0) / 2] or prices


def is_used(item: Listing) -> bool:
    return item.condition == "used" or says_used(f"{item.title} {item.description}") is not None


def _how_long(days: int) -> str:
    months = days // 30
    if months < 1:
        return f"{days} day{'' if days == 1 else 's'}"
    return f"{months} month{'' if months == 1 else 's'}"
