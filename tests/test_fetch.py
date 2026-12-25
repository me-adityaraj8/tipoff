"""Opening links people paste, without letting a link reach this computer or home network."""

import httpx2
import pytest

from tipoff.sources import SourceError
from tipoff.sources.fetch import Fetcher, robots_allow

PUBLIC = "93.184.216.34"


def site(pages: dict, addresses: dict | None = None, own_port: int | None = None, own_host=None):
    """A pretend internet. Returns a fetcher and the list of requests it really made."""
    made = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        url = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        made.append((url, request.url.host))
        found = pages.get(url)
        if found is None:
            return httpx2.Response(404)
        if isinstance(found, httpx2.Response):
            return found
        return httpx2.Response(200, html=found)

    lookup = (addresses or {}).get
    fetcher = Fetcher(
        transport=httpx2.MockTransport(answer),
        lookup=lambda host: lookup(host, [PUBLIC]),
        own_port=own_port,
        own_host=own_host,
    )
    return fetcher, made


def test_a_public_page_is_read():
    fetcher, _ = site({"https://shop.example/lamp": "<h1>Lamp</h1>"})

    assert fetcher.get("https://shop.example/lamp") == "<h1>Lamp</h1>"


@pytest.mark.parametrize(
    ("url", "resolves_to"),
    [
        ("http://localhost/admin", ["127.0.0.1"]),
        ("http://127.0.0.1:5434/", ["127.0.0.1"]),
        ("http://[::1]/", ["::1"]),
        ("http://router.home/", ["192.168.1.1"]),
        ("http://metadata.example/", ["169.254.169.254"]),
        ("http://sneaky.example/", [PUBLIC, "10.0.0.5"]),
        ("http://mapped.example/", ["::ffff:127.0.0.1"]),
        ("http://nowhere.example/", []),
    ],
)
def test_links_into_private_networks_are_refused_before_anything_is_sent(url, resolves_to):
    fetcher, made = site({url: "secret"}, addresses={httpx2.URL(url).host: resolves_to})

    with pytest.raises(SourceError):
        fetcher.get(url)
    assert made == []


def test_a_public_link_cannot_redirect_into_a_private_network():
    fetcher, made = site(
        {
            "https://shop.example/go": httpx2.Response(302, headers={"location": "http://router.home/"}),
            "http://router.home/": "secret",
        },
        addresses={"router.home": ["192.168.1.1"]},
    )

    with pytest.raises(SourceError):
        fetcher.get("https://shop.example/go")
    assert all("router.home" not in url for url, _ in made)


def test_it_connects_to_the_address_it_checked():
    fetcher, made = site({"https://shop.example/lamp": "ok"}, addresses={"shop.example": ["93.184.216.99"]})
    fetcher.get("https://shop.example/lamp")

    assert ("https://shop.example/lamp", "93.184.216.99") in made


def test_ordinary_redirects_are_followed():
    fetcher, _ = site(
        {
            "https://shop.example/old": httpx2.Response(301, headers={"location": "/new"}),
            "https://shop.example/new": "moved here",
        }
    )

    assert fetcher.get("https://shop.example/old") == "moved here"


def test_a_link_with_broken_characters_is_said_so():
    odd = "https://shop.example\x00/lamp"
    fetcher, _ = site({"https://shop.example/go": httpx2.Response(302, headers={"location": odd})})

    for link in (odd, "https://shop.example/go"):
        with pytest.raises(SourceError, match="isn't a link"):
            fetcher.get(link)


def test_endless_redirects_give_up():
    fetcher, made = site(
        {"https://shop.example/a": httpx2.Response(302, headers={"location": "https://shop.example/a"})}
    )

    with pytest.raises(SourceError):
        fetcher.get("https://shop.example/a")
    assert len(made) < 10


def test_our_own_practice_shop_is_the_only_local_page_allowed():
    fetcher, _ = site(
        {
            "http://127.0.0.1:8321/practice/lamp": "practice",
            "http://localhost:8321/practice/lamp": "practice",
            "http://127.0.0.1:8321/api/state": "private",
            "http://127.0.0.1:9999/practice/lamp": "another program",
        },
        addresses={"127.0.0.1": ["127.0.0.1"], "localhost": ["::1", "127.0.0.1"]},
        own_port=8321,
    )

    for host in ("127.0.0.1", "localhost"):
        assert fetcher.get(f"http://{host}:8321/practice/lamp") == "practice"
    for url in (
        "http://127.0.0.1:8321/api/state",
        "http://127.0.0.1:8321/practice/../api/state",
        "http://127.0.0.1:9999/practice/lamp",
    ):
        with pytest.raises(SourceError):
            fetcher.get(url)


def test_the_practice_shop_is_found_when_the_page_runs_in_another_container():
    fetcher, made = site(
        {"http://127.0.0.1:8321/practice/lamp": "practice"},
        addresses={"127.0.0.1": ["127.0.0.1"], "page": ["172.18.0.3"]},
        own_port=8321,
        own_host="page",
    )

    assert fetcher.get("http://127.0.0.1:8321/practice/lamp") == "practice"
    assert made == [("http://127.0.0.1:8321/practice/lamp", "172.18.0.3")]
    with pytest.raises(SourceError):  # the rest of that container stays out of reach
        fetcher.get("http://page:8321/practice/lamp")


def test_a_shop_that_forbids_automatic_visits_is_respected():
    fetcher, made = site(
        {
            "https://shop.example/robots.txt": "User-agent: *\nDisallow: /private",
            "https://shop.example/private/lamp": "should not be read",
        }
    )

    with pytest.raises(SourceError, match="doesn't allow"):
        fetcher.get("https://shop.example/private/lamp")
    assert [url for url, _ in made] == ["https://shop.example/robots.txt"]


@pytest.mark.parametrize(
    ("status", "message"),
    [(403, "blocks"), (429, "slow down"), (404, "doesn't exist"), (503, "isn't working")],
)
def test_problems_are_explained_in_plain_words(status, message):
    fetcher, _ = site({"https://tickets.example/show": httpx2.Response(status)})

    with pytest.raises(SourceError, match=message) as problem:
        fetcher.get("https://tickets.example/show")
    assert "shop" not in str(problem.value)  # it may be a ticket site


def test_a_huge_page_is_not_downloaded_in_full():
    fetcher, _ = site({"https://shop.example/huge": "x" * 6_000_000})

    with pytest.raises(SourceError, match="too big"):
        fetcher.get("https://shop.example/huge")


@pytest.mark.parametrize(
    ("rules", "path", "allowed"),
    [
        ("", "/lamp", True),
        ("User-agent: *\nDisallow:", "/lamp", True),
        ("User-agent: *\nDisallow: /", "/lamp", False),
        ("User-agent: *\nDisallow: /cart", "/lamp", True),
        ("User-agent: *\nDisallow: /cart", "/cart/add", False),
        ("User-agent: GPTBot\nDisallow: /", "/lamp", True),
        ("User-agent: Tipoff\nDisallow: /\n\nUser-agent: *\nAllow: /", "/lamp", False),
        ("User-agent: *\nDisallow: /products\nAllow: /products/lamp", "/products/lamp", True),
        ("User-agent: *\nDisallow: /*?sort=", "/lamps?sort=price", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/manual.pdf", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/manual.pdf.html", True),
        ("User-agent: a\nUser-agent: *\nDisallow: /x # no bots", "/x", False),
    ],
)
def test_robots_rules(rules, path, allowed):
    assert robots_allow(rules, path) is allowed
