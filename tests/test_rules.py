"""What gets through without AI: the evidence, the second look and the rules together.

They're also what the AI is measured against.
"""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import catalog_item, described, linked, listing

from tipoff.rules import RuleJudge
from tipoff.steps import Steps


@pytest.fixture
def judge(shops):
    def decide(watch, listings, history):
        histories = {item.url: history for item in listings}
        looked = shops.investigator()(watch, listings, listings, histories, Steps())
        return RuleJudge()(watch, looked.cases, history)

    return decide


@pytest.fixture
def decide(judge):
    """Judge one listing for someone who wants a new iPhone 17 Pro 256GB for ₹1,00,000 or less."""

    def one(watch=None, **changes):
        [decision] = judge(watch or described(), [listing(**changes)], [])
        return decision

    return one


def other_shops(*prices: int, **changes) -> list[dict]:
    """What the search finds when there's no price limit."""
    return [
        catalog_item(price, **({"seller": {"name": f"Other Shop {number}"}} | changes))
        for number, price in enumerate(prices, start=1)
    ]


# --- words ----------------------------------------------------------------------


def test_a_matching_new_listing_is_good(decide):
    assert decide(title="Apple iPhone 17 Pro (256GB) - Blue").good is True


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "iPhone 17 Pro 256GB Renewed"},
        {"title": "iPhone 17 Pro 256GB (Unboxed)"},
        {"description": "Certified refurbished, 12 month warranty"},
        {"title": "iPhone 17 256GB"},
        {"title": "iPhone 17 Pro Max 256GB"},
        {"title": "iPhone 17 Pro 512GB"},
        {"title": "Case for iPhone 17 Pro 256GB"},
        {"title": "iPhone 17 Pro 256GB, 24 month EMI"},
    ],
    ids=[
        "renewed",
        "unboxed",
        "refurbished in the description",
        "not a Pro",
        "a Pro Max",
        "another size",
        "a case",
        "a monthly payment",
    ],
)
def test_obvious_problems_are_caught(decide, changes):
    assert decide(**changes).good is False


def test_a_shop_may_unbox_a_new_phone_when_it_delivers(decide):
    assert decide(description="Brand new. All phones are unboxed and activated in the store.").good is True


def test_a_brands_own_shop_does_not_repeat_its_name_in_titles(decide):
    wish = described(query="Sony WH-1000XM6")
    title = "1000X series | WH-1000XM6 Headphones"

    assert decide(wish, title=title, seller="sony-india-pvt-ltd").good is True
    assert decide(wish, title=title, seller="Gadget Kart").good is False


@pytest.mark.parametrize(
    ("wanted", "title", "good"),
    [
        ("iPhone 17", "Apple iPhone 17e, Black", False),
        ("OnePlus 13", "OnePlus 13R 5G", False),
        ("iPhone 17", "Apple iPhone 17, Black", True),
        ("iPhone 17", "Apple iPhone17 256GB", True),
        ("iPhone 17e", "Apple iPhone 17e", True),
        ("Anker 65 charger", "Anker 65W charger", True),
    ],
)
def test_a_letter_after_the_number_is_another_model(decide, wanted, title, good):
    assert decide(described(query=wanted), title=title).good is good


def test_every_listing_gets_an_answer_with_a_reason(judge, shops):
    listings = [listing(id="a"), listing(id="b", title="Something else"), listing(id="c", price=1_00)]
    decisions = judge(described(), listings, [])

    assert {d.listing.id: d.good for d in decisions} == {"a": True, "b": False, "c": False}
    assert all(d.reason and d.judged_by == "rules" for d in decisions)
    assert not any(d.check_first for d in decisions if not d.good)  # nobody gets an alert about those
    assert shops.asked == ["search_catalog"]  # one search is enough for all of them


def test_when_nothing_matches_there_is_no_need_to_compare(judge, shops):
    judge(described(), [listing(title="Something else")], [])

    assert shops.asked == []


# --- comparing prices -----------------------------------------------------------


