"""Is it the right item, in the right version? Decided by comparing names."""

import pytest
from conftest import described

from tipoff.matching import closest, compare, says_used
from tipoff.models import Detail


def verdicts(query, title, seller="", more="", avoid=(), **details) -> dict[str, str]:
    """What each name says about each thing that was asked for, as {"product": "yes", "Storage": "no"}."""
    watch = described(
        query=query, details=[Detail(name=name, value=value) for name, value in details.items()], avoid=avoid
    )
    found = compare(watch, title, seller, more)
    names = ["product", *details, "avoid"]
    return {name: one.verdict for name, one in zip(names, found, strict=False)}


@pytest.mark.parametrize(
    ("query", "title"),
    [
        ("iPhone 17", "Apple iPhone 17, 256 GB, Black"),
        ("iPhone 17", "apple iphone 17 256gb storage black"),
        ("Apple iPhone 17", "iPhone17 (256GB) - Blue"),
        ("iPhone 17 phone", "Apple iPhone 17 (Black)"),
        ("Samsung Galaxy S25 Ultra", "Samsung S25 Ultra 5G Titanium Grey"),
        ("S25 Ultra", "Samsung Galaxy S25 Ultra 5G (12GB RAM)"),
        ("Sony WH-1000XM5 headphones", "Sony WH1000XM5 Wireless Over Ear"),
        ("Sony WH 1000XM5", "Sony WH-1000XM5/B Noise Cancelling"),
        ("PS5", "Sony PlayStation 5 Console"),
        ("PlayStation 5", "Sony PS5 Disc Edition"),
        ("AirPods Pro 3", "Apple AirPods Pro (3rd generation)"),
        ("OnePlus 13", "One Plus 13 5G Midnight Ocean"),
        ("Nike Pegasus 41 shoes", "Nike Pegasus 41 Men's Road Running"),
        ("Nike Pegasus 41", "Nike Air Zoom Pegasus 41"),
        ("Case for iPhone 17", "Silicone Case for iPhone 17 - Black"),
        ("Dyson V12 Detect Slim", "Dyson V12 Detect Slim Total Clean Cord-Free Vacuum"),
        ("Anker 65 charger", "Anker 65W charger"),
        ("iPhone 17", "Apple iPhone 17 with charger and free case"),
        ("LG 1.5 ton AC", "LG 1.5 Ton 5 Star Split AC"),
        ("LG AC", "LG 2 Ton Split Air Conditioner"),
        ("PS5", "sony playstationr5 disc edition gaming console with wolverine game"),
        ("PS5", "Sony PlayStation 5"),
        ("PS5 controller", "Sony PlayStation 5 DualSense Wireless Controller"),
        ("Ghost of Yotei PS5", "Sony PlayStation 5 Ghost of Yotei"),
    ],
)
def test_the_same_item_is_recognised_however_it_is_written(query, title):
    assert verdicts(query, title)["product"] == "yes"


@pytest.mark.parametrize(
    ("query", "title", "says"),
    [
        ("iPhone 17", "Apple iPhone 17e, Black", "17"),
        ("iPhone 17", "Apple iPhone 16, Black", "17"),
        ("iPhone 17", "Apple iPhone 17 Pro 256GB", "Pro"),
        ("iPhone 17 Pro", "Apple iPhone 17 Pro Max 256GB", "Max"),
        ("iPhone 17 Pro Max", "Apple iPhone 17 Pro 256GB", "Max"),
        ("Samsung Galaxy S25", "Samsung Galaxy S25+ 5G", "Plus"),
        ("Samsung Galaxy S25", "Samsung Galaxy S25 FE", "Fe"),
        ("Galaxy S25", "Samsung Galaxy S25 Edge", "Edge"),
        ("iPad", "Apple iPad Air 11-inch", "Air"),
        ("OnePlus 13", "OnePlus 13R 5G", "13"),
        ("Redmi Note 14", "Redmi Note 14 Pro 5G", "Pro"),
        ("MacBook Air M4", "MacBook Air M3 256GB", "M4"),
        ("iPhone 17", "Silicone Case, iPhone 17", "case"),
        ("iPhone 17", "Tempered glass for iPhone 17", "tempered glass"),
        ("iPhone 17", "Magnetic ring for iPhone 17", "made for"),
        ("iPhone 17", "1 Year Extended Warranty iPhone 17", "warranty"),
        ("Sony headphones", "Sony Bravia 55 inch TV", "headphone"),
        ("Nike Pegasus men", "Nike Pegasus 41 Women's Road Running Shoes", "women"),
        ("PS5", "PlayStation 5 Ghost of Tsushima", "console"),
        ("PS5", "Sony PS5 DualSense Wireless Controller", "controller"),
        ("Xbox Series X", "Forza Horizon 5 Xbox Series X", "console"),
    ],
)
def test_another_item_is_told_apart(query, title, says):
    [found] = compare(described(query=query), title)

    assert found.verdict == "no"
    assert says in found.says


