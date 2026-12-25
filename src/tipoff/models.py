"""The few kinds of data that everything else passes around.

Money is always a whole number of paise (or cents), so nothing is lost to rounding.
"""

import hashlib
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Kind = Literal["shopping", "flight", "hotel", "event"]
Channel = Literal["browser", "telegram", "email"]
Status = Literal["active", "paused", "stopped"]
WantedCondition = Literal["new", "any"]
Sellers = Literal["any", "known"]  # known: only the big shops that Tipoff reads itself, and Amazon

TOO_EXPENSIVE = 10**12  # ₹1,000 crore, in paise. A price like that is a mistake.


class Problem(Exception):
    """Something the person should hear about, in words written for them.

    Any other error is a bug: it goes to the log, and the person only hears that something went wrong.
    """


class NoSuchWatch(Problem):
    pass


class Detail(BaseModel):
    """One thing that must be true of the item, such as Storage: 256 GB."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)

    # Their lengths are checked in NewWatch, because the AI's tools can't have limits in them.
    name: str = Field(description="Such as Storage, Colour or Size")
    value: str = Field(description="Such as 256 GB, Black or Blue, or UK 9")


class NewWatch(BaseModel):
    """What someone wants. The chat, a pasted link and the form all turn into one of these."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Kind = "shopping"
    title: str = Field(min_length=2, max_length=120)
    query: str | None = Field(default=None, min_length=2, max_length=200)  # what it is, without details
    url: str | None = Field(default=None, max_length=2000)
    details: list[Detail] = Field(default=[], max_length=8)  # what must be true of it
    avoid: list[str] = Field(default=[], max_length=10)  # words that rule it out
    wants: str = Field(default="", max_length=500)  # softer wishes, in their own words
    condition: WantedCondition = "new"
    sellers: Sellers = "any"
    target_price: int | None = Field(default=None, gt=0, lt=TOO_EXPENSIVE)
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    channels: list[Channel] = ["browser"]
    check_every_hours: int = Field(default=6, ge=1, le=168)
    # The rest is for flights, hotels and events.
    origin: str = Field(default="", max_length=80)  # where a flight leaves from
    place: str = Field(default="", max_length=80)
    starts_on: date | None = None
    ends_on: date | None = None
    people: int = Field(default=1, ge=1, le=9)
    nonstop: bool = False

    @field_validator("url")
    @classmethod
    def _is_a_web_address(cls, url: str | None) -> str | None:
        if url is not None:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError("The link must start with http:// or https://")
        return url

    @model_validator(mode="after")
    def _makes_sense(self) -> "NewWatch":
        words = [*self.avoid, *(part for detail in self.details for part in (detail.name, detail.value))]
        if not all(1 <= len(word) <= 60 for word in words):
            raise ValueError("Keep each detail between 1 and 60 characters")
        if not self.query and not self.url:
            raise ValueError("Describe the item or paste a link")
        if self.query and self.url:
            raise ValueError("Use a description or a link, not both")
        if self.query and self.target_price is None and self.kind != "event":
            raise ValueError("Set a price to wait for")
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("The last day is before the first")
        return self

    @property
    def search_words(self) -> str:
        return _search_words(self)


@dataclass(frozen=True)
class Watch:
    """A saved watch, as a worker or the web page sees it."""

    id: int
    kind: Kind
    title: str
    query: str | None
    url: str | None
    details: list[Detail]
    avoid: list[str]
    wants: str
    condition: WantedCondition
    sellers: Sellers
    target_price: int | None
    currency: str
    channels: list[Channel]
    check_every_hours: int
    origin: str
    place: str
    starts_on: date | None
    ends_on: date | None
    people: int
    nonstop: bool
    status: Status
    next_check_at: datetime
    last_check_at: datetime | None
    failures: int
    last_error: str | None
    created_at: datetime
    lock: UUID | None

    def __post_init__(self):  # the database gives back plain data
        details = [one if isinstance(one, Detail) else Detail(**one) for one in self.details]
        object.__setattr__(self, "details", details)

    @property
    def search_words(self) -> str:
        return _search_words(self)


def _search_words(watch: "NewWatch | Watch") -> str:
    """What to type into a shop's search: the item and its details."""
    return " ".join([watch.query, *(detail.value for detail in watch.details)]) if watch.query else ""


