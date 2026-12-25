"""One sentence in, exact criteria out. No AI is involved, so the same words always mean the same."""

import time
from datetime import date

import pytest

from tipoff.models import format_money
from tipoff.understand import understand

TODAY = date(2026, 12, 25)  # a Friday


def read(text):
    return understand(text, today=TODAY)


def details(wish):
    return {detail.name: detail.value for detail in wish.details}


# --- the price --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rupees"),
    [
        ("iPhone 17 under ₹1 lakh", 100_000),
        ("iPhone 17 under 1,00,000", 100_000),
        ("iPhone 17 below 75k", 75_000),
        ("under 75000 iphone 17", 75_000),
        ("iphone 17 for less than Rs. 74,999 please", 74_999),
        ("iphone 17 ₹75,000 or less", 75_000),
        ("iphone 17, 75k max", 75_000),
        ("iphone 17 budget 80000", 80_000),
        ("iphone 17 between 70k and 80k", 80_000),
        ("iphone 17 70,000-80,000 rs", 80_000),
        ("iphone 17 1.2L max", 120_000),
        ("iphone 17 for 75000", 75_000),
        ("iphone 17 ₹75,000", 75_000),
        ("iphone 17 75k", 75_000),
        ("iPhone 17 at or below 80 thousand", 80_000),
        ("lamp under 499.50", 499.5),
        ("iphone 17 75k se kam", 75_000),
        ("iphone 17 75000 ke andar", 75_000),
    ],
)
def test_a_price_is_found_wherever_it_stands(text, rupees):
    wish = read(text)
    assert wish.target_price == round(rupees * 100), wish.target_price and format_money(
        wish.target_price, "INR"
    )
    assert wish.product.lower() in ("iphone 17", "lamp")


@pytest.mark.parametrize(
    "text",
    [
        "LG TV 55 inch",
        "power bank 20000 mAh",
        "bottle under 2 kg",
        "Chanel No 5",
        "iPhone 17 256GB",
        "Nike 97",
    ],
)
def test_other_numbers_are_not_prices(text):
    assert read(text).target_price is None


# --- the product and its details --------------------------------------------------


@pytest.mark.parametrize(
    ("text", "product"),
    [
        ("Find an iPhone under ₹1 lakh and notify me when its price drops.", "iPhone"),
        ("tell me when iphone 17 drops below 80k", "iPhone 17"),
        ("I'm looking for a Sony WH-1000XM5 below 20k", "Sony WH-1000XM5"),
        ("please watch the ps5 for me, under 45000", "PS5"),
        ("case for iPhone 17 under 500", "case for iPhone 17"),
        ("nike running shoes for men under 5000", "Nike running shoes for men"),
        ("apple watch series 11 under 40k", "Apple Watch series 11"),
        ("watch strap under 500", "watch strap"),
        ("best cheap gaming laptop under 70k", "gaming laptop"),
        ("New Balance 574 under 8000", "New Balance 574"),
        ("Red Bull 24 cans under 2500", "Red Bull 24 cans"),
        ("ice cream maker under 5000", "ice cream maker"),
        ("Samsung Galaxy S25 Ultra 5G", "Samsung Galaxy S25 Ultra 5G"),
        ("what's the cheapest iphone 17?", "iPhone 17"),
        ("where can I buy a ps5", "PS5"),
        ("iphone 17 price", "iPhone 17"),
        ("alert me if the price of the iphone 17 falls below 80k", "iPhone 17"),
    ],
)
def test_the_product_is_what_remains(text, product):
    assert read(text).product == product


