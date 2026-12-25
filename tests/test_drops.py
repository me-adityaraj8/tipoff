"""When is a price news, and when is a drop a real one?"""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import described, event_watch, flight_watch, linked, listing

from tipoff.drops import from_history, is_a_real_drop, is_news, usual_price

NOW = datetime.now(UTC)


def seen(*rupees, every=1.0):
    """Prices seen once in so many days, the last one just now. None means sold out."""
    first = NOW - timedelta(days=every * (len(rupees) - 1))
    return [
        {
            "price": (price or 100) * 100,
            "available": price is not None,
            "seen_at": first + timedelta(days=every * n),
        }
        for n, price in enumerate(rupees)
    ]


def page(rupees, **changes):
    return listing(**({"price": rupees * 100, "source": "page"} | changes))


# --- the usual price --------------------------------------------------------------------


def test_the_usual_price_is_what_it_costs_most_of_the_time():
    assert usual_price(seen(2_500, 2_500, 1_500, 2_500, 2_600)) == 2_500_00
    assert usual_price(seen(2_500, None, None, None)) == 2_500_00  # sold out isn't a price
    assert usual_price(seen(None)) is None
    assert usual_price([]) is None


def test_prices_from_long_ago_dont_count():
    assert usual_price(seen(9_000, 5_000, 2_000, every=60)) == 3_500_00


# --- a real drop ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "now", "is_real"),
    [
        ([2_500], 2_450, True),  # 2% under the lowest price so far
        ([2_500], 2_460, False),
        ([2_500, 2_500, 2_600], 2_550, False),  # only less than yesterday
        ([2_500, 2_500, 2_600], 2_500, False),  # back to normal is no drop
        ([2_500, 2_500, 2_200, 2_500], 2_375, True),  # not a record, but 5% under the usual price
        ([2_500, 2_500, 2_200, 2_500], 2_400, False),
    ],
)
def test_a_small_wobble_is_no_drop(before, now, is_real):
    assert is_a_real_drop(now * 100, seen(*before)) is is_real


# --- news, or the same thing again --------------------------------------------------------


def told(offer, price=None, level=None):
    return {"offer_id": offer, "price": price and price * 100, "level": level}


def test_the_same_offer_is_only_news_when_its_clearly_cheaper():
    limit = linked()

    assert is_news(limit, page(1_900), [])
    assert not is_news(limit, page(1_890), [told("listing-1", 1_900)])
    assert not is_news(limit, page(1_950), [told("listing-1", 1_900)])
    assert is_news(limit, page(1_860), [told("listing-1", 1_900)])
    assert is_news(limit, page(1_950), [told("another", 1_900)])


def test_another_colour_at_the_same_big_shop_is_the_same_offer():
    blue = listing(id="blue", source="shop", seller="Poorvika", price=90_000_00)

    assert not is_news(described(), blue, [told("Poorvika", 90_000)])


def test_a_catalog_offer_is_compared_roughly_because_its_price_isnt_kept():
    cheap = listing(price=77_000_00)  # 23% under the limit of ₹1,00,000

    assert not is_news(described(), cheap, [told("listing-1", level=4)])
    assert is_news(described(), cheap, [told("listing-1", level=3)])
    assert is_news(described(), cheap, [told("listing-1", level=None)])  # the limit was changed since


def test_a_fare_has_to_beat_every_fare_you_heard_about():
    fare = listing(id="b", kind="flight", source="google", price=5_000_00)

    assert not is_news(flight_watch(), fare, [told("a", 5_050)])
    assert is_news(flight_watch(), fare, [told("a", 5_200)])


def test_an_event_without_a_price_is_told_once():
    show = listing(kind="event", source="google", price=None)

    assert is_news(event_watch(), show, [])
    assert not is_news(event_watch(), show, [told("listing-1")])


# --- what the history says about a price ----------------------------------------------------


def says(item, history):
    return [(one.verdict, one.says) for one in from_history(item, history)]


def test_a_drop_is_explained_with_the_prices_seen_before():
    assert says(page(2_200), seen(2_500, 2_500, 2_400)) == [
        ("yes", "It's 12% under its usual price, ₹2,500.")
    ]
    assert says(page(2_450), seen(2_500)) == [("yes", "It was ₹2,500 when I last looked.")]
    assert says(page(2_500), seen(2_500)) == []
    assert says(page(2_500), []) == []


def test_a_record_needs_a_few_looks():
    lowest = ("yes", "It's the lowest price I've seen there.")

    assert lowest in says(page(2_200), seen(2_500, 2_400, 2_500, 2_300, 2_400))
    assert lowest not in says(page(2_200), seen(2_500, 2_400))
    assert lowest not in says(page(2_300), seen(2_500, 2_400, 2_500, 2_300, 2_400))


def test_back_in_stock_is_news_too():
    assert says(page(2_500), seen(2_500, None)) == [("yes", "It's back in stock.")]


def test_a_price_above_the_usual_one_is_worth_a_warning():
    assert says(page(2_700), seen(2_500, 2_500, 2_500, 2_500, 2_500)) == [
        ("careful", "It usually costs less: ₹2,500.")
    ]