def test_the_shops_name_can_stand_for_the_brand():
    assert verdicts("Sony WH-1000XM6", "WH-1000XM6 Headphones", seller="sony-india")["product"] == "yes"
    assert verdicts("Sony WH-1000XM6", "WH-1000XM6 Headphones", seller="Gadget Kart")["product"] == "no"


@pytest.mark.parametrize(
    ("name", "value", "title", "verdict"),
    [
        ("Storage", "256 GB", "iPhone 17 256GB", "yes"),
        ("Storage", "256 GB", "iPhone 17 (256 GB, Black)", "yes"),
        ("Storage", "256 GB", "iPhone 17 512GB", "no"),
        ("Storage", "256 GB", "iPhone 17 Black", "unknown"),
        ("Storage", "1 TB", "iPhone 17 1024GB", "yes"),
        ("Storage", "256 GB", "vivo V40 12GB RAM 256GB", "yes"),
        ("Storage", "256 GB", "vivo V40 256GB RAM 12GB 512GB", "no"),
        ("Storage", "512 GB", "vivo V40 8GB 256GB", "no"),
        ("Storage", "256 GB", "vivo V40 8GB RAM", "unknown"),
        ("Memory", "8 GB", "vivo V40 8GB 256GB", "yes"),
        ("Memory", "12 GB", "vivo V40 (8GB/256GB)", "no"),
        ("Memory", "8 GB", "vivo V40 256GB", "unknown"),
        ("Memory", "16 GB", "MacBook Air M4 16GB unified memory 512GB SSD", "yes"),
        ("Memory", "12 GB", "GeForce RTX 5070 12GB", "yes"),
        ("Colour", "Black", "iPhone 17 256GB Black", "yes"),
        ("Colour", "Black", "Galaxy S25 Phantom Black", "yes"),
        ("Colour", "Black", "iPhone 17 256GB Blue", "no"),
        ("Colour", "Black", "iPhone 17 256GB", "unknown"),
        ("Colour", "Black or Blue", "iPhone 17 256GB Mist Blue", "yes"),
        ("Colour", "Grey", "MacBook Air Space Gray", "yes"),
        ("Colour", "White", "Nike Pegasus Black/White", "yes"),
        ("Screen", "55 inch", 'LG 139.7 cm (55") OLED TV', "yes"),
        ("Screen", "55 inch", "LG 139 cm OLED TV", "yes"),
        ("Screen", "55 inch", "LG 65 inches OLED TV", "no"),
        ("Rating", "5 star", "LG 1.5 Ton 5 Star Split AC", "yes"),
        ("Rating", "5 star", "LG 1.5 Ton 3 Star Split AC", "no"),
        ("Capacity", "1.5 ton", "LG 2 Ton 5 Star Split AC", "no"),
        ("Capacity", "1.5 ton", "LG 15 Ton 5 Star Split AC", "yes"),
        ("Volume", "253 L", "Samsung 253 Litres Double Door", "yes"),
        ("Volume", "100 ml", "Dior Sauvage EDT 60ml", "no"),
        ("Size", "UK 9", "Nike Pegasus 41, UK 9", "yes"),
        ("Size", "UK 9", "Nike Pegasus 41, 9", "yes"),
        ("Size", "UK 9", "Nike Pegasus 41, UK 8", "no"),
        ("Size", "UK 9", "Nike Pegasus 41", "unknown"),
        ("Size", "XL", "Nike Tee, XL", "yes"),
        ("Size", "XL", "Nike Tee, M", "no"),
        ("Edition", "Digital", "PlayStation 5 Digital Edition", "yes"),
        ("Edition", "Digital", "PlayStation 5 Slim", "unknown"),
    ],
)  # fmt: skip
def test_each_detail_is_right_wrong_or_not_mentioned(name, value, title, verdict):
    [_, found] = compare(described(query="anything", details=[Detail(name=name, value=value)]), title)

    assert found.verdict == verdict
    if verdict == "no":
        assert value in found.says  # it says what was asked for, next to what this one is


