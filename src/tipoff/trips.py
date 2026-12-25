"""Starting to watch a flight, a hotel or an event that was described in words.

The chat agent, the web form and pasted travel links all come through here, so the same checks apply.
"""

import re
from datetime import date, datetime
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import BaseModel, Field

from tipoff.airports import airport_codes, city_of
from tipoff.models import Channel, Kind, Listing, NewWatch, Problem, Watch, in_paise
from tipoff.settings import Settings
from tipoff.sources.google import ANY_HOTEL, Google
from tipoff.store import Store

DEFAULT_HOURS = 24
LEAST_HOURS = 12  # SerpApi's free plan has 250 searches a month, or about 8 a day
MOST_NIGHTS = 30
ANY_PRICE = 10**9  # rupees


class SearchTrip(BaseModel):
    kind: Literal["flight", "hotel", "event"]
    words: str = Field(
        description="For an event: the artist, team or event. For a hotel: its name, only if they want that "
        "one. Otherwise empty"
    )
    origin: str = Field(description="For a flight: the city it leaves from. Otherwise empty")
    place: str = Field(description="The city: where the flight lands, or where the hotel or event is")
    starts_on: str = Field(
        description="As 2027-02-14: the day of the flight, the check-in, or an event's first possible day. "
        "Empty for any day, which only works for an event"
    )
    ends_on: str = Field(
        description="As 2027-02-18: the flight back, the check-out, or the last day an event may be on. "
        "Empty for a one-way flight"
    )
    people: int = Field(description="Adults, from 1 to 9")
    nonstop: bool = Field(description="True only if they want a flight without stops")


class StartTrip(SearchTrip):
    target_price: float | None = Field(
        description="Alert at or below this price. A flight's price is for everyone together, there and "
        "back. A hotel's is for one night. Null only for an event, to hear when tickets appear"
    )
    wants: str = Field(description="Other wishes in their own words. Empty if none")
    channels: list[Channel] = Field(description="Where to send alerts. Use browser unless they ask")
    check_every_hours: int | None = Field(description="From 12 to 168. Null for once a day")


def start_trip(wanted: StartTrip, store: Store, google: Google, settings: Settings) -> Watch:
    settings.check_channels(wanted.channels)
    new = as_watch(wanted, settings)
    google.check_key()
    return store.add_watch(new)


def search_trip(wanted: SearchTrip, google: Google, settings: Settings) -> list[Listing]:
    """Look once, without starting a watch."""
    anything = {"target_price": ANY_PRICE, "wants": "", "channels": ["browser"], "check_every_hours": None}
    return google.search(as_watch(StartTrip(**wanted.model_dump(), **anything), settings))


def as_watch(wanted: StartTrip, settings: Settings) -> NewWatch:
    """Check a trip and turn it into a watch that isn't saved yet."""
    words, place = " ".join(wanted.words.split()), city_of(wanted.place)
    starts_on, ends_on = _day(wanted.starts_on), _day(wanted.ends_on)
    origin = ""
    if wanted.kind == "flight":
        origin, words = city_of(wanted.origin), "flights"
        title = f"{origin} to {place}"
    elif wanted.kind == "hotel":
        title = ", ".join(filter(None, [words, place])) if words else f"Hotels in {place}"
        words = words or ANY_HOTEL
    else:
        title = ", ".join(filter(None, [words, place]))

    if wanted.kind == "flight":
        _check_route(origin, place)
    elif wanted.kind == "hotel" and words == ANY_HOTEL and not place:
        raise Problem("Which city should the hotel be in?")
    elif wanted.kind == "event" and not words:
        raise Problem("Which artist, team or event?")

    hours = wanted.check_every_hours
    new = NewWatch(
        kind=wanted.kind,
        title=title[:120],
        query=words,
        origin=origin,
        place=place,
        starts_on=starts_on,
        ends_on=ends_on,
        people=wanted.people,
        nonstop=wanted.nonstop and wanted.kind == "flight",
        wants=wanted.wants,
        target_price=in_paise(wanted.target_price),
        currency=settings.currency,
        channels=wanted.channels,
        check_every_hours=DEFAULT_HOURS if hours is None else hours,
    )
    check_trip(new.kind, new.starts_on, new.ends_on, new.check_every_hours)
    return new


def check_trip(kind: Kind, starts_on: date | None, ends_on: date | None, hours: int) -> None:
    """What must hold for every trip, also after a change."""
    if hours < LEAST_HOURS:
        raise Problem("Searches are counted, so check every 12 hours at most.")
    if kind == "flight" and not starts_on:
        raise Problem("On which day is the flight?")
    if kind == "hotel":
        if not starts_on or not ends_on:
            raise Problem("On which days do you check in and check out?")
        nights = (ends_on - starts_on).days
        if nights == 0:
            raise Problem("You check in and check out on the same day.")
        if nights > MOST_NIGHTS:
            raise Problem("A hotel can be watched for up to 30 nights.")
    last_chance = (ends_on or starts_on) if kind == "event" else starts_on
    if last_chance and last_chance < date.today():
        raise Problem("That day has already passed.")