@pytest.mark.parametrize(
    ("text", "product", "expected"),
    [
        ("iphone 17 256gb black", "iPhone 17", {"Storage": "256 GB", "Colour": "Black"}),
        ("iPhone 17 256 GB in mist blue", "iPhone 17", {"Storage": "256 GB", "Colour": "Mist Blue"}),
        ("iphone 17 in black or white", "iPhone 17", {"Colour": "Black or White"}),
        ("macbook air 16GB RAM 512GB", "MacBook Air", {"Memory": "16 GB", "Storage": "512 GB"}),
        ("redmi note 15 8/256GB", "Redmi Note 15", {"Memory": "8 GB", "Storage": "256 GB"}),
        ("LG 55 inch oled tv", "LG OLED TV", {"Screen": "55 inch"}),
        ('dell monitor 27"', "Dell monitor", {"Screen": "27 inch"}),
        ("nike pegasus size uk 9", "Nike pegasus", {"Size": "UK 9"}),
        ("levis 511 size 32", "Levis 511", {"Size": "32"}),
        ("cotton t-shirt size XL", "cotton t-shirt", {"Size": "XL"}),
        ("dior sauvage 100 ml", "Dior sauvage", {"Volume": "100 ml"}),
        ("1.5 ton 5 star split ac", "split AC", {"Capacity": "1.5 ton", "Rating": "5 star"}),
        ("ssd 1TB", "SSD", {"Storage": "1 TB"}),
        ("65W charger", "charger", {"Power": "65 W"}),
        ("macbook air m4 16gb 512gb", "MacBook Air M4", {"Memory": "16 GB", "Storage": "512 GB"}),
        ("iphone 17 256 black", "iPhone 17", {"Storage": "256 GB", "Colour": "Black"}),
        ("RTX 5070 12GB graphics card", "RTX 5070 graphics card", {"Memory": "12 GB"}),
        ("nike air max 270 men's uk 8 < ₹8,000", "Nike Air Max 270 men's", {"Size": "UK 8"}),
        ("iphone 16 pro natural titanium", "iPhone 16 Pro", {"Colour": "Natural Titanium"}),
        ("hp laptop i5 in silver", "HP laptop i5", {"Colour": "Silver"}),
        ("one plus 13r 12gb/256gb", "OnePlus 13r", {"Memory": "12 GB", "Storage": "256 GB"}),
        ("a good pair of white sneakers size 9", "sneakers", {"Size": "9", "Colour": "White"}),
    ],
)
def test_details_are_told_apart_from_the_name(text, product, expected):
    wish = read(text)
    assert (wish.product, details(wish)) == (product, expected)


def test_a_number_in_a_name_is_no_price():
    assert read("nike air max 270 < ₹8,000").target_price == 8_000_00
    assert read("nike air max 90").target_price is None


def test_the_title_reads_like_a_name():
    assert read("samsung s25 under 60k").title == "Samsung S25"
    assert read("washing machine 8kg").title == "Washing machine 8 kg"
    assert read("iphone 17 256gb black under 75k").title == "iPhone 17 256 GB Black"


# --- condition, sellers, what to avoid, and softer wishes -------------------------


@pytest.mark.parametrize(
    ("text", "condition"),
    [
        ("iphone 17", "new"),
        ("new iphone 17 only", "new"),
        ("iphone 17 sealed pack", "new"),
        ("iphone 17, no refurbished ones", "new"),
        ("iphone 17 not used", "new"),
        ("refurbished iphone 17", "any"),
        ("iphone 17 second hand is fine", "any"),
        ("iphone 17 new or used", "any"),
        ("iphone 17 any condition", "any"),
        ("Need iphone 17, no refurb", "new"),
        ("iphone 17 new sealed only", "new"),
    ],
)
def test_the_condition(text, condition):
    wish = read(text)
    assert (wish.condition, wish.product) == (condition, "iPhone 17")


@pytest.mark.parametrize(
    "text",
    [
        "iphone 17 from trusted sellers",
        "iphone 17 only from big shops",
        "iphone 17 from authorised resellers only",
        "iphone 17, known stores only",
    ],
)
def test_only_well_known_sellers(text):
    wish = read(text)
    assert (wish.sellers, wish.product) == ("known", "iPhone 17")
    assert read("iphone 17").sellers == "any"


