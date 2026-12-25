"""Finding the price on a shop's page."""

import json

import pytest
from conftest import BACK, LEAVE, TICKETS, event_page

from tipoff.sources import SourceError
from tipoff.sources.page import read_listing, visible_text

URL = "https://www.shop.example/products/lamp"


def page(*data, head="") -> str:
    scripts = "".join(f'<script type="application/ld+json">{json.dumps(d)}</script>' for d in data)
    return f"<html><head>{head}{scripts}</head><body><h1>Lamp</h1></body></html>"


def product(**changes) -> dict:
    offer = {
        "@type": "Offer",
        "price": "1299.00",
        "priceCurrency": "INR",
        "availability": "https://schema.org/InStock",
        "itemCondition": "https://schema.org/NewCondition",
    }
    return {"@type": "Product", "name": "Desk lamp", "offers": offer} | changes


def test_an_ordinary_product_page():
    found = read_listing(page(product(description="A <b>warm</b> light.")), URL)

    assert (found.title, found.price, found.currency) == ("Desk lamp", 1299_00, "INR")
    assert (found.available, found.condition, found.seller) == (True, "new", "shop.example")
    assert (found.url, found.source, found.description) == (URL, "page", "A warm light.")


@pytest.mark.parametrize(
    ("price", "paise"), [(1299, 1299_00), (1299.5, 1299_50), ("1,299.00", 1299_00), ("₹ 1,29,900", 129900_00)]
)
def test_prices_are_written_in_many_ways(price, paise):
    offer = {"@type": "Offer", "price": price, "priceCurrency": "INR"}

    assert read_listing(page(product(offers=offer)), URL).price == paise


def test_a_product_buried_in_a_graph_is_found():
    graph = {"@context": "https://schema.org", "@graph": [{"@type": "WebSite"}, product(name="Buried lamp")]}

    assert read_listing(page({"@type": "BreadcrumbList"}, graph), URL).title == "Buried lamp"


def test_the_version_named_in_the_link_is_the_one_that_counts():
    offers = [
        {"price": "999", "priceCurrency": "INR", "url": f"{URL}?variant=111"},
        {"price": "1499", "priceCurrency": "INR", "url": f"{URL}?variant=222"},
    ]

    assert read_listing(page(product(offers=offers)), f"{URL}?variant=222").price == 1499_00
    assert read_listing(page(product(offers=offers)), URL).price == 999_00


def test_a_range_of_prices_uses_the_lowest():
    offers = {"@type": "AggregateOffer", "lowPrice": "899", "highPrice": "1999", "priceCurrency": "INR"}

    assert read_listing(page(product(offers=offers)), URL).price == 899_00


def test_a_group_of_versions_is_understood():
    group = {
        "@type": "ProductGroup",
        "name": "Lamp",
        "hasVariant": [product(name="Lamp - Red"), product(name="Lamp - Blue")],
    }

    assert read_listing(page(group), URL).title == "Lamp - Red"


@pytest.mark.parametrize(
    ("availability", "available"),
    [
        ("https://schema.org/InStock", True),
        ("InStock", True),
        ("http://schema.org/OutOfStock", False),
        ("https://schema.org/SoldOut", False),
        (None, True),
    ],
)
def test_stock(availability, available):
    offer = {"price": "10", "priceCurrency": "INR", "availability": availability}

    assert read_listing(page(product(offers=offer)), URL).available is available


@pytest.mark.parametrize("word", ["RefurbishedCondition", "UsedCondition", "DamagedCondition"])
def test_anything_not_new_counts_as_used(word):
    offer = {"price": "10", "priceCurrency": "INR", "itemCondition": f"https://schema.org/{word}"}

    assert read_listing(page(product(offers=offer)), URL).condition == "used"


def test_price_tags_in_the_page_header_are_a_fallback():
    head = (
        '<meta property="og:title" content="Tagged lamp">'
        '<meta property="product:price:amount" content="1,499">'
        '<meta property="product:price:currency" content="INR">'
    )
    found = read_listing(page(head=head), URL)

    assert (found.title, found.price) == ("Tagged lamp", 1499_00)


@pytest.mark.parametrize(
    "html",
    [
        "<html><body>Only ₹499 today!</body></html>",
        '<script type="application/ld+json">{ not json }</script>',
        page(product(offers={"price": "", "priceCurrency": "INR"})),
        page(product(offers={"price": "0", "priceCurrency": "INR"})),
        page(product(offers={"price": "9" * 30, "priceCurrency": "INR"})),
        page(product(offers={"price": "499"})),
    ],
)
def test_it_never_guesses_a_price(html):
    with pytest.raises(SourceError, match="couldn't find a price"):
        read_listing(html, URL)


def test_visible_text_leaves_out_code_and_hidden_parts():
    html = "<style>a{}</style><p>Buy   now</p><script>track()</script><noscript>x</noscript><p>Only today</p>"

    assert visible_text(html) == "Buy now Only today"


