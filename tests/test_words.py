"""Comparing names the way people mean them, however a shop writes them."""

import pytest

from tipoff.words import Words, words


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Apple iPhone 17 (256 GB)", ["apple", "iphone", "17", "256gb"]),
        ("iPhone17 Pro Max", ["iphone", "17", "pro", "max"]),
        ("iphone 17pro", ["iphone", "17", "pro"]),
        ("Men's Running Shoes", ["men", "running", "shoe"]),
        ("Women’s watches", ["women", "watch"]),
        ("LG 55-inch OLED", ["lg", "55inch", "oled"]),
        ("6.3″ display", ["6.3inch", "display"]),
        ("RTX5070 12 GB", ["rtx", "5070", "12gb"]),
        ("T-Shirt", ["tshirt"]),
        ("Crème 1,000 mAh", ["creme", "1000mah"]),
    ],
)
def test_the_same_thing_gives_the_same_words(text, expected):
    assert words(text) == expected


@pytest.mark.parametrize(
    ("word", "title"),
    [
        ("17", "Apple iPhone17, 256GB"),
        ("iphone", "AppleiPhone 17"),
        ("wh1000xm5", "Sony WH-1000XM5 Wireless"),
        ("shoe", "Nike Shoes"),
        ("65", "Anker 65W charger"),
        ("256gb", "iPhone 17 - 256 GB"),
    ],
)
def test_a_title_mentions_a_word_however_it_is_written(word, title):
    assert word in Words(title)


@pytest.mark.parametrize(
    ("word", "title"),
    [
        ("17", "Apple iPhone 17e 256GB"),
        ("17", "Galaxy A170"),
        ("men", "Women's Running Shoes"),
        ("256gb", "iPhone 17 512GB"),
        ("56gb", "iPhone 17 256GB"),
        ("watch", "Swatch Sistem51"),
    ],
)
def test_a_word_inside_another_one_does_not_count(word, title):
    assert word not in Words(title)


def test_a_model_code_is_found_with_or_without_its_hyphen():
    for asked in ("WH-1000XM5", "WH1000XM5", "wh 1000xm5"):
        for title in ("Sony WH-1000XM5", "Sony WH1000XM5 Headphones", "sony wh 1000xm5"):
            assert all(word in Words(title) for word in words(asked)), (asked, title)
