"""Scores Tipoff: can it tell real deals from traps, and does it understand what people type?

uv run evals/score.py         comparing prices, and the simple rules. Free, and done in a second
uv run evals/score.py --ai    the AI too: one agent, the team, and the chat. Needs a free key and the
                              database. Add --part single, team or chat to score only that

All the listings and messages are made up. Shopify doesn't allow its data to be used for testing an AI.
"""

import argparse
import html
import json
import re
import sys
import time
import tomllib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import psycopg
from psycopg.sql import SQL, Identifier
from pydantic import BaseModel, ConfigDict

from tipoff.agent import AI, AgentError
from tipoff.chat import Chat
from tipoff.checks import Judge
from tipoff.cli import ai_client, ai_judge
from tipoff.evidence import Case
from tipoff.investigate import Investigator
from tipoff.judge import JudgeError
from tipoff.models import Decision, Listing, NewWatch, Problem, Status, WantedCondition, Watch, format_money
from tipoff.rules import RuleJudge
from tipoff.settings import Settings, read_settings
from tipoff.sources import SourceError
from tipoff.sources.google import Google
from tipoff.steps import Steps
from tipoff.store import NO_DATABASE, Store
from tipoff.tracing import tracing_for

HERE = Path(__file__).parent
PARTS = ["single", "team", "chat"]


class Strict(BaseModel):
    """Refuses unknown fields, so a typo in a file is an error and not a case that quietly tests less."""

    model_config = ConfigDict(extra="forbid")


class MadeUpShops:
    """Stands in for the internet. Every search finds the same items, and each link opens its page."""

    def __init__(self, found: list[Listing], pages: dict[str, str]):
        self.found = found
        self.pages = pages

    def search(self, query: str, **filters) -> list[Listing]:
        return self.found

    def get(self, url: str) -> str:
        if url not in self.pages:
            raise SourceError("That page doesn't exist.")
        return self.pages[url]


def _listing(number: int, title: str, price: int, **more) -> Listing:
    return Listing(
        id=str(number), title=title, price=price * 100, currency="INR", available=True,
        url=f"https://shop{number}.example/item", seller=f"Example Shop {number}",
        **({"condition": "new", "source": "catalog"} | more),
    )  # fmt: skip


def _page(item: Listing, more: str = "") -> str:
    """A product page, with the price in the form that shops use for search engines."""
    offer = {
        "@type": "Offer",
        "price": item.price / 100,
        "priceCurrency": item.currency,
        "itemCondition": f"{item.condition}Condition",
    }
    product = {"@type": "Product", "name": item.title, "description": item.description, "offers": offer}
    words = html.escape(f"{item.title}. {item.description} {more}")
    return f'<script type="application/ld+json">{json.dumps(product)}</script><p>{words}</p>'


# --- judging listings -------------------------------------------------------------


class Offer(Strict):
    """A made-up listing, and the right answer. listings.toml explains the fields."""

    title: str
    price: int
    says: str
    good: bool
    note: str
    condition: Literal["new", "used"] = "new"
    page: str = ""


