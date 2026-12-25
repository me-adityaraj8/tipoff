"""How long a shop's web address has existed.

Fake shops rarely live long, so a young address together with a very low price is a warning. The registries
of the internet answer this for free (RDAP, the successor of whois), and the answer never changes.
"""

import json
import threading
import time
from datetime import date
from ipaddress import ip_address
from urllib.parse import urlsplit

from tipoff.sources import SourceError
from tipoff.sources.fetch import Fetcher
from tipoff.store import Store

REGISTRIES = "https://rdap.org/domain/"  # forwards each question to the right registry
SHARED = ("myshopify.com", "blogspot.com", "wordpress.com", "github.io", "netlify.app", "vercel.app")
IN_THE_MIDDLE = {"co", "com", "net", "org", "firm", "gen", "ind", "gov", "ac", "edu"}  # kirana.co.in


def own_address(link: str) -> str | None:
    """The part of a link that someone registered, or None if the shop has no address of its own."""
    host = (urlsplit(link).hostname or "").lower()
    try:
        ip_address(host)
        return None
    except ValueError:
        pass
    parts = host.split(".")
    if len(parts) < 2 or host.endswith(SHARED):
        return None
    has_middle = len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in IN_THE_MIDDLE
    return ".".join(parts[-3 if has_middle else -2 :])


class Ages:
    def __init__(self, store: Store, fetcher: Fetcher, rest: float = 1.0):
        self._store = store
        self._fetcher = fetcher
        self._rest = rest  # seconds. The registries refuse quick questions
        self._one_at_a_time = threading.Lock()

    def __call__(self, link: str) -> date | None:
        """The day the address was registered, or None if that can't be found out."""
        address = own_address(link)
        if address is None:
            return None
        with self._one_at_a_time:
            known = self._store.site(address)
            if known is None:
                known = {"registered_on": self._ask(address)}
                self._store.save_site(address, known["registered_on"])
                time.sleep(self._rest)
        return known["registered_on"]

    def _ask(self, address: str, tries: int = 2) -> date | None:
        try:
            answer = json.loads(self._fetcher.get(f"{REGISTRIES}{address}"))
        except SourceError:  # some registries are slow to wake up
            return self._ask(address, tries - 1) if tries > 1 else None
        except ValueError:
            return None
        try:
            days = [
                event["eventDate"] for event in answer["events"] if event["eventAction"] == "registration"
            ]
            return date.fromisoformat(days[0][:10])
        except (ValueError, KeyError, TypeError, IndexError):
            return None