def test_the_reason_says_how_it_compares_with_other_shops(decide, shops):
    shops.found = other_shops(99_900_00, 90_909_00, 98_017_20, 1_19_900_00)

    assert decide(price=79_200_00).reason == "It's about 20% less than the usual price at 4 other shops."
    assert "about the same as the usual price at 4 other shops" in decide(price=98_958_00).reason
    dear = decide(described(target_price=1_50_000_00), price=1_10_000_00)
    assert dear.good  # it's still within the price they named
    assert "3 of 4 other shops ask less" in dear.check_first


def test_the_other_listings_of_the_same_check_count_too(judge, shops):
    shops.found = other_shops(100_000_00, 100_000_00)
    mine, another = listing(id="a", price=80_000_00), listing(id="b", price=99_000_00, seller="Third Shop")

    assert judge(described(), [mine, another], [])[0].reason.endswith("at 3 other shops.")


def test_a_shop_with_several_offers_counts_once_with_its_best_price(decide, shops):
    many = {"seller": {"name": "Big Shop"}}
    shops.found = other_shops(100_000_00, 110_000_00) + other_shops(90_000_00, 200_000_00, **many)

    assert decide(price=80_000_00).reason == "It's about 20% less than the usual price at 3 other shops."


def test_only_shops_that_sell_the_same_thing_count(decide, shops):
    prices = (95_000_00, 96_000_00, 97_000_00, 98_000_00)
    for changes in (
        {"seller": {"name": "Example Shop"}},  # the shop that made this offer
        {"title": "Case for iPhone 17 Pro 256GB"},
        {"title": "iPhone 17 Pro Max 256GB"},
        {"title": "iPhone 17 Pro 256GB, open box"},
        {"currency": "USD"},
        {"availability": {"available": False}},
    ):
        shops.found = other_shops(*prices, **changes)
        assert "couldn't compare" in decide().reason, changes


def test_like_is_compared_with_like(decide, shops):
    bigger = {"title": "Apple iPhone 17 Pro 512GB"}
    any_size = described(query="iPhone 17 Pro")
    used = {"title": "iPhone 17 Pro 256GB, open box"}
    accepts_used = described(condition="any")

    shops.found = other_shops(100_000_00, 100_000_00, 100_000_00, **bigger)
    assert "20% less" in decide(any_size, price=80_000_00, **bigger).reason
    assert "couldn't compare" in decide(any_size, price=80_000_00).reason  # this one has 256GB

    shops.found = other_shops(100_000_00, 100_000_00, 100_000_00, **used)
    assert "20% less" in decide(accepts_used, price=80_000_00, **used).reason
    assert "couldn't compare" in decide(accepts_used, price=80_000_00).reason


def test_with_nothing_to_compare_it_says_so(decide, shops):
    shops.found = other_shops(95_000_00, 96_000_00)
    assert "couldn't compare" in decide().reason

    shops.down = True  # a failed search is no reason to lose a deal
    assert decide().good
    assert "couldn't compare" in decide().reason


def test_less_than_half_of_what_others_ask_is_too_good_to_be_true(decide, shops):
    shops.found = other_shops(120_000_00, 120_000_00, 120_000_00)

    assert decide(price=60_000_00).good is True
    assert decide(price=59_999_00).good is False


def test_many_cheap_copies_do_not_make_a_copy_look_normal(decide, shops):
    # Searches for things that are often copied can find more copies than real ones.
    shops.found = other_shops(1_299_00, 1_299_00, 1_399_00, 1_499_00, 119_900_00, 117_490_00, 118_990_00)

    assert decide(price=1_199_00).good is False
    assert decide(price=95_000_00).reason == "It's about 20% less than the usual price at 3 other shops."


def test_a_limit_far_above_the_usual_price_does_not_hide_ordinary_offers(decide, shops):
    # Someone who types "lamp under 10,000" is happy with one for 2,000, if that's what lamps cost.
    shops.found = other_shops(2_200_00, 2_400_00, 2_600_00)

    assert decide(price=2_000_00).good is True


@pytest.mark.parametrize(("price", "good"), [(50_000_00, True), (49_999_00, False)])
def test_with_nothing_to_compare_half_the_limit_is_too_good_to_be_true(decide, price, good):
    assert decide(price=price).good is good


