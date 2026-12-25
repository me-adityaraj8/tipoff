"""Checking prices in the background.

Each check goes the same way: ask every source, leave out what doesn't fit, look closer at what's new, judge
it, and save. Most checks end early, without any AI, because nothing new is within the person's price.
"""

import logging
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

import psycopg

from tipoff.drops import is_news, is_wanted_price
from tipoff.evidence import Case
from tipoff.finder import Finder, Found
from tipoff.investigate import Investigator
from tipoff.models import Decision, Listing, Problem, Watch
from tipoff.sources.google import ANY_HOTEL
from tipoff.steps import Steps
from tipoff.store import Store
from tipoff.trip_rules import is_slow

log = logging.getLogger("tipoff")

Judge = Callable[[Watch, list[Case], list[dict]], list[Decision]]


class Checker:
    def __init__(self, store: Store, find: Finder, investigate: Investigator, judge: Judge):
        self.store = store
        self.find = find
        self.investigate = investigate
        self.judge = judge

    def run_next(self) -> bool:
        """Do the check that has waited longest. Returns False when nothing is due."""
        watch = self.store.take_next_check()
        if watch is None:
            return False
        run = self.store.start_run(watch)
        steps = Steps(lambda so_far: self.store.note_steps(run, watch, so_far))
        try:
            self._check(watch, run, steps)
        except Problem as problem:
            self.store.fail_check(watch, str(problem), run, steps.all)
        except Exception:
            log.exception("The check of watch %s failed", watch.id)
            self.store.fail_check(watch, "Something went wrong inside Tipoff.", run, steps.all)
        return True

    def _check(self, watch: Watch, run: int, steps: Steps) -> None:
        found = self.find(watch, steps, skip=self.store.pages_to_skip(watch.id))
        history = self.store.price_history(watch.id)
        new = self._what_is_new(watch, found.listings, history, steps)
        decisions = self._decide(watch, new, found, history, steps) if new else []
        good = sum(decision.good for decision in decisions)
        self.store.finish_check(
            watch,
            decisions,
            seen=_to_remember(watch, found.listings),
            found=found.listings,
            pages=found.pages,
            misfits=found.misfits,
            run=run,
            steps=steps.all,
            looked=len(found.listings) + len(found.misfits),
            outcome=f"{good} new deal{'' if good == 1 else 's'}" if good else "Nothing new",
        )

    def _what_is_new(
        self, watch: Watch, listings: list[Listing], history: list[dict], steps: Steps
    ) -> list[Listing]:
        """The ones worth a closer look: they could fit, and you haven't heard about them."""
        with steps.step("compare", "Comparing with what you asked for") as step:
            fitting, left_out = sort_out(watch, listings, history)
            told = self.store.already_told(watch.id)
            unknown = self.store.not_yet_judged(watch.id, fitting)
            best = the_best(watch, fitting)
            new = [item for item in best if item in unknown and is_news(watch, item, told)]
            counts = [f"{number} {why}" for why, number in left_out.items()]
            if fitting:
                counts.append(f"{len(fitting)} could fit" + ("" if new else ", but nothing changed"))
            step["says"] = ", ".join(counts).capitalize() or "Nothing to compare"
        return new

    def _decide(
        self, watch: Watch, new: list[Listing], found: Found, history: list[dict], steps: Steps
    ) -> list[Decision]:
        histories = {page["url"]: page["prices"] for page in self.store.followed_pages(watch.id)}
        if watch.url:
            histories[watch.url] = history
        looked = self.investigate(watch, new, found.listings, histories, steps)
        with steps.step("judge", "Deciding what's worth telling you") as step:
            decisions = self.judge(watch, looked.cases, history)
            decisions = self.investigate.double_check(watch, decisions, looked.offers)
            good = sum(decision.good for decision in decisions)
            step["who"] = next((d.judged_by for d in decisions if d.judged_by != "rules"), "")
            step["says"] = f"{good} worth telling you, {len(decisions) - good} turned down"
            if looked.later:
                step["says"] += f", {looked.later} left for the next check"
        return decisions


