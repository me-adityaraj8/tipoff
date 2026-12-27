"""The second look: the shop's own page, the age of its web address, and prices elsewhere."""

from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import catalog_item, described, linked, listing, product_page

from tipoff.investigate import Investigator, compare_with_others
from tipoff.models import Decision, Detail, Evidence
from tipoff.steps import Steps

URL = "https://shop.example/iphone"
OLD, YOUNG = date(2015, 5, 1), date.today() - timedelta(days=200)


class Registry:
    """Knows since when each address exists. Everything else is old."""

    def __init__(self):
        self.since = {}

    def __call__(self, link):
        return next((day for part, day in self.since.items() if part in link), OLD)


@pytest.fixture
def registry():
    return Registry()


@pytest.fixture
def investigate(shops, registry):
    shops.pages[URL] = product_page("Apple iPhone 17 Pro 256GB", 80_000)
    investigator = Investigator(shops.catalog, shops.fetcher, registry)

    def one(watch=None, others=(), **changes):
        item = listing(**({"price": 80_000_00, "description": "Sealed, with a bill."} | changes))
        [case] = investigator(watch or described(), [item], [item, *others], {}, Steps()).cases
        return case

    return one


def big(price: int, shop="Poorvika", **changes):
    """The same phone at a big shop."""
    fields = {"id": shop, "url": f"https://{shop.lower()}.example/iphone", "seller": shop, "source": "shop"}
    return listing(**(fields | {"price": price} | changes))


def small(price: int, shop: str, **changes):
    return listing(
        **({"id": shop, "url": f"https://{shop}.example/a", "seller": shop, "price": price} | changes)
    )


def about(case, topic):
    return [(one.verdict, one.says) for one in case.evidence if one.about == topic]


# --- the shop's own page ------------------------------------------------------------


def test_the_shops_own_page_confirms_the_price(investigate):
    assert about(investigate(), "page") == [("yes", "Its own page shows the same price.")]


@pytest.mark.parametrize(
    ("page", "verdict", "says"),
    [
        (product_page("iPhone 17 Pro 256GB", 85_000), "no", "asks more"),
        (product_page("iPhone 17 Pro 256GB", 79_000), "yes", "even less"),
        (product_page("iPhone 17 Pro 256GB", 80_000, stock="OutOfStock"), "no", "sold out"),
        (product_page("iPhone 17 Pro 256GB (Refurbished)", 80_000), "no", "refurbished"),
        ("<h1>iPhone</h1>", "unknown", "couldn't read"),
    ],
    ids=["dearer", "cheaper", "sold out", "used after all", "unreadable"],
)
def test_a_page_that_says_something_else_counts(investigate, shops, page, verdict, says):
    shops.pages[URL] = page
    [(found, sentence)] = about(investigate(), "page")

    assert found == verdict
    assert says in sentence


def test_pages_that_were_just_read_are_not_opened_twice(investigate, shops):
    shops.pages.clear()

    assert about(investigate(source="shop", seller="Poorvika"), "page") == []


# --- the age of the address ---------------------------------------------------------


def test_the_age_of_the_web_address_is_named(investigate, registry):
    assert about(investigate(), "seller") == [("yes", "Its web address has existed since 2015.")]

    registry.since["shop.example"] = YOUNG
    assert about(investigate(), "seller") == [("careful", "Its web address is only 6 months old.")]

    registry.since["shop.example"] = None
    assert about(investigate(), "seller")[0][0] == "unknown"


def test_a_shop_without_its_own_address_is_worth_a_warning(investigate, shops):
    url = "https://asthravo.myshopify.com/iphone"
    shops.pages[url] = product_page("Apple iPhone 17 Pro 256GB", 80_000)

    assert about(investigate(url=url), "seller") == [("careful", "The shop has no web address of its own.")]


def test_a_young_shop_far_below_every_big_one_is_turned_down(investigate, registry):
    registry.since["shop.example"] = YOUNG
    cheap, normal = investigate(others=[big(95_000_00)]), investigate(others=[big(82_000_00)])

    assert cheap.problem.about == "seller"
    assert "6 months" in cheap.problem.says
    assert "Fake shops" in cheap.problem.says
    assert normal.problem is None


# --- prices elsewhere -----------------------------------------------------------------


