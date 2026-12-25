"""What counts as a valid watch, and how money is shown."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import described, linked, listing
from pydantic import ValidationError

from tipoff.models import Detail, format_money, format_when


@pytest.mark.parametrize(
    ("amount", "currency", "shown"),
    [
        (94_500_00, "INR", "₹94,500"),
        (1_00_000_00, "INR", "₹1,00,000"),
        (1_23_45_678_00, "INR", "₹1,23,45,678"),
        (999_50, "INR", "₹999.50"),
        (500_00, "INR", "₹500"),
        (1_234_56, "USD", "$1,234.56"),
        (1_602_00, "AUD", "AUD 1,602"),
    ],
)
def test_money_is_shown_the_way_people_write_it(amount, currency, shown):
    assert format_money(amount, currency) == shown


def test_a_watch_needs_words_or_a_link_but_not_both():
    with pytest.raises(ValidationError, match="Describe the item or paste a link"):
        described(query=None)
    with pytest.raises(ValidationError, match="not both"):
        described(url="https://shop.example/lamp")


def test_a_described_watch_needs_a_price_to_wait_for():
    with pytest.raises(ValidationError, match="price"):
        described(target_price=None)


def test_a_link_can_be_watched_for_any_drop():
    assert linked(target_price=None).target_price is None


@pytest.mark.parametrize("url", ["shop.example/lamp", "ftp://shop.example", "javascript:alert(1)", "http://"])
def test_a_link_must_be_a_web_address(url):
    with pytest.raises(ValidationError, match="http"):
        linked(url=url)


@pytest.mark.parametrize("change", [{"target_price": 0}, {"channels": ["fax"]}, {"check_every_hours": 0}])
def test_impossible_values_are_refused(change):
    with pytest.raises(ValidationError):
        described(**change)


def test_details_say_exactly_which_version_is_wanted():
    storage = Detail(name="Storage", value="256 GB")
    watch = described(query="iPhone 17", details=[storage, {"name": "Colour", "value": "Black or Blue"}])

    assert watch.details[0] is not None and watch.details[0].value == "256 GB"
    assert watch.search_words == "iPhone 17 256 GB Black or Blue"
    assert described().search_words == "iPhone 17 Pro 256GB"
    assert linked().search_words == ""


@pytest.mark.parametrize(
    "change",
    [
        {"details": [{"name": "Storage", "value": ""}]},
        {"details": [{"name": "Storage", "value": "256 GB", "extra": 1}]},
        {"details": [{"name": "x", "value": "y" * 61}]},
        {"details": [{"name": str(n), "value": "x"} for n in range(9)]},
        {"avoid": ["x" * 61]},
        {"avoid": [str(n) for n in range(11)]},
        {"sellers": "friends"},
    ],
    ids=["empty", "unknown field", "too long", "too many", "long word", "many words", "unknown sellers"],
)
def test_criteria_that_make_no_sense_are_refused(change):
    with pytest.raises(ValidationError):
        described(**change)


def test_a_new_price_or_condition_makes_a_listing_news_but_a_new_title_does_not():
    before = listing()

    assert listing(price=94_999_00).fingerprint != before.fingerprint
    assert listing(condition="used").fingerprint != before.fingerprint
    assert listing(id="listing-2").fingerprint != before.fingerprint
    assert listing(title="iPhone 17 Pro - Sale!").fingerprint == before.fingerprint


@pytest.mark.parametrize(
    ("minutes", "words"),
    [
        (0, "just now"),
        (-1, "1 minute ago"),
        (-59, "59 minutes ago"),
        (-180, "3 hours ago"),
        (-60 * 24 * 2, "2 days ago"),
        (90, "in 2 hours"),
        (5, "in 5 minutes"),
    ],
)
def test_times_are_shown_the_way_people_say_them(minutes, words):
    assert format_when(datetime.now(UTC) + timedelta(minutes=minutes)) == words


def test_characters_that_cannot_be_saved_or_sent_are_left_out():
    item = listing(title="Desk\x00 lamp \ud800₹", seller="Shop\x00", description="Brass\ud800")

    assert (item.title, item.seller, item.description) == ("Desk lamp ₹", "Shop", "Brass")


@pytest.mark.parametrize("link", ["javascript:alert(1)", "/relative", "text", ""])
def test_a_listing_only_leads_to_a_web_page(link):
    with pytest.raises(ValueError, match="web address"):
        listing(url=link)