def sort_out(
    watch: Watch, listings: list[Listing], history: list[dict]
) -> tuple[list[Listing], Counter[str]]:
    """Rule out what code can rule out for free, and count why."""
    fitting, left_out = [], Counter()
    for item in listings:
        if not item.available:
            left_out["sold out"] += 1
        elif item.currency != watch.currency:
            left_out["in another currency"] += 1
        elif watch.condition == "new" and item.condition == "used":
            left_out["second-hand"] += 1
        elif not is_wanted_price(watch, item, history):
            left_out["over your limit" if watch.target_price else "without a real drop"] += 1
        else:
            fitting.append(item)
    return fitting, left_out


def the_best(watch: Watch, listings: list[Listing]) -> list[Listing]:
    """The few to consider. An alert with thirty flights, or with every colour, would help nobody."""
    if watch.kind == "flight":
        slow = [item for item in listings if is_slow(item)]
        others = [item for item in listings if not is_slow(item)]
        return others[:3] + slow[:1]  # one slow one, so that you can see why it was turned down
    if watch.kind != "shopping":
        return listings[:5]
    cheapest: dict[tuple, Listing] = {}
    for item in listings:
        key = (item.source, item.offer)
        if key not in cheapest or item.price < cheapest[key].price:
            cheapest[key] = item
    return list(cheapest.values())


def _to_remember(watch: Watch, listings: list[Listing]) -> Listing | None:
    """The listing whose price is worth a history. Many hotels or events don't make one, and the pages of
    big shops have histories of their own."""
    if watch.kind == "flight":
        return next((item for item in listings if not is_slow(item)), None)
    one_thing = watch.url or (watch.kind == "hotel" and watch.query != ANY_HOTEL)
    return listings[0] if one_thing and listings else None


class Job(NamedTuple):
    """Something to do again and again. Returning True means there may be more to do right away."""

    run: Callable[[], bool | None]
    rest: float = 1.0  # seconds to wait when there was nothing to do
    threads: int = 1


class Background:
    """Repeats jobs, each in threads of its own, until it's told to stop."""

    def __init__(self, jobs: list[Job]):
        self.jobs = jobs
        self._stopping = threading.Event()
        self._database_gone = False
        self._lock = threading.Lock()
        self.threads = [
            threading.Thread(target=self._repeat, args=(job,), daemon=True)
            for job in jobs
            for _ in range(job.threads)
        ]

    def start(self) -> None:
        for thread in self.threads:
            thread.start()

    def run_once(self) -> None:
        """Do everything that's due now, one kind of job after the other. For a schedule such as cron."""
        for job in self.jobs:
            with ThreadPoolExecutor(job.threads) as pool:
                for _ in range(job.threads):
                    pool.submit(self._until_idle, job)

    def _until_idle(self, job: Job) -> None:
        try:
            while job.run():
                pass
        except Exception:
            log.exception("A job failed. The next round tries it again")

    def stop(self, timeout: float = 5) -> None:
        """Let running jobs finish. A check that's cut off anyway is repeated when its lock runs out."""
        self._stopping.set()
        give_up_at = time.monotonic() + timeout
        for thread in self.threads:
            if thread.is_alive():
                thread.join(max(0, give_up_at - time.monotonic()))

    def _repeat(self, job: Job) -> None:
        while not self._stopping.is_set():
            try:
                busy = job.run()
                self._note_database(None)
            except psycopg.OperationalError as problem:
                self._note_database(problem)
                busy = False
            except Exception:
                log.exception("A background job failed and will be tried again")
                busy = False
            if not busy:
                self._stopping.wait(job.rest)

    def _note_database(self, problem: psycopg.OperationalError | None) -> None:
        """Log once that the database went away and once that it's back, not at every try."""
        with self._lock:
            was_gone, self._database_gone = self._database_gone, problem is not None
        if problem and not was_gone:
            log.warning("The database isn't answering, so checks are waiting for it: %s", problem)
        elif was_gone and not problem:
            log.info("The database is back")
