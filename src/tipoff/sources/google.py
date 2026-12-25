"""Finding flights, hotels and events on Google, through SerpApi (https://serpapi.com).

Google has no search that programs may use, and airlines and hotels don't publish their prices. SerpApi
does the searching. It needs a key, and its free plan has 250 searches a month, so each one counts.
"""

import math
import re
from collections.abc import Callable
from datetime import date
from urllib.parse import quote, urlsplit

import httpx2
from pydantic import SecretStr

from tipoff.airports import airport_codes, city_of
from tipoff.models import TOO_EXPENSIVE, Listing, NewWatch, Watch, format_day, format_length, format_money
from tipoff.sources import SourceError
from tipoff.sources.fetch import Fetcher
from tipoff.sources.page import read_listing

ADDRESS = "https://serpapi.com/search"
ANY_HOTEL = "hotels"  # what a hotel watch asks for when no hotel was named
MOST_PAGES = 4  # ticket pages opened in one check
RATED_WELL = "7"  # Google's code for 3.5 stars and up
NO_KEY = (
    "Flights, hotels and event searches need a free SerpApi key. "
    "Put it in the .env file as TIPOFF_SERPAPI_KEY. The README shows how."
)
CHANGED = "Google's answer has changed, and I can't read it any more."
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
COMMON = {
    "a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with", "near",
    "live", "concert", "concerts", "event", "events", "festival", "festivals", "show", "shows", "tour",
    "ticket", "tickets", "match", "matches", "game", "games", "sport", "sports", "music",
    "hotel", "hotels", "resort", "resorts", "spa", "inn",
}  # fmt: skip


