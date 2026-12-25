"""What code can tell from a listing itself. It writes down each thing it checked, good or bad."""

import pytest
from conftest import described, linked, listing

from tipoff.evidence import from_listing
from tipoff.models import Detail

STORAGE = Detail(name="Storage", value="256 GB")


def about(topic, watch=None, **changes) -> list[tuple[str, str]]:
    """What was found about one topic, as (verdict, sentence)."""
    found = from_listing(watch or described(), listing(**({"description": "Sealed, with a bill."} | changes)))
    return [(one.verdict, one.says) for one in found if one.about == topic]


def test_an_ordinary_new_listing_passes_everything():
    found = from_listing(
        described(query="iPhone 17", details=[STORAGE]),
        listing(title="Apple iPhone 17 256GB", description="Sealed, with a bill."),
    )

    assert {one.verdict for one in found} == {"yes"}
    assert [one.about for one in found] == ["product", "version", "condition", "price", "stock"]


@pytest.mark.parametrize(
    ("changes", "verdict"),
    [
        ({"condition": "new"}, "yes"),
        ({"condition": "used"}, "no"),
        ({"condition": "unknown"}, "unknown"),
        ({"title": "iPhone 17 Pro 256GB Renewed"}, "no"),
        ({"title": "iPhone 17 Pro 256GB (Unboxed)"}, "no"),
        ({"description": "Certified refurbished, 12 month warranty"}, "no"),
        ({"description": "Brand new. All phones are unboxed and activated in the store."}, "yes"),
    ],
)
def test_the_condition_is_checked_in_words_too(changes, verdict):
    assert about("condition", **changes)[0][0] == verdict


def test_someone_who_accepts_used_ones_is_told_when_it_is():
    any_condition = described(condition="any")

    assert about("condition", any_condition)[0][0] == "yes"
    assert about("condition", any_condition, condition="used") == [("careful", "It's second-hand.")]


def test_the_price_is_compared_with_the_limit_without_naming_it():
    assert about("price", price=100_000_00) == [("yes", "It's exactly your limit.")]
    assert about("price", price=99_900_00) == [("yes", "It's within your limit.")]
    assert about("price", price=80_000_00, source="shop") == [("yes", "It's 20% under your limit.")]
    assert about("price", price=80_000_00) == [("yes", "It's well under your limit.")]  # Shopify's rules
    assert about("price", price=100_000_01) == [("no", "It costs more than your limit.")]
    assert about("price", currency="USD", price=900_00)[0][0] == "no"
    assert about("price", linked(target_price=None)) == []


def test_sold_out_is_a_no():
    assert about("stock", available=False) == [("no", "It's sold out.")]


@pytest.mark.parametrize("words", ["24 month EMI", "₹4,999 down payment", "booking amount only"])
def test_a_part_payment_is_not_the_price(words):
    assert about("payment", title=f"iPhone 17 Pro 256GB, {words}")[0][0] == "no"
    assert about("payment") == []


@pytest.mark.parametrize(
    "words",
    [
        "₹89,900 with exchange",
        "Price after exchange of your old phone",
        "incl. ₹8,000 exchange bonus",
        "trade-in price",
    ],
)
def test_a_price_that_needs_your_old_phone_is_not_the_price(words):
    [(verdict, says)] = about("payment", description=f"Brand new. {words}")
    assert verdict == "no"
    assert "trade" in says


@pytest.mark.parametrize("words", ["7 day exchange", "Exchange or return within 10 days", "No exchange"])
def test_exchanging_a_faulty_item_is_something_else(words):
    assert about("payment", description=f"Brand new. {words}") == []


def test_a_page_they_chose_is_the_right_item_already():
    assert about("product", linked(), title="Anything at all") == [("yes", "It's the page you chose.")]


@pytest.mark.parametrize(
    ("description", "warning"),
    [
        ("With Bill & 6 Months PhoneHub Warranty. Brand New", "The warranty is only 6 months."),
        ("Comes with a 7-day testing warranty", "The warranty is only 7 days."),
        ("Warranty: 1 month", "The warranty is only 1 month."),
        ("Imported. No brand warranty.", "It says “no brand warranty”."),
        ("No brand warranty, 3 months shop warranty", "The warranty is only 3 months."),
        ("7 days replacement warranty", "The warranty is only 7 days."),
        ("", "The shop doesn't describe it."),
    ],
)
def test_what_to_be_careful_about_is_named(description, warning):
    assert ("careful", warning) in about("seller", description=description)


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
def test_an_ordinary_description_is_nothing_to_worry_about(description):
    assert about("seller", description=description) == []


def test_a_big_shop_needs_no_description():
    assert about("seller", source="shop", description="") == [("yes", "Example Shop is a big shop I know.")]


def test_someone_can_ask_for_big_shops_only():
    big_only = described(sellers="known")

    assert about("seller", big_only)[0] == ("no", "You only want big shops, and I don't know this one.")
    assert about("seller", big_only, source="shop")[0][0] == "yes"