def test_big_shops_are_the_yardstick(investigate):
    case = investigate(others=[big(95_000_00), big(99_900_00, "Apple"), big(97_000_00, "Croma")])
    assert about(case, "market") == [
        ("yes", "It's about 15% less than at Poorvika, the cheapest of 3 big shops.")
    ]

    same = investigate(others=[big(80_900_00)])
    assert about(same, "market") == [("yes", "It costs about the same as at Poorvika.")]


def test_a_small_shop_that_asks_more_than_a_big_one_is_no_deal(investigate):
    case = investigate(others=[big(76_000_00)])

    assert case.problem.says == "Poorvika, a big shop, sells it for less."


def test_between_big_shops_the_dearer_one_is_still_fine():
    watch, mine = described(), big(89_000_00, "Croma")
    [found] = compare_with_others(watch, mine, [mine, big(85_000_00)])

    assert (found.verdict, found.says) == ("careful", "Poorvika asks 4% less.")


def test_a_big_shop_only_counts_with_the_same_version_in_stock(investigate):
    others = [
        big(120_000_00, title="Apple iPhone 17 Pro 512GB"),
        big(95_000_00, "Croma", available=False),
        big(95_000_00, "Apple", title="Apple iPhone 17 256GB"),
        big(95_000_00, "Unicorn", title="Display unit iPhone 17 Pro 256GB"),
    ]

    assert "couldn't compare" in about(investigate(others=others), "market")[0][1]


def test_without_big_shops_the_usual_price_of_several_small_ones_counts(investigate, shops):
    shops.found = [
        catalog_item(price, seller={"name": f"Other {n}"}, url=f"https://{n}.example/a", id=str(n))
        for n, price in enumerate((99_900_00, 100_000_00, 101_000_00))
    ]
    assert about(investigate(), "market") == [
        ("yes", "It's about 20% less than the usual price at 3 other shops.")
    ]

    shops.found.pop()
    assert about(investigate(), "market")[0][0] == "unknown"
    shops.down = True  # a failed search is no reason to lose a deal
    assert investigate().problem is None


def test_less_than_half_of_what_others_ask_is_too_good_to_be_true(investigate, shops):
    shops.pages.clear()
    fine, fake = investigate(others=[big(160_000_00)]), investigate(others=[big(160_002_00)])

    assert fine.problem is None
    assert "fake" in fake.problem.says
    assert "fake" in investigate(price=49_999_00).problem.says  # half the limit, with nothing to compare


def test_a_lot_less_is_worth_a_check(investigate):
    [_, warning] = about(investigate(others=[big(107_000_00)]), "market")

    assert warning == ("careful", "It costs a lot less than elsewhere, so look twice.")


@pytest.mark.parametrize(
    ("seller", "url", "warns"),
    [
        ("The Apple Store.in", "https://theapplestore.in/x", True),  # a real one, and it isn't Apple
        ("sony-india-pvt-ltd", "https://shopatsc.example/x", True),
        ("Apple", "https://www.apple.com/in/x", False),
        ("Nike India", "https://www.nike.in/x", False),
        ("Pineapple Gadgets", "https://pineapple.example/x", False),
    ],
)
def test_a_name_that_sounds_like_the_brands_own_shop_is_pointed_out(investigate, seller, url, warns):
    says = [says for _, says in about(investigate(seller=seller, url=url), "seller")]

    assert any("sounds like" in one for one in says) is warns


def test_a_cheap_one_next_to_a_dearer_one_in_the_same_shop_is_odd():
    # A real shop sold "iPhone 17 256GB" next to "iPhone 17 256GB (BOX PACK)", which cost much more.
    plain = small(75_000_00, "ph")
    boxed = small(89_000_00, "ph", id="boxed", title="Apple iPhone 17 Pro 256GB (BOX PACK)")
    another_size = small(110_000_00, "ph", id="512", title="Apple iPhone 17 Pro 512GB")

    def odd(item, *offers):
        found = compare_with_others(described(), item, [item, *offers])
        return any("same shop" in one.says for one in found if one.verdict == "careful")

    assert odd(plain, boxed)
    assert not odd(boxed, plain)
    assert not odd(plain, another_size)
    assert not odd(plain, small(79_000_00, "ph", id="blue"))  # colours differ a little


# --- which listings get a second look ---------------------------------------------------


@pytest.fixture
def look(shops, registry):
    def at(items, watch=None, found=None, histories=None):
        investigator = Investigator(shops.catalog, shops.fetcher, registry)
        at.steps = Steps()
        return investigator(watch or described(), items, found or items, histories or {}, at.steps)

    return at