class Google:
    def __init__(
        self,
        key: SecretStr | str | None,
        country: str,
        currency: str,
        fetcher: Fetcher,
        transport: httpx2.BaseTransport | None = None,
    ):
        self._key = key.get_secret_value() if isinstance(key, SecretStr) else key
        self._country = country
        self._currency = currency
        self._fetcher = fetcher
        self._client = httpx2.Client(transport=transport, timeout=60)  # a fresh search can take a while

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    def check_key(self) -> None:
        if not self.has_key:
            raise SourceError(NO_KEY)

    def search(self, watch: Watch | NewWatch, max_price: int | None = None) -> list[Listing]:
        """What's on offer now. Flights come with the cheapest first, the others in Google's order."""
        if watch.kind == "flight":
            return self._flights(watch)
        if watch.kind == "hotel":
            return self._hotels(watch, max_price)
        return self._events(watch)

    # --- flights ------------------------------------------------------------------

    def _flights(self, watch: Watch | NewWatch) -> list[Listing]:
        answer = self._ask(
            "google_flights",
            departure_id=airport_codes(watch.origin),
            arrival_id=airport_codes(watch.place),
            outbound_date=watch.starts_on,
            return_date=watch.ends_on,
            type=1 if watch.ends_on else 2,
            adults=watch.people,
            stops=1 if watch.nonstop else 0,
        )
        offers = _offers(answer, "best_flights") + _offers(answer, "other_flights")
        found = self._read_all(offers, lambda offer: self._flight(watch, offer))
        found.sort(key=lambda item: item.price)
        if not found:
            return []
        facts = {"fastest": min(item.facts["minutes"] for item in found)}
        match answer.get("price_insights"):
            # Google may give its usual prices for one person. They only help if they're about these flights.
            case {"lowest_price": lowest, "typical_price_range": [usual, *_]}:
                if _paise(lowest) == found[0].price:
                    facts["usual"] = _paise(usual)
        for item in found:
            item.facts.update(facts)
        return found

    def _flight(self, watch: Watch | NewWatch, offer: dict) -> Listing | None:
        if (price := _paise(offer["price"])) is None:
            return None
        legs = offer["flights"]
        start, end = legs[0]["departure_airport"], legs[-1]["arrival_airport"]
        (day, leaves), (last_day, lands) = start["time"].split(), end["time"].split()
        days_later = (date.fromisoformat(last_day) - date.fromisoformat(day)).days
        waits = offer.get("layovers") or []

        title = f"{format_day(date.fromisoformat(day))}, {leaves} to {lands}"
        title += {0: "", 1: " the next day"}.get(days_later, f" {days_later} days later")
        stops = max(len(legs) - 1, len(waits))
        title += f", {_count(stops, 'stop')}" if stops else ", non-stop"

        length = format_length(offer["total_duration"])
        if waits:
            length += ", with " + " and ".join(
                f"{format_length(wait['duration'])} in {city_of(wait['id'])}" for wait in waits
            )
        parts = [length, f"From {start.get('name', start['id'])} to {end.get('name', end['id'])}"]
        if watch.ends_on:
            parts.append(f"The price includes the way back on {format_day(watch.ends_on)}")
        if watch.people > 1:
            parts.append(f"The price is for {watch.people} people")
        parts += [str(extra) for extra in offer.get("extensions") or []]
        numbers = [leg.get("flight_number") or leg["departure_airport"]["time"] for leg in legs]
        return Listing(
            id=" ".join([day, *numbers]),
            title=title,
            price=price,
            currency=self._currency,
            available=True,
            url=self._flights_link(watch, start["id"], end["id"]),
            source="google",
            kind="flight",
            seller=", ".join(dict.fromkeys(leg["airline"] for leg in legs)),
            description=". ".join(parts) + ".",
            facts={
                "minutes": offer["total_duration"],
                "longest wait": max((wait["duration"] for wait in waits), default=0),
            },
        )  # fmt: skip

    def _flights_link(self, watch: Watch | NewWatch, start: str, end: str) -> str:
        """Google Flights fills in its form from a sentence like this one."""
        words = f"Flights from {start} to {end} on {watch.starts_on}"
        words = f"nonstop {words}" if watch.nonstop else words
        words += f" through {watch.ends_on}" if watch.ends_on else " one way"
        words += f" for {watch.people} adults" if watch.people > 1 else ""
        return f"https://www.google.com/travel/flights?q={quote(words)}&{self._language()}"

    # --- hotels -------------------------------------------------------------------

    def _hotels(self, watch: Watch | NewWatch, max_price: int | None) -> list[Listing]:
        any_hotel = watch.query == ANY_HOTEL
        answer = self._ask(
            "google_hotels",
            q=f"hotels in {watch.place}" if any_hotel else f"{watch.query} {watch.place}".strip(),
            check_in_date=watch.starts_on,
            check_out_date=watch.ends_on,
            adults=watch.people,
            max_price=max_price and max_price // 100,
            rating=RATED_WELL if any_hotel else None,
        )
        offers = _offers(answer, "properties")
        if not offers and answer.get("name"):  # there's only one hotel with that name
            offers = [answer]
        if not any_hotel and offers:
            named = self._called(watch, offers, "name")
            if not named:
                raise SourceError(f"I couldn't find a hotel called “{watch.query}”. Check its name.")
            offers = named[:1]
        return self._read_all(offers, lambda offer: self._hotel(watch, offer))

    def _hotel(self, watch: Watch | NewWatch, offer: dict) -> Listing | None:
        name = offer["name"]
        price = _paise((offer.get("rate_per_night") or {}).get("extracted_lowest"))
        if price is None:
            return None  # full on those days
        nights = (watch.ends_on - watch.starts_on).days
        total = _paise((offer.get("total_rate") or {}).get("extracted_lowest"))
        rating = _number(offer.get("overall_rating"))
        facts = {
            "rating": rating and round(rating, 1),
            "reviews": _number(offer.get("reviews")),
            "deal": offer.get("deal"),
        }
        parts = [
            total and f"{format_money(total, self._currency)} for {_count(nights, 'night')}",
            offer.get("hotel_class"),
            (offer.get("description") or "").rstrip("."),
            ", ".join(map(str, (offer.get("amenities") or [])[:8])),
            offer.get("free_cancellation") is True and "Free cancellation",
        ]
        images = offer.get("images") or [{}]
        words = quote(f"{name} {watch.place}".strip())
        return Listing(
            id=str(offer.get("property_token") or name),
            title=name,
            price=price,
            currency=self._currency,
            available=True,
            url=f"https://www.google.com/travel/search?q={words}&{self._language()}",
            source="google",
            kind="hotel",
            seller=str(((offer.get("prices") or [{}])[0]).get("source") or ""),
            description=". ".join(part for part in parts if part) + ".",
            picture=_https(images[0].get("thumbnail")),
            facts={fact: value for fact, value in facts.items() if value is not None},
        )

    # --- events -------------------------------------------------------------------

    def _events(self, watch: Watch | NewWatch) -> list[Listing]:
        answer = self._ask("google_events", q=f"{watch.query} {watch.place}".strip())
        fitting = self._called(watch, _offers(answer, "events_results"), "title")
        found = self._read_all(fitting[:MOST_PAGES], self._event)
        return [item for item in found if _is_in_time(watch, item.facts.get("starts"))]

    def _event(self, offer: dict) -> Listing | None:
        tickets = offer.get("ticket_info") or []
        tickets.sort(key=lambda one: one.get("link_type") != "tickets")  # the others only tell more about it
        if not tickets:
            return None
        link = tickets[0]["link"]
        when, venue = offer.get("date") or {}, offer.get("venue") or {}
        address = offer.get("address") or []
        place = venue.get("name") or (address[0] if address else "")
        page = self._ticket_page(link)
        starts = (page and page.facts.get("starts")) or _coming_day(when.get("start_date"))
        return Listing(
            id=link,
            title=offer["title"],
            price=page.price if page else None,
            currency=page.currency if page else self._currency,
            available=page.available if page else True,
            url=link,
            source="google",
            kind="event",
            seller=str(tickets[0].get("source") or urlsplit(link).hostname or ""),
            description=". ".join(filter(None, [when.get("when"), place, page and page.description])),
            picture=_https(offer.get("thumbnail")) or (page.picture if page else ""),
            facts=(page.facts if page else {})
            | {fact: value for fact, value in (("starts", starts), ("where", place)) if value},
        )

    def _ticket_page(self, link: str) -> Listing | None:
        """Google doesn't say what tickets cost, so ask the page that sells them."""
        try:
            # Without the part after "?", which only tells the site where a visitor came from.
            page = read_listing(self._fetcher.get(link.partition("?")[0]), link)
        except SourceError:
            return None
        return page if page.kind == "event" else None

    # --- asking -------------------------------------------------------------------

    def _ask(self, engine: str, **question) -> dict:
        self.check_key()
        settings = {"currency": self._currency} if engine != "google_events" else {}
        settings |= {"engine": engine, "gl": self._country.lower(), "hl": "en", "api_key": self._key}
        question = {name: str(value) for name, value in question.items() if value is not None}
        # The key is part of the address, and errors from the library show the address. So they stop here.
        try:
            response = self._client.get(ADDRESS, params=question | settings)
            answer = response.json()
        except (httpx2.HTTPError, ValueError):
            raise SourceError("SerpApi isn't answering.") from None
        problem = str(answer.get("error") or "") if isinstance(answer, dict) else "an odd answer"
        if response.status_code == 401:
            raise SourceError("SerpApi didn't accept your key. Check TIPOFF_SERPAPI_KEY in the .env file.")
        if response.status_code == 429:
            if "run out" in problem:
                raise SourceError("This month's SerpApi searches are used up.")
            raise SourceError("SerpApi asked me to slow down.")
        if "returned any results" in problem:
            return {}
        if response.status_code >= 500 or not isinstance(answer, dict):
            raise SourceError("SerpApi isn't answering.")
        if problem or response.status_code >= 400:
            raise SourceError(f"SerpApi said: {problem.replace(self._key, '…')[:200]}")
        return answer

    def _called(self, watch: Watch | NewWatch, offers: list, name: str) -> list[dict]:
        """The offers that carry the name you asked for."""
        return self._read_all(
            offers, lambda offer: offer if _mentions(offer[name], watch.query, watch.place) else None
        )

    def _read_all(self, offers: list, read: Callable) -> list:
        """Skip an odd one, but say so when nothing at all can be read."""
        found, odd = [], 0
        for offer in offers:
            try:
                item = read(offer)
            except (AttributeError, IndexError, KeyError, TypeError, ValueError):
                odd += 1
            else:
                found += [item] if item else []
        if offers and odd == len(offers):
            raise SourceError(CHANGED)
        return found

    def _language(self) -> str:
        return f"curr={self._currency}&gl={self._country.lower()}&hl=en"