# --- things to check first ---------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "warning"),
    [
        (
            {"description": "With Bill & 6 Months PhoneHub Warranty. Brand New"},
            "The warranty is only 6 months.",
        ),
        ({"description": "Comes with a 7-day testing warranty"}, "The warranty is only 7 days."),
        ({"description": "Warranty: 1 month"}, "The warranty is only 1 month."),
        ({"description": "Imported. No brand warranty."}, "It says “no brand warranty”."),
        ({"description": "No brand warranty, 3 months shop warranty"}, "The warranty is only 3 months."),
        ({"description": "7 days replacement warranty"}, "The warranty is only 7 days."),
        ({"description": ""}, "The shop doesn't describe it."),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_a_doubtful_deal_says_what_to_check_first(decide, changes, warning):
    decision = decide(**({"description": "Sealed, with a GST bill."} | changes))

    assert decision.good
    assert decision.check_first == warning


@pytest.mark.parametrize(
    "description",
    [
        "Brand new. One year Apple warranty and a GST bill.",
        "12 months Apple warranty",
        "1 year warranty, plus 6 months extended warranty",
        "10 days return policy and brand warranty",
        "Delivery in 3 days. Brand warranty.",
        "Returns within 7 days, 1 year warranty",
        "Seller warranty 6 months and 1 yr Apple warranty",
        "7 days replacement 1 year warranty",
        "7 day money back guarantee",
    ],
)
def test_an_ordinary_deal_has_nothing_to_check_first(decide, description):
    assert decide(description=description).check_first == ""


def test_a_very_low_price_is_worth_a_check(decide, shops):
    shops.found = other_shops(100_000_00, 100_000_00, 100_000_00)

    assert "a lot less" in decide(price=74_000_00, description="Sealed.").check_first
    assert decide(price=76_000_00, description="Sealed.").check_first == ""


def test_someone_who_accepts_used_ones_is_told_when_it_is(decide):
    accepts_used = described(condition="any")

    assert decide(accepts_used, description="Sealed.").check_first == ""
    assert "second-hand" in decide(accepts_used, description="Sealed.", condition="used").check_first
    assert "second-hand" in decide(accepts_used, description="Refurbished by experts.").check_first


def test_several_doubts_are_all_mentioned(decide):
    decision = decide(
        description="No warranty. Price is after a bank offer.", url="https://a.myshopify.com/x"
    )

    assert "It says “no warranty”." in decision.check_first
    assert "no web address of its own" in decision.check_first


# --- pages you chose yourself -------------------------------------------------------


def seen(*prices, available=True):
    """One price a day, the last one yesterday."""
    today = datetime.now(UTC)
    return [
        {"price": price, "available": available, "seen_at": today - timedelta(days=len(prices) - number)}
        for number, price in enumerate(prices)
    ]


@pytest.mark.parametrize(
    ("history", "reason"),
    [
        ([], "It's 10% under your limit."),
        (seen(1_849_00), "It was ₹1,849 when I last looked."),
        (seen(2_499_00), "It's 28% under its usual price, ₹2,499."),
        (seen(1_500_00), "It's 10% under your limit."),
        (seen(1_799_00, available=False), "It's back in stock."),
    ],
    ids=["first look", "a small drop", "a big drop", "a rise that still fits", "it returned"],
)
def test_for_a_pasted_link_the_reason_says_what_changed(judge, shops, history, reason):
    [decision] = judge(linked(), [listing(price=1_799_00, source="page")], history)

    assert decision.good
    assert decision.reason == reason
    assert decision.check_first == ""
    assert shops.asked == []  # it's the right item already, so there's no need to search for others


def test_a_record_low_is_worth_mentioning(judge):
    def reason(*before):
        [decision] = judge(linked(), [listing(price=1_799_00, source="page")], seen(*before))
        return decision.reason

    lowest = "It's the lowest price I've seen there."
    assert reason(2_499_00, 1_999_00, 2_299_00, 2_299_00, 2_499_00).endswith(lowest)
    assert lowest not in reason(2_499_00, 1_699_00, 2_299_00, 2_299_00, 2_499_00)
    assert lowest not in reason(2_499_00)  # after one look, that means nothing


def test_a_clearance_on_a_page_you_chose_is_never_too_cheap(judge):
    [decision] = judge(linked(), [listing(price=400_00, source="page")], seen(5_000_00))

    assert decision.good
