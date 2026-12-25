"""How long a shop's web address has existed."""

from datetime import date

import pytest

from tipoff.ages import Ages, own_address

REGISTRY = "https://rdap.org/domain/kirana.example"
ANSWER = '{"events": [{"eventAction": "last changed", "eventDate": "2025-01-01T00:00:00Z"}, {"eventAction": "registration", "eventDate": "2021-11-05T10:12:00Z"}]}'  # noqa: E501


@pytest.fixture
def ages(store, shops):
    return Ages(store, shops.fetcher, rest=0)


@pytest.mark.parametrize(
    ("link", "address"),
    [
        ("https://phone-hub.in/products/iphone", "phone-hub.in"),
        ("https://www.shop.phone-hub.in/iphone", "phone-hub.in"),
        ("https://buy.kirana.co.in/iphone", "kirana.co.in"),
        ("https://asthravo.myshopify.com/products/iphone", None),
        ("http://127.0.0.1:8321/practice/lamp", None),
    ],
)
def test_the_part_of_a_link_that_was_registered(link, address):
    assert own_address(link) == address


def test_the_registry_says_since_when(ages, shops):
    shops.pages[REGISTRY] = ANSWER

    assert ages("https://kirana.example/iphone") == date(2021, 11, 5)


def test_a_known_age_is_not_asked_again(ages, shops):
    shops.pages[REGISTRY] = ANSWER
    ages("https://kirana.example/iphone")
    shops.pages.clear()

    assert ages("https://kirana.example/other") == date(2021, 11, 5)


@pytest.mark.parametrize("answer", ["{}", "<h1>Not found</h1>", '{"events": 5}', '{"events": [{}]}'])
def test_an_unknown_age_is_no_guess(ages, shops, answer):
    shops.pages[REGISTRY] = answer

    assert ages("https://kirana.example/iphone") is None


def test_after_a_failure_it_waits_an_hour_before_asking_again(ages, shops, sql):
    assert ages("https://kirana.example/iphone") is None
    shops.pages[REGISTRY] = ANSWER
    assert ages("https://kirana.example/iphone") is None

    sql("UPDATE sites SET asked_at = asked_at - interval '2 hours'")
    assert ages("https://kirana.example/iphone") == date(2021, 11, 5)