@pytest.mark.parametrize(
    ("text", "avoid"),
    [
        ("iphone 17 not pro", ["pro"]),
        ("iphone 17 not the pro or pro max", ["pro", "pro max"]),
        ("iphone 17 except pink, under 80k", ["pink"]),
        ("iphone 17 without esim", ["esim"]),
        ("iphone 17, no cases or covers", ["cases", "covers"]),
    ],
)
def test_what_to_leave_out(text, avoid):
    wish = read(text)
    assert (wish.avoid, wish.product) == (avoid, "iPhone 17")


@pytest.mark.parametrize(
    ("text", "product", "wants"),
    [
        ("laptop for college under 50k", "laptop", "for college"),
        ("sony headphones with noise cancelling under 20k", "Sony headphones", "with noise cancelling"),
        ("sony headphones, comfortable for long hours", "Sony headphones", "comfortable for long hours"),
        ("a gift bag for my mom", "gift bag", "for my mom"),
        ("lightweight laptop", "laptop", "lightweight"),
        ("bluetooth speaker waterproof under 3k", "bluetooth speaker", "waterproof"),
        ("samsung tv not older than 2025 under 70000", "Samsung TV", "not older than 2025"),
        ("sony headphones with noise cancelling in black", "Sony headphones", "with noise cancelling"),
    ],
)
def test_softer_wishes_are_kept_in_their_words(text, product, wants):
    wish = read(text)
    assert (wish.product, wish.wants) == (product, wants)


# --- how to watch -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hours"),
    [
        ("iphone 17 every 3 hours", 3),
        ("iphone 17 check every hour", 1),
        ("iphone 17 daily", 24),
        ("iphone 17 twice a day", 12),
        ("iphone 17 every 2 days", 48),
        ("iphone 17 weekly", 168),
        ("iphone 17", None),
    ],
)
def test_how_often(text, hours):
    wish = read(text)
    assert (wish.check_every_hours, wish.product) == (hours, "iPhone 17")


def test_where_to_send_alerts():
    assert read("iphone 17 under 80k, alert me on telegram").channels == ["telegram"]
    assert read("iphone 17 and email me").channels == ["email"]
    assert read("iphone 17 under 80k by email and telegram").channels == ["email", "telegram"]
    assert read("iphone 17").channels == []


def test_a_link_is_kept_as_it_is():
    wish = read("https://shop.example/p/lamp?variant=2 below 2,000 every day")
    assert (wish.link, wish.target_price, wish.check_every_hours) == (
        "https://shop.example/p/lamp?variant=2",
        200000,
        24,
    )
    assert read("www.shop.example/p/lamp").link == "https://www.shop.example/p/lamp"
    assert read("localhost:8321/practice/lamp").link == "http://localhost:8321/practice/lamp"
    assert read("iPhone 17 5G/LTE").link == ""


# --- trips ------------------------------------------------------------------------


def test_a_flight():
    wish = read("Flights from Delhi to Goa on 14 Feb under ₹6,000 for 2 people, nonstop")
    assert (wish.kind, wish.origin, wish.place) == ("flight", "Delhi", "Goa")
    assert (wish.starts_on, wish.ends_on, wish.people, wish.nonstop) == (date(2027, 2, 14), None, 2, True)
    assert wish.target_price == 6_000_00


