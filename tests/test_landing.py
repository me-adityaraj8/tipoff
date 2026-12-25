"""The landing page shows what Tipoff decided about its test listings. This checks that it really does."""

import html
import re

import pytest
import score

from tipoff.rules import RuleJudge
from tipoff.web import STATIC

SHOPPERS = score.read_shoppers()


@pytest.fixture(scope="module")
def page() -> str:
    """Its words, without the tags."""
    text = re.sub(r"<[^>]+>", " ", (STATIC / "landing.html").read_text())
    return " ".join(html.unescape(text).replace("’", "'").split())


@pytest.fixture(scope="module")
def round_shown() -> list[tuple]:
    """The console listings, with what Tipoff says about each."""
    shopper = next(one for one in SHOPPERS if one.item == "PS5 Slim disc edition")
    decisions = shopper.check(RuleJudge())
    both = zip(shopper.listing, decisions, strict=True)
    return [(offer, decision) for offer, decision in both if offer.condition == "new" or not offer.good]


def test_every_verdict_on_it_is_what_tipoff_says(page, round_shown):
    assert [decision.good for _, decision in round_shown].count(True) == 1
    for offer, decision in round_shown:
        assert decision.good == offer.good
        assert offer.title in page
        assert score.format_money(offer.price * 100, "INR") in page
        assert decision.reason in page


def test_the_evidence_on_it_is_what_tipoff_found(page, round_shown):
    found = next(decision for _, decision in round_shown if decision.good).evidence
    assert all(one.says in page for one in found)
    passed = sum(one.verdict == "yes" for one in found)
    assert f"passed {passed} of {len(found)} checks" in page


def test_the_score_on_it_is_the_real_score(page):
    traps = sum(not offer.good for shopper in SHOPPERS for offer in shopper.listing)
    listings = sum(len(shopper.listing) for shopper in SHOPPERS)
    by_price = score.score_judge(SHOPPERS, lambda _: score.price_only)
    by_rules = score.score_judge(SHOPPERS, lambda _: RuleJudge())
    assert f"{listings} made-up listings" in page
    assert f"{traps} are traps" in page
    assert f"Comparing prices {len(by_price.wrong_alerts)} wrong alerts" in page
    assert f"Tipoff's rules {len(by_rules.wrong_alerts)} wrong alerts" in page
    assert not by_rules.missed


def test_it_needs_nothing_that_the_security_rules_block():
    for name in sorted(page.name for page in STATIC.glob("*.html")):
        markup = (STATIC / name).read_text()
        assert not re.search(
            r"<style|\sstyle=|\son\w+=|<script(?![^>]*src=)|(?:src|href)=\"(?:https?:)?//", markup
        )
        for path in re.findall(r'(?:src|href)="/static/([^"]+)"', markup):
            assert (STATIC / path).exists(), path