def test_other_products_shown_on_the_page_are_ignored():
    related = {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": product(name="Bulb")}]}

    assert read_listing(page(related, product()), URL).title == "Desk lamp"
    with pytest.raises(SourceError):
        read_listing(page(related), URL)


def test_a_block_with_only_reviews_does_not_hide_the_price():
    reviews = {"@type": "Product", "name": "Desk lamp", "aggregateRating": {"ratingValue": 4.5}}

    assert read_listing(page(reviews, product()), URL).price == 1299_00


@pytest.mark.parametrize(
    "image",
    [
        "https://img.example/lamp.jpg",
        ["https://img.example/lamp.jpg", "https://img.example/back.jpg"],
        {"@type": "ImageObject", "url": "https://img.example/lamp.jpg"},
        [{"@type": "ImageObject", "contentUrl": "https://img.example/lamp.jpg"}],
        "//img.example/lamp.jpg",
    ],
    ids=str,
)
def test_pictures_are_written_in_many_ways(image):
    assert read_listing(page(product(image=image)), URL).picture == "https://img.example/lamp.jpg"


def test_a_picture_address_can_be_short_for_one_in_the_shop():
    assert read_listing(page(product(image="/lamp.jpg")), URL).picture == "https://www.shop.example/lamp.jpg"


def test_the_picture_for_social_media_is_a_fallback():
    head = '<meta property="og:image" content="https://img.example/shared.jpg">'

    assert read_listing(page(product(), head=head), URL).picture == "https://img.example/shared.jpg"


@pytest.mark.parametrize(
    "image", [None, 5, [], [None], {}, "", "javascript:alert(1)", "http://[broken"], ids=str
)
def test_an_odd_picture_is_no_reason_to_give_up_on_a_page(image):
    found = read_listing(page(product(image=image)), URL)

    assert (found.picture, found.price) == ("", 1299_00)


# --- events ---------------------------------------------------------------------


def ticket(name, price, stock="InStock", **changes):
    availability = f"http://schema.org/{stock}"
    return {
        "@type": "Offer",
        "name": name,
        "price": price,
        "priceCurrency": "INR",
        "availability": availability,
    } | changes


def test_an_event_page_gives_the_cheapest_ticket_still_on_sale():
    # The shape that District and BookMyShow use.
    offers = {
        "@type": "AggregateOffer",
        "lowPrice": 900,
        "priceCurrency": "INR",
        "offers": [ticket("Early bird", 900, "SoldOut"), ticket("VIP", 5000), ticket("Block H", 1200)],
    }
    found = read_listing(event_page(offers=offers), TICKETS)

    assert (found.kind, found.price, found.available) == ("event", 1_200_00, True)
    assert found.facts == {"starts": LEAVE, "where": "Jio World Garden", "ticket": "Block H"}
    assert found.condition == "unknown"
    assert "Jio World Garden" in found.description


def test_an_event_without_a_name_is_called_what_its_link_says():
    # BookMyShow left it out everywhere on the page of a big festival, even in the page's title.
    link = "https://tickets.example/events/lollapalooza-india-2027/ET00513740"
    unnamed = event_page(name="", url="")

    assert read_listing(unnamed, link).title == "Lollapalooza India 2027"
    assert read_listing(unnamed, "https://tickets.example/ET00513740").title == "tickets.example"


def test_an_event_that_only_tells_its_lowest_price():
    found = read_listing(event_page(offers={"lowPrice": "700.00", "priceCurrency": "INR"}), TICKETS)

    assert (found.price, found.available) == (700_00, True)


@pytest.mark.parametrize(
    "changes",
    [{"stock": "SoldOut"}, {"eventStatus": "https://schema.org/EventCancelled"}],
    ids=["sold out", "cancelled"],
)
def test_an_event_you_cannot_go_to_is_not_available(changes):
    assert read_listing(event_page(**changes), TICKETS).available is False


def test_an_event_without_tickets_yet_can_still_be_watched():
    found = read_listing(event_page(offers=[]), TICKETS)

    assert (found.price, found.available, found.title) == (None, False, "Arijit Singh Live")


def test_a_page_with_several_events_asks_for_the_link_of_one():
    both = event_page(name="Arijit Singh Live") + event_page(name="Sunburn")
    with pytest.raises(SourceError, match="several events"):
        read_listing(both, "https://tickets.example/mumbai")


def test_of_several_events_the_one_with_this_address_counts():
    both = event_page(name="Sunburn", url="https://tickets.example/sunburn") + event_page(url="/arijit")

    assert read_listing(both, TICKETS).title == "Arijit Singh Live"


def test_the_same_event_on_several_days_means_the_next_one():
    later, sooner = event_page(on=BACK), event_page(on=LEAVE)

    assert read_listing(later + sooner, TICKETS).facts["starts"] == LEAVE