class Shopper(Strict):
    """What someone wants, and the listings that were found for it."""

    item: str
    usual: list[int]
    listing: list[Offer]
    limit: int | None = None
    wants: str = ""
    condition: WantedCondition = "new"
    link: bool = False
    before: list[int] = []

    def as_tipoff_sees_it(self) -> tuple[Watch, list[Listing], list[dict]]:
        now = datetime.now(UTC)
        listings = [
            _listing(
                number, offer.title, offer.price, condition=offer.condition, description=offer.says,
                source="page" if self.link else "catalog",
            )
            for number, offer in enumerate(self.listing, start=1)
        ]  # fmt: skip
        watch = Watch(
            id=1, title=self.item, query=None if self.link else self.item,
            url=listings[0].url if self.link else None, wants=self.wants, condition=self.condition,
            details=[], avoid=[], sellers="any",
            target_price=self.limit * 100 if self.limit else None, currency="INR", channels=["browser"],
            check_every_hours=6, status="active", next_check_at=now, last_check_at=None, failures=0,
            last_error=None, created_at=now, lock=None, kind="shopping", origin="", place="",
            starts_on=None, ends_on=None, people=1, nonstop=False,
        )  # fmt: skip
        history = [
            {"price": price * 100, "available": True, "seen_at": now - timedelta(days=len(self.before) - day)}
            for day, price in enumerate(self.before)
        ]
        return watch, listings, history

    def shops(self) -> MadeUpShops:
        """What a search for other offers finds, and each listing's own page."""
        elsewhere = [_listing(number, self.item, price) for number, price in enumerate(self.usual, start=101)]
        _, listings, _ = self.as_tipoff_sees_it()
        pages = {
            item.url: _page(item, offer.page) for item, offer in zip(listings, self.listing, strict=True)
        }
        return MadeUpShops(elsewhere, pages)

    def check(self, judge: Judge) -> list[Decision]:
        """What a real check does with new listings, except that it looks closer at all of them at once."""
        watch, listings, history = self.as_tipoff_sees_it()
        shops = self.shops()
        investigate = Investigator(shops, shops, age_of=lambda link: None)
        looked = [investigate(watch, [item], listings, {item.url: history}, Steps()) for item in listings]
        cases = [case for one in looked for case in one.cases]
        return investigate.double_check(watch, judge(watch, cases, history), looked[0].offers)


@dataclass
class Result:
    right: list[Offer] = field(default_factory=list)
    wrong_alerts: list[Offer] = field(default_factory=list)
    missed: list[Offer] = field(default_factory=list)
    unanswered: list[Offer] = field(default_factory=list)
    problems: set[str] = field(default_factory=set)


def score_judge(shoppers: list[Shopper], judge_for: Callable[[Shopper], Judge], at_once: int = 4) -> Result:
    result = Result()

    def ask(shopper: Shopper, judge: Judge) -> dict[str, bool]:
        try:
            decisions = shopper.check(judge)
        except JudgeError as problem:
            result.problems.add(str(problem))
            return {}
        return {decision.listing.id: decision.good for decision in decisions}

    with ThreadPoolExecutor(max_workers=at_once) as pool:
        answers = pool.map(ask, shoppers, [judge_for(shopper) for shopper in shoppers])
    for shopper, answer in zip(shoppers, answers, strict=True):
        for number, offer in enumerate(shopper.listing, start=1):
            said = answer.get(str(number))
            if said is None:
                result.unanswered.append(offer)
            elif said == offer.good:
                result.right.append(offer)
            else:
                (result.wrong_alerts if said else result.missed).append(offer)
    return result


def price_only(watch: Watch, cases: list[Case], history: list[dict]) -> list[Decision]:
    """What a normal price tracker does. Every listing here is cheap enough, so it alerts for them all."""
    return [Decision(case.listing, True, "It's cheap enough.", "price") for case in cases]


def agent_judge(ai: AI, kind: str = "single") -> Callable[[Shopper], Judge]:
    """One agent, or the team of them. Both get the same listings, facts and tools."""

    def judge_for(shopper: Shopper) -> Judge:
        shops = shopper.shops()
        return ai_judge(Settings(_env_file=None, judge=kind), ai, shops, shops)

    return judge_for


# --- understanding messages -------------------------------------------------------


class Expected(Strict):
    """A watch that should be there afterwards. Whatever is left out doesn't matter."""

    words: list[str]  # all of them are in its name, its search words or its link
    limit: int | Literal["any drop"] | None = None
    condition: WantedCondition | None = None
    every: int | None = None
    wants: str = ""
    status: Status = "active"

    def fits(self, watch: Watch) -> bool:
        text = f"{watch.title} {watch.query} {watch.url}".lower()
        price = watch.target_price // 100 if watch.target_price else "any drop"
        return (
            all(word in text for word in self.words)
            and self.limit in (None, price)
            and self.condition in (None, watch.condition)
            and self.every in (None, watch.check_every_hours)
            and self.wants in watch.wants.lower()
            and self.status == watch.status
        )


class Request(Strict):
    """A message, and what should come of it. requests.toml explains the fields."""

    says: str
    then: list[Expected]
    asks: bool = False
    have: list[tuple[str, int]] = []
    earlier: list[tuple[str, str]] = []
    shops: list[tuple[str, int]] = []
    found: list[tuple[str, int, str, str]] = []
    hours: int = 0
    tells: list[str] = []
    never: list[str] = []