def _offers(answer: dict, name: str) -> list:
    offers = answer.get(name) or []
    if not isinstance(offers, list):
        raise SourceError(CHANGED)
    return offers


def _number(value) -> float | None:
    is_one = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    return value if is_one else None


def _paise(price) -> int | None:
    paise = round((_number(price) or 0) * 100)
    return paise if 0 < paise < TOO_EXPENSIVE else None


def _https(address) -> str:
    return address if isinstance(address, str) and address.startswith("https://") else ""


def _mentions(title, query: str, place: str) -> bool:
    """Whether every word that matters is in the title. Words like "concert" and the city don't count."""
    if not isinstance(title, str):
        return False
    skip = COMMON | set(_words(place))
    return set(_words(query)) - skip <= set(_words(title))


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("'", "").replace("’", ""))


def _is_in_time(watch: Watch | NewWatch, starts: date | None) -> bool:
    if starts is None:
        return True  # better to show one too many than to hide it
    first = max(watch.starts_on or date.min, date.today())
    return first <= starts <= (watch.ends_on or date.max)


def _coming_day(text) -> date | None:
    """Google writes "Feb 20" and leaves out the year, which is the next time that day comes."""
    today = date.today()
    found = re.match(r"([A-Za-z]{3})\w* (\d{1,2})\b", str(text or ""))
    if not found or found[1].lower() not in MONTHS:
        return None
    for year in (today.year, today.year + 1):
        try:
            day = date(year, MONTHS.index(found[1].lower()) + 1, int(found[2]))
        except ValueError:
            continue
        if day >= today:
            return day
    return None


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"