def test_a_description_can_confirm_a_detail_but_not_rule_it_out():
    storage = {"Storage": "256 GB"}

    assert verdicts("iPhone 17", "iPhone 17", more="Storage 256GB", **storage)["Storage"] == "yes"
    assert verdicts("iPhone 17", "iPhone 17", more="Also as 512GB", **storage)["Storage"] == "unknown"


def test_words_to_avoid_rule_it_out():
    assert verdicts("iPhone 17", "iPhone 17 US version", avoid=["us version"])["avoid"] == "no"
    assert "avoid" not in verdicts("iPhone 17", "iPhone 17 Black", avoid=["us version"])


PAGES = {
    "apple iphone 17 256gb storage black": "black",
    "apple iphone 17 256gb storage blue": "blue",
    "apple iphone 17 512gb storage black": "big",
    "apple iphone 17 pro 256gb storage silver": "pro",
    "apple iphone 17e 256gb storage black": "17e",
    "apple silicone case for iphone 17 black": "case",
    "samsung galaxy s25 256gb black": "samsung",
    "store display unit apple iphone 17 256gb black": "display",
    "apple iphone 17": "any",
}


def test_the_closest_pages_of_a_shop_come_first():
    storage, black = Detail(name="Storage", value="256 GB"), Detail(name="Colour", value="Black")

    def found(**wish):
        return [PAGES[name] for name in closest(described(query="iPhone 17", **wish), list(PAGES))]

    assert found(details=[storage, black]) == ["black"]
    assert found(details=[storage]) == ["black", "blue"]
    assert found() == ["any", "black", "blue", "big"]
    assert found(details=[storage], avoid=["blue"]) == ["black"]
    assert found(details=[storage], condition="any") == ["black", "blue", "display"]


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("iPhone 17 (Renewed)", "renewed"),
        ("Certified Refurbished iPhone 17", "refurbished"),
        ("iPhone 17, open box", "open box"),
        ("Store display unit iPhone 17", "display unit"),
        ("iPhone 17 pre-owned", "pre-owned"),
        ("iPhone 17 Demo Unit", "demo unit"),
        ("Apple iPhone 17", None),
        ("6.1 inch display, unit weighs 170 g", None),
        ("Used by millions. Demon Slayer edition", None),
        ("Sealed. This is not a refurbished or open box phone.", None),
        ("Never renewed, not pre-owned", None),
        ("Not new. Refurbished by experts", "refurbished"),
        ("Not a copy, but a certified renewed phone", "renewed"),
    ],
)
def test_used_items_are_recognised_by_their_words(text, says):
    assert says_used(text) == says


@pytest.mark.parametrize("query", ["iPhone 17", "Sony WH-1000XM6"])
def test_missing_words_are_shown_the_way_you_wrote_them(query):
    [found] = compare(described(query=query), "A red kettle")

    assert found.says == f"The title doesn't mention “{query}”."