class ScratchStore(Store):
    """A database of its own, next to the real one, so that scoring never touches your own watches.

    Only this class can empty itself. Scoring the chat needs that, so it can't run on the real store.
    """

    def __init__(self, settings: Settings):
        real = urlsplit(settings.database_url)
        name = f"{real.path.strip('/')}_score"
        try:
            with psycopg.connect(settings.database_url, autocommit=True, connect_timeout=5) as conn:
                conn.execute(SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(Identifier(name)))
                conn.execute(SQL("CREATE DATABASE {}").format(Identifier(name)))
        except psycopg.OperationalError:
            raise Problem(NO_DATABASE) from None
        super().__init__(real._replace(path=f"/{name}").geturl())
        self.create_tables()

    def start_over(self) -> None:
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM watches")
            conn.execute("DELETE FROM chat_messages")

    def let_pass(self, hours: int) -> None:
        """As if everything so far was judged hours ago. The prices of small shops are gone by then."""
        with self.pool.connection() as conn:
            conn.execute("UPDATE decisions SET decided_at = decided_at - %s * interval '1 hour'", [hours])
        self.wipe_expired_details()


def score_chat(requests: list[Request], ai: AI, store: ScratchStore) -> list[str | None]:
    """What went wrong with each message, or None if the right watches were there afterwards."""
    return [_mistake(request, ai, store) for request in requests]


def _mistake(request: Request, ai: AI, store: ScratchStore) -> str | None:
    store.start_over()
    for title, limit in request.have:
        store.add_watch(NewWatch(title=title, query=title, target_price=limit * 100))
    if request.found:
        judged = [
            Decision(
                replace(_listing(number, title, price), seller=shop),
                not why,
                why or "It passed every check.",
                "rules",
            )
            for number, (title, price, shop, why) in enumerate(request.found, start=1)
        ]
        store.finish_check(store.take_next_check(), judged)
        store.let_pass(request.hours)
    for asked, answered in request.earlier:
        store.save_chat_turn(asked, answered, [])

    found = [_listing(number, *item) for number, item in enumerate(request.shops, start=1)]
    pages = {word: _page(found[0]) for word in request.says.split() if "://" in word}
    shops = MadeUpShops(found, pages)
    no_google = Google(None, "IN", "INR", shops)  # these messages are all about shopping
    try:
        chat = Chat(ai, store, shops, shops, no_google, Settings(_env_file=None))
        *_, last = chat.send(request.says)
        while "ask" in last:  # say yes to everything, so that it only passes if it asked for the right thing
            *_, last = chat.reply(last["ask"]["id"], True)
    except AgentError as problem:
        return f"No answer. {problem}"

    if request.asks and "?" not in last["answer"]:
        return "It should have asked a question."
    answer = last["answer"]
    if not all(_says(answer, one) for one in request.tells) or any(
        _says(answer, one) for one in request.never
    ):
        return f"That isn't the recorded reason. It said: {answer}"
    watches = store.list_watches()
    all_there = all(any(expected.fits(watch) for watch in watches) for expected in request.then)
    if all_there and len(watches) == len(request.then):
        return None
    return f"Now watching: {'; '.join(map(_in_words, watches)) or 'nothing'}."


def _says(answer: str, words: str) -> bool:
    """Models like curly quotes and unusual hyphens and spaces. Those make no difference here."""
    plain = answer.translate(str.maketrans("\u2019\u2011\u202f\u00a0", "'-  "))
    return bool(re.search(words, plain, re.I))


def _in_words(watch: Watch) -> str:
    price = format_money(watch.target_price, watch.currency) if watch.target_price else "any drop"
    return f"{watch.title} at {price}, {watch.condition}, {watch.status}"


# --- the command ------------------------------------------------------------------


def read_shoppers() -> list[Shopper]:
    return [Shopper(**one) for one in tomllib.loads((HERE / "listings.toml").read_text())["watch"]]