def prices(cases, good=True):
    return [case.listing.price for case in cases if (case.problem is None) == good]


def test_three_good_ones_are_enough_for_one_check(look):
    items = [small(price * 1000_00, f"s{price}") for price in (90, 70, 80, 60, 95)]
    wrong = small(75_000_00, "wrong", title="Case for iPhone 17 Pro 256GB")
    found = look([*items, wrong])

    assert prices(found.cases) == [60_000_00, 70_000_00, 80_000_00]
    assert [case.listing for case in found.cases if case.problem] == [wrong]
    assert found.later == 2


def test_after_a_fake_the_next_one_gets_its_turn(look, registry):
    registry.since |= {"s60": YOUNG, "s70": YOUNG}
    items = [small(price * 1000_00, f"s{price}") for price in (60, 70, 80, 82, 85, 88)]
    found = look([*items], found=[*items, big(95_000_00)])

    assert prices(found.cases) == [80_000_00, 82_000_00, 85_000_00]
    assert prices(found.cases, good=False) == [60_000_00, 70_000_00]
    assert found.later == 1


def test_every_big_shop_counts_without_a_visit(look):
    items = [big(price * 1000_00, f"Shop{price}") for price in (90, 91, 92, 93)]

    assert len(prices(look(items).cases)) == 4


def test_a_page_is_only_opened_when_everything_else_is_fine(look, shops, registry):
    registry.since["shop.example"] = YOUNG
    item = listing(price=70_000_00)
    shops.pages[URL] = product_page("iPhone 17 Pro 256GB", 99_000)
    [case] = look([item], found=[item, big(95_000_00)]).cases

    assert case.problem.about == "seller"
    assert about(case, "page") == []


def test_when_nothing_fits_nobody_is_asked(look, shops):
    look([small(75_000_00, "wrong", title="Case for iPhone 17 Pro 256GB")])

    assert shops.asked == []
    assert look.steps.all == []


def test_a_page_they_chose_needs_no_second_look(look):
    lamp = listing(title="Desk lamp", source="page", price=1_500_00)
    before = [{"price": 2_000_00, "available": True, "seen_at": datetime.now(UTC)}]
    [case] = look([lamp], watch=linked(), histories={lamp.url: before}).cases

    assert case.problem is None
    assert not {"page", "market", "seller"} & {one.about for one in case.evidence}
    assert about(case, "history") == [("yes", "It's 25% under its usual price, ₹2,000.")]


def test_the_step_says_what_was_done(look, shops):
    shops.pages[URL] = product_page("iPhone 17 Pro 256GB", 95_000)
    look([listing()])

    [step] = look.steps.all
    assert (step["about"], step["says"]) == ("verify", "1 of 1 passed. Compared prices, and opened 1 page")


# --- the AI may overrule a title, but not a fact ------------------------------------------


def approved(item):
    doubt = Evidence("product", "no", "The title doesn't mention “pro”.")
    return Decision(item, True, "It's the Pro.", "openai/gpt-oss-120b", evidence=(doubt,))


def test_a_title_that_the_ai_accepts_still_gets_a_second_look(shops, registry):
    investigator = Investigator(shops.catalog, shops.fetcher, registry)
    shops.pages[URL] = product_page("iPhone 17 Pro 256GB", 99_000)
    [refused] = investigator.double_check(described(), [approved(listing(price=80_000_00))], [])
    assert (refused.good, refused.judged_by) == (False, "rules")
    assert "asks more" in refused.reason

    shops.pages[URL] = product_page("iPhone 17 Pro 256GB", 80_000)
    [accepted] = investigator.double_check(described(), [approved(listing(price=80_000_00))], [])
    assert (accepted.good, accepted.reason) == (True, "It's the Pro.")
    assert "no" not in {one.verdict for one in accepted.evidence}


def test_a_claimed_discount_is_checked_against_other_shops():
    item = listing(price=80_000_00, full_price=120_000_00)
    found = compare_with_others(described(), item, [item, big(80_900_00)])

    assert [one.verdict for one in found] == ["yes", "careful"]
    assert "others ask that too" in found[1].says


def test_the_sentences_never_name_a_price_from_the_catalog(investigate):
    case = investigate(
        described(details=[Detail(name="Storage", value="256 GB")]),
        others=[big(95_000_00), big(90_000_00, "Croma")],
    )

    assert not any("₹" in one.says or "80,000" in one.says for one in case.evidence)