@pytest.mark.parametrize(
    ("words", "first", "last"),
    [
        ("14 feb to 18 feb", date(2027, 2, 14), date(2027, 2, 18)),
        ("14-18 feb", date(2027, 2, 14), date(2027, 2, 18)),
        ("from 14th to 18th February", date(2027, 2, 14), date(2027, 2, 18)),
        ("feb 14 to feb 18", date(2027, 2, 14), date(2027, 2, 18)),
        ("2027-02-14 to 2027-02-18", date(2027, 2, 14), date(2027, 2, 18)),
        ("14/2/2027 - 18/2/2027", date(2027, 2, 14), date(2027, 2, 18)),
        ("30 december to 2 january", date(2026, 12, 30), date(2027, 1, 2)),
        ("this weekend", date(2026, 12, 26), date(2026, 12, 27)),
    ],
)
def test_the_days_of_a_hotel(words, first, last):
    wish = read(f"hotels in Goa {words} under 4000")
    assert (wish.kind, wish.place, wish.starts_on, wish.ends_on) == ("hotel", "Goa", first, last)
    assert wish.target_price == 4_000_00


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("flight delhi to mumbai tomorrow", date(2026, 12, 26)),
        ("fly from delhi to mumbai next friday", date(2027, 1, 1)),
        ("flights from delhi to mumbai on 24 dec", date(2027, 12, 24)),
        ("cheapest flight delhi to mumbai 3rd jan evening", date(2027, 1, 3)),
        ("Flights to Mumbai from Delhi 10 jan", date(2027, 1, 10)),
    ],
)
def test_a_day_is_the_next_one_to_come(text, day):
    wish = read(text)
    assert (wish.kind, wish.origin, wish.place, wish.starts_on) == ("flight", "Delhi", "Mumbai", day)


def test_an_event():
    wish = read("Arijit Singh concert in Mumbai under 5000")
    assert (wish.kind, wish.product, wish.place, wish.target_price) == (
        "event",
        "Arijit Singh",
        "Mumbai",
        500000,
    )
    assert read("tickets for India vs Australia").product == "India vs Australia"
    without_in = read("coldplay tickets mumbai under 10000")
    assert (without_in.product, without_in.place) == ("coldplay", "Mumbai")
    assert read("sunburn festival in goa in january").starts_on == date(2027, 1, 1)


def test_the_price_of_a_night_is_no_name():
    wish = read("hotel in manali 20-23 january for two under 3500 a night")
    assert (wish.product, wish.place, wish.people, wish.target_price) == ("", "Manali", 2, 3_500_00)


def test_long_flights_in_a_wish_are_no_flight():
    assert read("headphones, comfortable for long flights").kind == "shopping"
    assert read("travel pillow for flights").kind == "shopping"


# --- showing what was understood --------------------------------------------------


def test_each_part_says_where_it_was_read():
    text = "iPhone 17 256GB black under ₹75,000"
    parts = {text[mark.start : mark.end]: mark.about for mark in read(text).marks}
    assert parts == {"iPhone 17": "product", "256GB": "detail", "black": "detail", "under ₹75,000": "price"}


def test_marks_never_overlap():
    for text in (
        "iphone 17 256gb case for my mom under 500",
        "black nike shoes, size uk 9, no laces",
        "new ps5 by email",
    ):
        marks = read(text).marks
        assert all(one.end <= after.start for one, after in zip(marks, marks[1:], strict=False)), (
            text,
            marks,
        )
    text = "iphone 17 256gb case"
    assert [text[mark.start : mark.end] for mark in read(text).marks] == ["iphone 17", "256gb", "case"]


@pytest.mark.parametrize(
    "text", ["", "   ", "under 5000", "???", "the", "a" * 2000, "₹", "\x00\x00", "🎧 under 2k"]
)
def test_odd_input_never_breaks_it(text):
    wish = read(text)
    assert wish.kind == "shopping"
    assert all(0 <= mark.start < mark.end <= len(text) for mark in wish.marks)


@pytest.mark.parametrize(
    "part",
    [
        "a ",
        "1 ",
        "1,",
        "not a or ",
        "no ",
        "under ",
        "14 feb to ",
        "flight a to ",
        "in ",
        "- ",
        "₹1 to ",
        "red or ",
    ],
)
def test_long_nonsense_is_read_quickly(part):
    started = time.perf_counter()
    read(part * 500)
    read("flights " + part * 500)
    assert time.perf_counter() - started < 3