def read_requests() -> list[Request]:
    return [Request(**one) for one in tomllib.loads((HERE / "requests.toml").read_text())["request"]]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS
    )
    parser.add_argument("--ai", action="store_true", help="score the AI too, which needs a key")
    parser.add_argument(
        "--part",
        choices=[*PARTS, "all"],
        default="all",
        help="score one part of the AI, so that each can have a day's free limit to itself (all)",
    )
    parser.add_argument("--model", help="score this model instead of the one in .env")
    parser.add_argument(
        "--limit", type=int, default=200_000, metavar="TOKENS", help="stop once the AI has used this (200000)"
    )
    wanted = parser.parse_args()

    shoppers = read_shoppers()
    offers = [offer for shopper in shoppers for offer in shopper.listing]
    good = sum(offer.good for offer in offers)
    print(f"{len(offers)} made-up listings, all cheap enough: {good} real deals, {len(offers) - good} traps.")
    results = {
        "price only": score_judge(shoppers, lambda shopper: price_only),
        "the simple rules": score_judge(shoppers, lambda shopper: RuleJudge()),
    }
    if not wanted.ai:
        _show(results)
        print("\nThe AI is not measured yet. To do that, add --ai. It needs a free key.")
        return

    settings = read_settings()
    client = ai_client(settings)
    if not client:
        raise Problem("There's no AI key yet, so there's no AI to score. The README says how to add one.")
    parts = PARTS if wanted.part == "all" else [wanted.part]
    store = ScratchStore(settings)
    tracing = tracing_for(settings, "scoring", with_text=True)  # everything here is made up
    try:
        patient = client.with_options(max_retries=10)  # free limits per minute mean a lot of waiting
        ai = AI(patient, store, wanted.model or settings.model, wanted.limit, tracing)
        print(f"Asking {ai.model}. Free limits are per minute, so this can take a while.", flush=True)
        used = []
        for kind in [part for part in parts if part != "chat"]:
            before, started = store.ai_tokens_today(), time.monotonic()
            name = ai.model if kind == "single" else f"{ai.model}, team"
            results[name] = score_judge(shoppers, agent_judge(ai, kind), at_once=1)
            tokens, took = store.ai_tokens_today() - before, time.monotonic() - started
            used.append(f"{name}: {tokens:,} tokens and {took:.0f} seconds for all {len(offers)} listings")
        _show(results)
        print("\n" + "\n".join(used))
        finished = not any(result.unanswered for result in results.values())

        if "chat" in parts:
            requests = read_requests()
            mistakes = score_chat(requests, ai, store)
            print(f"\n{len(requests)} made-up messages, {mistakes.count(None)} understood.")
            for request, mistake in zip(requests, mistakes, strict=True):
                if mistake:
                    print(f"  “{request.says}”\n    {mistake}")
            finished &= not any(mistake and mistake.startswith("No answer.") for mistake in mistakes)
        print(f"\nThe AI used {store.ai_tokens_today():,} tokens.")
        if not finished:
            print("Some got no answer, so these numbers are too low. Try --part, or again tomorrow.")
    finally:
        tracing.close()
        store.close()


def _show(results: dict[str, Result]) -> None:
    print(f"\n{'':<26}{'wrong alerts':>14}{'missed deals':>14}{'right':>12}")
    for name, result in results.items():
        total = sum(map(len, (result.right, result.wrong_alerts, result.missed, result.unanswered)))
        right = f"{len(result.right)} of {total}"
        print(f"{name:<26}{len(result.wrong_alerts):>14}{len(result.missed):>14}{right:>12}")
    for name, result in list(results.items())[1:]:  # price only has nothing to explain
        print(f"\nMistakes by {name}:")
        for kind, offers in [
            ("wrong alert", result.wrong_alerts),
            ("missed", result.missed),
            ("no answer", result.unanswered),
        ]:
            for offer in offers:
                print(f"  {kind:<13}{offer.title}, {format_money(offer.price * 100, 'INR')} ({offer.note})")
        for problem in result.problems:
            print(f"  {problem}")


if __name__ == "__main__":
    try:
        main()
    except Problem as problem:
        sys.exit(str(problem))
    except KeyboardInterrupt:
        sys.exit("Stopped.")