@dataclass(frozen=True)
class Listing:
    """One thing for sale, at one price, in one shop. A flight, a hotel room or a ticket counts too."""

    id: str
    title: str
    price: int | None  # None only for an event whose tickets have no price that can be read
    currency: str
    available: bool
    url: str
    source: Literal["catalog", "page", "google", "shop"]
    seller: str = ""
    condition: Literal["new", "used", "unknown"] = "unknown"
    description: str = ""
    full_price: int | None = None  # the crossed-out price, if the shop shows one
    picture: str = ""  # its web address
    kind: Kind = "shopping"
    facts: dict = field(default_factory=dict)  # what the judge needs to know and the title doesn't say

    def __post_init__(self):
        # One listing with broken characters could otherwise stop a whole check from being saved.
        for name in ("id", "title", "url", "seller", "description", "picture"):
            object.__setattr__(self, name, without_broken_characters(getattr(self, name)))
        facts = {name: _cleaned(value) for name, value in self.facts.items()}
        object.__setattr__(self, "facts", facts)
        for name in ("title", "seller"):  # some come with line breaks
            object.__setattr__(self, name, " ".join(getattr(self, name).split()))
        if not self.url.startswith(("https://", "http://")):  # it becomes a link that you click
            raise ValueError("A listing needs a web address.")

    @property
    def offer(self) -> str:
        """What stays the same when its price changes. At a big shop, every colour is the same offer."""
        return self.seller if self.source == "shop" else self.id

    @property
    def fingerprint(self) -> str:
        """Identifies this listing at this price. It can't be turned back into the price."""
        key = f"{self.source}|{self.id}|{self.price}|{self.currency}|{self.condition}"
        return hashlib.sha256(key.encode()).hexdigest()


@dataclass(frozen=True)
class Evidence:
    """One thing that was checked about a listing, and what came out."""

    about: Literal[
        "product", "version", "condition", "price", "payment", "stock", "seller", "page", "market", "history"
    ]
    verdict: Literal["yes", "no", "careful", "unknown"]  # any "no" turns the listing down
    says: str


@dataclass(frozen=True)
class Decision:
    """What the judge said about one listing, and why."""

    listing: Listing
    good: bool
    reason: str
    judged_by: str
    check_first: str = ""  # for a good one: what to look at before paying
    evidence: tuple[Evidence, ...] = ()  # everything that was checked before


def _cleaned(value):
    return without_broken_characters(value) if isinstance(value, str) else value


def without_broken_characters(text: str) -> str:
    """Drop the few characters that Postgres can't store or that can't be sent as UTF-8."""
    return text.encode("utf-8", "ignore").decode().replace("\x00", "")


def in_paise(price: float | None) -> int | None:
    if price is None:
        return None
    if not math.isfinite(price):
        raise Problem("That price isn't a number.")
    return round(price * 100)


def format_money(amount: int, currency: str) -> str:
    whole, part = divmod(amount, 100)
    digits = f"{whole:,}"
    if currency == "INR" and whole >= 1000:
        # Indian grouping: the last three digits, then pairs. 1,00,000 and not 100,000.
        head, tail = str(whole)[:-3], str(whole)[-3:]
        pairs = []
        while head:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        digits = ",".join([*pairs, tail])
    symbol = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(currency, f"{currency} ")
    return f"{symbol}{digits}" + (f".{part:02d}" if part else "")


def format_day(day: date) -> str:
    return f"{day.day} {day:%b}"


def format_length(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return " ".join(filter(None, [hours and f"{hours} h", rest and f"{rest} min"])) or "0 min"


def format_when(moment: datetime) -> str:
    """How people say it: 3 hours ago, or in 2 days."""
    seconds = (moment - datetime.now(UTC)).total_seconds()
    minutes = round(abs(seconds) / 60)
    if minutes == 0:
        return "just now"
    if minutes < 60:
        count, unit = minutes, "minute"
    elif minutes < 24 * 60:
        count, unit = round(minutes / 60), "hour"
    else:
        count, unit = round(minutes / (24 * 60)), "day"
    words = f"{count} {unit}" + ("" if count == 1 else "s")
    return f"in {words}" if seconds > 0 else f"{words} ago"


def in_plain_words(errors: list) -> str:
    """Turn validation errors into a sentence, such as "target price: Input should be a valid number"."""
    sentences = []
    for error in errors:
        field = next((str(part) for part in reversed(error["loc"]) if isinstance(part, str)), "")
        message = error["msg"].removeprefix("Value error, ")
        named = field and field != "body" and not error["msg"].startswith("Value error, ")
        sentences.append(f"{field.replace('_', ' ')}: {message}" if named else message)
    return ". ".join(sentences)
