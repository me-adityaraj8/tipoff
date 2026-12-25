"""Opening web pages safely.

People paste links, and a link can point anywhere, including this computer or the home router.
So every address is looked up and checked first, and again after each redirect. The request then
goes to the exact address that was checked, so it can't change in between.
"""

import ipaddress
import socket
import time
from collections.abc import Callable

import httpx2

from tipoff.sources import SourceError

USER_AGENT = "Mozilla/5.0 (compatible; Tipoff/0.1; personal price watcher)"
MAX_BYTES = 5_000_000
MAX_REDIRECTS = 5
ROBOTS_KEPT_FOR = 3600  # seconds


def find_addresses(host: str) -> list[str]:
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        return []


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class Fetcher:
    def __init__(
        self,
        transport: httpx2.BaseTransport | None = None,
        lookup: Callable[[str], list[str]] = find_addresses,
        own_port: int | None = None,
        own_host: str | None = None,
    ):
        self._client = httpx2.Client(
            transport=transport, timeout=10, follow_redirects=False, headers={"user-agent": USER_AGENT}
        )
        self._lookup = lookup
        # The built-in practice shop is the only local site it may open. `own_host` is where the page runs, if
        # that's another container. Links still say 127.0.0.1, because that's what your browser needs.
        self._own_host = own_host
        self._own_site = tuple(f"http://{name}:{own_port}/practice/" for name in ("127.0.0.1", "localhost"))
        self._robots: dict[str, tuple[float, str]] = {}

    def get(self, url: str, most: int = MAX_BYTES) -> str:
        """Return a page's HTML, or raise SourceError with a reason a person can read."""
        status, body = self._open(url, follow_robots=True, most=most)
        if status < 400:
            return body
        if status in (401, 403):
            raise SourceError("That website blocks automatic visits, so I can't read its price.")
        if status in (404, 410):
            raise SourceError("That page doesn't exist any more.")
        if status == 429:
            raise SourceError("That website asked me to slow down.")
        raise SourceError("That website isn't working right now.")

    def _open(self, url: str, follow_robots: bool, most: int = MAX_BYTES) -> tuple[int, str]:
        target = _parse(url)
        for _ in range(MAX_REDIRECTS + 1):
            if follow_robots and not self._is_own(target):
                self._check_robots(target)
            status, location, body = self._send(target, most)
            if location is None:
                return status, body
            target = _parse(location, target)
        raise SourceError("That link keeps redirecting, so I can't open it.")

    def _send(self, target: httpx2.URL, most: int) -> tuple[int, str | None, str]:
        address = self._checked_address(target)
        try:
            with self._client.stream(
                "GET",
                target.copy_with(host=address),
                headers={"host": target.netloc.decode()},
                extensions={"sni_hostname": target.host},  # so the shop's certificate is still checked
            ) as response:
                if response.has_redirect_location:
                    return response.status_code, response.headers["location"], ""
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > most:
                        raise SourceError("That page is too big to read.")
                text = body.decode(response.charset_encoding or "utf-8", errors="replace")
                return response.status_code, None, text
        except httpx2.TransportError as problem:
            raise SourceError("I couldn't reach that website.") from problem

    def _checked_address(self, target: httpx2.URL) -> str:
        if target.scheme not in ("http", "https"):
            raise SourceError("Only links that start with http or https work here.")
        is_own = self._is_own(target)
        addresses = self._lookup(self._own_host if is_own and self._own_host else target.host)
        if not addresses:
            raise SourceError("I couldn't find that website.")
        if not is_own and not all(_is_public(address) for address in addresses):
            raise SourceError("That link points inside a private network, so I won't open it.")
        return min(addresses, key=lambda address: ":" in address)  # an IPv4 address if there is one

    def _is_own(self, target: httpx2.URL) -> bool:
        return str(target).startswith(self._own_site)

    def _check_robots(self, target: httpx2.URL) -> None:
        site = f"{target.scheme}://{target.netloc.decode()}"
        saved_at, rules = self._robots.get(site, (0.0, ""))
        if time.monotonic() - saved_at > ROBOTS_KEPT_FOR or site not in self._robots:
            status, body = self._open(f"{site}/robots.txt", follow_robots=False)
            if status >= 500:
                raise SourceError("That website isn't working right now.")
            rules = body if status < 400 else ""  # no robots.txt means no restrictions
            self._robots[site] = (time.monotonic(), rules)
        if not robots_allow(rules, target.raw_path.decode()):
            raise SourceError("That website doesn't allow automatic visits to this page.")


def _parse(link: str, start: httpx2.URL | None = None) -> httpx2.URL:
    try:
        return start.join(link) if start else httpx2.URL(link)
    except httpx2.InvalidURL:
        raise SourceError("That isn't a link I can open.") from None


def robots_allow(text: str, path: str, agent: str = "tipoff") -> bool:
    """Read a robots.txt file. The longest matching rule wins, and "allow" wins a tie."""
    rules_for: dict[str, list[tuple[bool, str]]] = {}
    agents: list[str] = []
    in_rules = False
    for line in text.splitlines():
        field, _, value = line.partition("#")[0].partition(":")
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if in_rules:
                agents, in_rules = [], False
            agents.append(value.lower())
            rules_for.setdefault(value.lower(), [])
        elif field in ("allow", "disallow"):
            in_rules = True
            if value:
                for name in agents:
                    rules_for[name].append((field == "allow", value))

    rules = rules_for.get(agent, rules_for.get("*", []))
    matching = [(len(pattern), allowed) for allowed, pattern in rules if _matches(pattern, path)]
    return max(matching, default=(0, True))[1]


def _matches(pattern: str, path: str) -> bool:
    """In robots rules, * stands for anything and a final $ means the path must end there."""
    must_end = pattern.endswith("$")
    first, *rest = pattern.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    path = path[len(first) :]
    if not rest:
        return not must_end or path == ""
    *middle, last = rest
    for part in middle:
        _, found, path = path.partition(part) if part else ("", True, path)
        if not found:
            return False
    return path.endswith(last) if must_end else last in path
