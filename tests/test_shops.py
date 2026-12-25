"""Big shops: keeping their published product lists, and reading prices from the pages that match."""

import re

import pytest
from conftest import described, product_page, sitemap

from tipoff.models import Detail
from tipoff.sources import SourceError
from tipoff.sources.shops import SHOPS, BigShops, Shop, readable

KIRANA = Shop("Kirana", "https://kirana.example/products.xml", r"^https://kirana\.example/p/([^/]+)$")
MANDI = Shop("Mandi", "https://mandi.example/index.xml", r"/item/([^/]+)$")

BLACK = "https://kirana.example/p/apple-iphone-17-256gb-black"
BLUE = "https://kirana.example/p/apple-iphone-17-256gb-blue"
PRO = "https://kirana.example/p/apple-iphone-17-pro-256gb"
CASE = "https://kirana.example/p/case-for-iphone-17"
STORAGE = Detail(name="Storage", value="256 GB")


@pytest.fixture
def big_shops(store, shops):
    shops.pages[KIRANA.list] = sitemap(BLACK, BLUE, PRO, CASE, "https://kirana.example/about")
    return BigShops(store, shops.fetcher, [KIRANA], rest=0)


def fill(big_shops) -> None:
    while big_shops.refresh():
        pass


# --- keeping the lists --------------------------------------------------------------


def test_a_shops_list_is_kept_and_only_products_count(big_shops, store):
    fill(big_shops)

    [kept] = store.shop_lists()
    assert (kept["shop"], kept["pages"], kept["problem"]) == ("Kirana", 4, "")


def test_a_list_can_be_split_into_parts(store, shops):
    parts = [f"https://mandi.example/products/{n}.xml" for n in (1, 2)]
    shops.pages[MANDI.list] = sitemap(*parts, "https://mandi.example/pages.xml", index=True)
    shops.pages[parts[0]] = sitemap("https://mandi.example/item/kettle")
    shops.pages[parts[1]] = sitemap("https://mandi.example/item/red-kettle")
    fill(BigShops(store, shops.fetcher, [MANDI], rest=0))

    assert store.shop_lists()[0]["pages"] == 2


def test_a_list_is_loaded_again_after_a_few_days(big_shops, store, shops, sql):
    fill(big_shops)
    assert big_shops.refresh() is False

    shops.pages[KIRANA.list] = sitemap(BLACK, BLUE, PRO)
    sql("UPDATE shop_lists SET asked_at = asked_at - interval '4 days'")
    fill(big_shops)
    assert store.shop_lists()[0]["pages"] == 3


@pytest.mark.parametrize("broken", ["", sitemap("https://kirana.example/about"), sitemap(BLACK)])
def test_a_damaged_list_does_not_replace_a_good_one(big_shops, store, shops, sql, broken):
    fill(big_shops)
    shops.pages[KIRANA.list] = broken
    sql("UPDATE shop_lists SET asked_at = asked_at - interval '4 days'")
    fill(big_shops)

    [kept] = store.shop_lists()
    assert kept["pages"] == 4
    assert "list" in kept["problem"]


def test_a_shop_that_is_down_does_not_stop_the_others(store, shops):
    shops.pages[KIRANA.list] = sitemap(BLACK)  # Mandi's list isn't there
    fill(BigShops(store, shops.fetcher, [MANDI, KIRANA], rest=0))

    kept = {one["shop"]: one for one in store.shop_lists()}
    assert kept["Kirana"]["pages"] == 1
    assert kept["Mandi"]["pages"] == 0
    assert kept["Mandi"]["problem"]


def test_watches_are_checked_again_once_the_lists_are_there(big_shops, store, sql):
    def minutes_left():
        [row] = sql("SELECT extract(epoch FROM next_check_at - now()) / 60 AS left FROM watches")
        return row["left"]

    store.add_watch(described())
    store.finish_check(store.take_next_check(), [])
    assert minutes_left() > 300
    fill(big_shops)
    assert minutes_left() < 3

    sql("UPDATE watches SET next_check_at = now() + interval '5 hours'")
    sql("UPDATE shop_lists SET asked_at = asked_at - interval '4 days'")
    fill(big_shops)  # a newer list is no reason to hurry
    assert minutes_left() > 290