def _check_route(origin: str, place: str) -> None:
    if not origin:
        raise Problem("Which city do you fly from? I need where the flight leaves from and where it lands.")
    if not place:
        raise Problem("Which city do you fly to?")
    if airport_codes(origin) == airport_codes(place):
        raise Problem("The flight leaves from and lands in the same city.")


def _day(text: str) -> date | None:
    if not text.strip():
        return None
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        raise Problem(f"“{text}” isn't a day I can read. Write it like 2027-02-14.") from None


# --- pasted travel links ----------------------------------------------------------

TRAVEL_SITES = re.compile(
    r"(^|\.)(makemytrip|goibibo|cleartrip|ixigo|easemytrip|yatra|skyscanner|kayak|booking|agoda|expedia"
    r"|airbnb|trivago|goindigo|airindia)\.(com|in|net|co\.in)$"
)
GOOGLE_WORDS = re.compile(
    r"(?P<nonstop>nonstop )?flights from (?P<origin>[A-Z,]+) to (?P<place>[A-Z,]+) on (?P<day>[\d-]+)"
    r"(?: through (?P<back>[\d-]+))?(?: one way)?(?: for (?P<people>\d) adults)?$",
    re.I,
)


def is_travel_site(link: str) -> bool:
    try:
        parts = urlsplit(link)
        host = parts.hostname or ""
    except ValueError:
        return False
    return bool(TRAVEL_SITES.search(host)) or (host == "www.google.com" and parts.path.startswith("/travel/"))


def read_travel_link(link: str) -> SearchTrip | None:
    """What a link to a travel site searches for, read from its address alone. None if it doesn't say.

    Those sites don't let programs read their pages. Their links already hold the cities and the days.
    """
    if not is_travel_site(link):
        return None
    parts = urlsplit(link)
    given = {name: values[0] for name, values in parse_qs(parts.query).items()}
    steps = [unquote(step) for step in parts.path.split("/") if step]
    site = TRAVEL_SITES.search(parts.hostname)
    reader = _READERS.get(site[2] if site else "google")
    try:
        return reader(steps, given) if reader else None
    except (IndexError, KeyError, ValueError):
        return None


def _makemytrip(steps: list[str], given: dict[str, str]) -> SearchTrip | None:
    if steps[0] != "flight":
        return None
    legs = [leg.split("-") for leg in given["itinerary"].split("_")]  # DEL-GOI-14/02/2027
    days = [datetime.strptime(day, "%d/%m/%Y").date() for _, _, day in legs]
    people = re.search(r"A-(\d)", given.get("paxType", ""))
    there = legs[0]
    comes_back = len(legs) == 2 and legs[1][:2] == [there[1], there[0]]
    if len(legs) > 1 and not comes_back:
        return None
    return _flight(there[0], there[1], days[0], days[1] if comes_back else None, people and people[1])


def _skyscanner(steps: list[str], given: dict[str, str]) -> SearchTrip | None:
    start = steps.index("flights")
    origin, place, *days = steps[start + 1 : start + 5]
    days = [datetime.strptime(day, "%y%m%d").date() for day in days]
    return _flight(origin, place, days[0], days[1] if len(days) > 1 else None, given.get("adultsv2"))


def _kayak(steps: list[str], given: dict[str, str]) -> SearchTrip | None:
    start = steps.index("flights")
    origin, place = steps[start + 1].split("-")
    rest = steps[start + 2 :]
    days = [date.fromisoformat(step) for step in rest if re.fullmatch(r"\d{4}-\d\d-\d\d", step)]
    people = next((step[0] for step in rest if re.fullmatch(r"\dadults", step)), None)
    return _flight(origin, place, days[0], days[1] if len(days) > 1 else None, people)


def _google(steps: list[str], given: dict[str, str]) -> SearchTrip | None:
    """Only links in words, such as Tipoff's own. Google's other links are in a code of its own."""
    if found := GOOGLE_WORDS.match(given["q"]):
        back = found["back"] and date.fromisoformat(found["back"])
        day = date.fromisoformat(found["day"])
        return _flight(found["origin"], found["place"], day, back, found["people"], bool(found["nonstop"]))
    return None


def _booking(steps: list[str], given: dict[str, str]) -> SearchTrip | None:
    days = {}
    for name, field in (("checkin", "starts_on"), ("checkout", "ends_on")):
        days[field] = str(date.fromisoformat(given[name])) if name in given else ""
    if steps[0] == "hotel":  # /hotel/in/taj-fort-aguada.en-gb.html
        words, place = steps[2].split(".")[0].replace("-", " ").title(), ""
    else:
        words, place = "", given["ss"]
    people = int(given.get("group_adults", 2))
    return SearchTrip(
        kind="hotel", words=words, origin="", place=place, people=people, nonstop=False, **days
    )  # fmt: skip


def _flight(origin, place, day: date, back: date | None, people=None, nonstop=False) -> SearchTrip:
    return SearchTrip(
        kind="flight",
        words="",
        origin=city_of(origin),
        place=city_of(place),
        starts_on=str(day),
        ends_on=str(back or ""),
        people=int(people or 1),
        nonstop=nonstop,
    )


_READERS = {
    "makemytrip": _makemytrip,
    "skyscanner": _skyscanner,
    "kayak": _kayak,
    "booking": _booking,
    "google": _google,
}
