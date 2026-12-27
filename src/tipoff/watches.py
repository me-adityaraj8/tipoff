"""Starting and changing watches. Trips described in words start in trips.py.

The chat agent and the web form both come through here, so the same checks apply to both.
Prices come in the way people write them, in rupees, and are saved in paise.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from tipoff.models import (
    Channel,
    Detail,
    Listing,
    NewWatch,
    Problem,
    Sellers,
    WantedCondition,
    Watch,
    in_paise,
)
from tipoff.settings import Settings
from tipoff.sources.fetch import Fetcher
from tipoff.sources.page import read_listing
from tipoff.store import Store
from tipoff.trips import SearchTrip, check_trip, is_travel_site, read_travel_link


class StartWatch(BaseModel):
    title: str = Field(description="A short name for the item, such as iPhone 17 Pro 256 GB")
    search_words: str | None = Field(
        description="What the item is, such as brand and model, without its details. Null for a link"
    )
    link: str | None = Field(description="The link the person sent. Null for an item described in words")
    target_price: float | None = Field(
        description="Alert at or below this price, such as 100000 for ₹1 lakh. Null alerts on any drop, "
        "which only works for a link"
    )
    details: list[Detail] = Field(
        description="What must be true of it, such as storage, size or colour. Listings that say otherwise "
        "are turned down. Empty if they don't mind"
    )
    avoid: list[str] = Field(description="Words that rule a listing out, such as pro. Usually empty")
    condition: WantedCondition = Field(description="new, or any if second-hand is fine too")
    sellers: Sellers = Field(description="known if they only trust big shops, otherwise any")
    wants: str = Field(description="Softer wishes in their own words. Empty if none")
    channels: list[Channel] = Field(description="Where to send alerts. Use browser unless they ask")
    check_every_hours: int | None = Field(description="From 1 to 168. Null for the usual")


class ChangeWatch(BaseModel):
    """Null leaves a setting as it is, and so does an empty list."""

    watch: int = Field(description="The watch's number")
    status: Literal["active", "paused", "stopped"] | None = Field(description="Stopped can be undone")
    target_price: float | None
    details: list[Detail] | None = Field(description="The complete new list, or null to leave it as it is")
    avoid: list[str] | None = Field(description="The complete new list, or null to leave it as it is")
    condition: WantedCondition | None
    sellers: Sellers | None
    wants: str | None
    channels: list[Channel] | None
    check_every_hours: int | None
    starts_on: date | None = Field(description="For a trip: another first day, such as 2027-02-14")
    ends_on: date | None = Field(description="For a trip: another last day")


ANY_PRICE = 10**9  # rupees


def start_watch(wanted: StartWatch, store: Store, fetcher: Fetcher, settings: Settings) -> Watch:
    settings.check_channels(wanted.channels)
    new = as_watch(wanted, settings)
    if new.url:  # make sure the page can be read before promising to watch it
        page = read_link(new.url, fetcher)
        if isinstance(page, SearchTrip):
            raise Problem(f"That link is a {page.kind} search, so start it as a {page.kind}, with its days.")
        new = new.model_copy(
            update={
                "kind": page.kind,
                "currency": page.currency or settings.currency,
                "starts_on": page.facts.get("starts"),
            }
        )
    return store.add_watch(new)


def as_first_look(wanted: StartWatch, settings: Settings) -> NewWatch:
    """The same wish while its price is still open. It can be searched for, but not watched yet."""
    new = as_watch(wanted.model_copy(update={"target_price": ANY_PRICE}), settings)
    return new.model_copy(update={"target_price": None})


def as_watch(wanted: StartWatch, settings: Settings) -> NewWatch:
    hours = wanted.check_every_hours
    return NewWatch(
        title=wanted.title,
        query=wanted.search_words,
        url=wanted.link,
        details=wanted.details,
        avoid=wanted.avoid,
        wants=wanted.wants,
        condition=wanted.condition,
        sellers=wanted.sellers,
        target_price=in_paise(wanted.target_price),
        currency=settings.currency,
        channels=wanted.channels,
        check_every_hours=settings.check_every_hours if hours is None else hours,
    )


def read_link(link: str, fetcher: Fetcher) -> Listing | SearchTrip:
    """What's behind a pasted link: a product or an event, or the trip that a travel site was asked for."""
    if trip := read_travel_link(link):
        return trip
    if is_travel_site(link):
        raise Problem("I can't read links from that travel site. Give me the cities and the days instead.")
    return read_listing(fetcher.get(link), link)


def change_watch(
    wanted: ChangeWatch, store: Store, settings: Settings, clears: set[str] = frozenset()
) -> Watch:
    """`clears` names the lists that are meant to become empty."""
    changes = wanted.model_dump(exclude={"watch"}, exclude_none=True)
    changes = {name: value for name, value in changes.items() if value != [] or name in clears}
    settings.check_channels(changes.get("channels", []))
    if "target_price" in changes:
        changes["target_price"] = in_paise(changes["target_price"])
    watch = store.get_watch(wanted.watch)
    is_search = watch.kind != "shopping" and watch.query
    moved = {"starts_on", "ends_on"} & set(changes)
    if moved and not is_search:
        raise Problem("Only a flight, hotel or event search has days to change.")
    if is_search and (moved or "check_every_hours" in changes or changes.get("status") == "active"):
        days = (changes.get(name, getattr(watch, name)) for name in ("starts_on", "ends_on"))
        check_trip(watch.kind, *days, changes.get("check_every_hours", watch.check_every_hours))
    return store.change_watch(wanted.watch, **changes)