def test_two_workers_never_load_the_same_list(store):
    assert store.take_shop_list(["Kirana"]) == "Kirana"
    assert store.take_shop_list(["Kirana"]) is None


# --- finding and reading pages --------------------------------------------------------


def test_the_right_pages_are_found_by_their_address(big_shops):
    fill(big_shops)
    iphone = described(query="iPhone 17", details=[STORAGE])

    assert big_shops.pages_for(iphone) == {"Kirana": [BLACK, BLUE]}
    assert big_shops.pages_for(iphone, skip={BLACK}) == {"Kirana": [BLUE]}
    assert big_shops.pages_for(described(query="Walking stick")) == {}


def test_prices_come_from_the_shops_own_pages(big_shops, shops):
    fill(big_shops)
    shops.pages[BLACK] = product_page("Apple iPhone 17 (256GB, Black)", 94_900)
    shops.pages[BLUE] = product_page("Apple iPhone 17 (256GB, Blue)", 93_900, condition="New")

    found = big_shops.read("Kirana", [BLACK, BLUE])
    assert [(item.price, item.seller, item.source, item.condition) for item in found] == [
        (94_900_00, "Kirana", "shop", "new"),  # a known shop says so when something isn't new
        (93_900_00, "Kirana", "shop", "new"),
    ]


def test_a_display_unit_is_not_new(big_shops, shops):
    fill(big_shops)
    shops.pages[BLACK] = product_page("Store display unit Apple iPhone 17", 80_000)

    assert big_shops.read("Kirana", [BLACK])[0].condition == "used"


def test_a_page_that_is_gone_makes_room_for_the_next(big_shops, shops):
    addresses = [f"https://kirana.example/p/kettle-{n}" for n in range(8)]
    for address in addresses[1:]:
        shops.pages[address] = product_page("Kettle", 999)

    assert [item.url for item in big_shops.read("Kirana", addresses)] == addresses[1:4]
    with pytest.raises(SourceError, match="doesn't exist"):
        big_shops.read("Kirana", addresses[:1])


@pytest.mark.parametrize(
    ("slug", "name"),
    [
        ("lg-1-5-ton-5-star-split-ac", "lg 1.5ton 5 star split ac"),
        ("iphone-17/6.3%22-display-256gb-black", "iphone 17 6.3inch display 256gb black"),
        ("nike-pegasus-42-men-s-road-running-shoes", "nike pegasus 42 men road running shoe"),
        ("samsung-6-1-inch-phone", "samsung 6.1inch phone"),
    ],
)
def test_addresses_become_readable_names(slug, name):
    assert readable(slug) == name


@pytest.mark.parametrize(
    ("shop", "address", "name"),
    [
        ("Vijay Sales", "www.vijaysales.com/p/P245667/245671/apple-iphone-17-256gb", "apple iphone 17 256gb"),
        ("Poorvika", "www.poorvika.com/apple-iphone-17-black-256gb/p", "apple iphone 17 black 256gb"),
        ("Poorvika", "www.poorvika.com/gripp-case/s", None),
        ("Reliance Digital", "www.reliancedigital.in/product/jbl-major-m8czah-8977862", "jbl major"),
        ("Reliance Digital", "www.reliancedigital.in/product/bpl-batten-bn20em0b", "bpl batten bn20em0b"),
        ("Apple", "www.apple.com/in/shop/buy-iphone/iphone-17/256gb-black", "iphone 17 256gb black"),
        ("Apple", "www.apple.com/in/shop/accessories/all/gifts", None),
        ("Decathlon", "www.decathlon.in/p/8873795/bike-pump-head-easy", "bike pump head easy"),
        ("Nike", "www.nike.in/nike-revolution-8-men-s-shoes/p/29404263", "nike revolution 8 men shoe"),
        ("MD Computers", "mdcomputers.in/product/lian-li-sp750", "lian li sp750"),
    ],
)
def test_product_addresses_of_the_real_shops_are_recognised(shop, address, name):
    [one] = [one for one in SHOPS if one.name == shop]
    found = re.search(one.page, f"https://{address}")

    assert (readable(found[1]) if found else None) == name
