"""The front page: the landing page as plain files, for a host that never sleeps."""

import re

import build_front
import pytest

from tipoff.web import STATIC

APP = "https://tipoff.example.com"


@pytest.fixture
def site(tmp_path):
    def build(**choices):
        build_front.build(tmp_path / "site", APP, **choices)
        return tmp_path / "site"

    return build


def test_it_shows_the_same_page_as_tipoff(site):
    def words(markup: str) -> list[str]:
        return re.sub(r"<[^>]+>", " ", markup).split()

    shown = (site() / "index.html").read_text()
    assert words(shown) == words((STATIC / "landing.html").read_text())


def test_the_ways_in_lead_to_tipoff_itself(site):
    links = re.findall(r'<a [^>]*href="([^"]+)"', (site() / "index.html").read_text())
    outside = {link for link in links if not link.startswith("#")}
    assert outside == {"./", f"{APP}/login", f"{APP}/join", f"{APP}/privacy"}


def test_every_file_it_uses_comes_along(site):
    folder = site()
    page = (folder / "index.html").read_text()
    files = re.findall(r'(?:src|srcset|href)="(static/[^"]+)"', page)
    assert "static/wake.js" in files
    for name in files:
        assert (folder / name).is_file(), name
    assert '="/' not in page  # it lives in a folder of someone else's address, so "/" is the wrong place


def test_it_may_only_load_its_own_files_and_ask_tipoff_for_a_picture(site):
    page = (site() / "index.html").read_text()
    rules = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert "default-src 'none'" in rules
    assert "script-src 'self'" in rules
    assert f"img-src 'self' {APP};" in rules
    assert page.index("Content-Security-Policy") < page.index("<script")


def test_it_knows_whether_people_can_sign_up_and_search_for_trips(site):
    def root(folder) -> str:
        return re.search(r"<html[^>]*>", (folder / "index.html").read_text()).group()

    assert root(site()) == '<html lang="en">'
    assert root(site(accounts=True)) == '<html lang="en" data-accounts data-products-only>'
    assert root(site(accounts=True, trips=True)) == '<html lang="en" data-accounts>'
