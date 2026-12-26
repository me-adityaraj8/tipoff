"""The `tipoff` command, which is also what runs in the containers.

tipoff           the page, and checks in the background
tipoff page      only the page
tipoff worker    only the checks. They go on whether or not the page runs
tipoff once      one round of checks, then it quits. For a schedule such as cron
"""

import argparse
import logging
import os
import signal
import socket
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import uvicorn

from tipoff.accounts import Accounts
from tipoff.agent import Claude
from tipoff.ages import Ages
from tipoff.alerts import Sender, senders
from tipoff.chat import Chat
from tipoff.checks import Background, Checker, Job
from tipoff.deals import DealsNow
from tipoff.finder import Finder
from tipoff.investigate import Investigator
from tipoff.judge import JudgeAgent
from tipoff.mail import mailer
from tipoff.models import Problem
from tipoff.preview import Preview
from tipoff.rules import RuleJudge
from tipoff.settings import Settings, read_settings
from tipoff.sources.catalog import Catalog
from tipoff.sources.fetch import Fetcher
from tipoff.sources.google import Google
from tipoff.sources.shops import SHOPS, BigShops
from tipoff.store import Store
from tipoff.web import create_app

if TYPE_CHECKING:
    import anthropic


SHARE_SEARCHES_FOR = 300  # seconds


class Tipoff:
    """All the parts, connected to each other."""

    def __init__(self, settings: Settings):
        self.store = Store(settings.database_url)
        self.store.create_tables()
        catalog = Catalog(
            settings.country, settings.currency, share_for=SHARE_SEARCHES_FOR if settings.accounts else 0
        )
        fetcher = Fetcher(own_port=settings.port, own_host=settings.page_host)
        google = Google(settings.serpapi_key, settings.country, settings.currency, fetcher)
        self.claude = Claude(claude_client(settings), self.store, settings.model, settings.ai_limit_per_day)

        judge = RuleJudge()
        if self.claude.has_key:
            judge = ai_judge(settings, self.claude, catalog, fetcher)
            self.store.reopen_what_rules_turned_down()
        big_shops = BigShops(self.store, fetcher, SHOPS if settings.big_shops else [])
        find = Finder(catalog, big_shops, google, fetcher)
        investigate = Investigator(catalog, fetcher, Ages(self.store, fetcher))
        checker = Checker(self.store, find, investigate, judge)
        sender = Sender(self.store, senders(settings))
        deals_now = DealsNow(self.store, catalog)
        self.background = Background(
            [
                Job(self.sign_in, rest=10),
                Job(big_shops.refresh, rest=600),
                Job(checker.run_next, threads=3),
                Job(sender.run_next),
                Job(self.store.wipe_expired_details, rest=30),
                Job(deals_now.forget_old, rest=30),
                Job(self.store.stop_what_is_over, rest=600),
            ]
        )

        chat = Chat(self.claude, self.store, catalog, fetcher, google, settings)
        accounts = None
        if settings.accounts:
            home = settings.address or f"http://127.0.0.1:{settings.port}"
            accounts = Accounts(
                self.store, mailer(settings), home, settings.owner_email, settings.most_people
            )
        preview = Preview(find)
        self.web = create_app(self.store, chat, deals_now, preview, fetcher, google, settings, accounts)

    def sign_in(self) -> None:
        self.store.note_worker(f"{socket.gethostname()} {os.getpid()}")


def ai_judge(settings: Settings, claude: Claude, catalog: Catalog, fetcher: Fetcher) -> JudgeAgent:
    if settings.judge == "single":
        return JudgeAgent(claude, catalog, fetcher)
    from tipoff.team import JudgeTeam  # LangGraph is slow to load, so only the team loads it

    return JudgeTeam(claude, catalog, fetcher)


def claude_client(settings: Settings) -> "anthropic.Anthropic | None":
    """None when there's surely no key and no sign-in. The library is slow to load, so it's left out then."""
    key = settings.anthropic_api_key
    named = any(value for name, value in os.environ.items() if name.startswith("ANTHROPIC_"))
    signed_in = (Path.home() / ".config" / "anthropic").exists() or os.name == "nt"
    if not (key and key.get_secret_value()) and not named and not signed_in:
        return None
    import anthropic

    # Without a key, the library looks for a browser sign-in made with "ant auth login".
    return anthropic.Anthropic(api_key=key.get_secret_value() if key else None, timeout=90)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="tipoff", description="Watches prices and tells you about real deals."
    )
    parser.add_argument(
        "what", nargs="?", default="all", choices=["all", "page", "worker", "once"],
        help="all: the web page, and checks in the background (default). page: only the page. "
        "worker: only the checks. once: one round of checks, for a schedule such as cron",
    )  # fmt: skip
    what = parser.parse_args().what

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("psycopg.pool").setLevel(logging.ERROR)
    try:
        run(read_settings(), what)
    except Problem as problem:
        sys.exit(str(problem))


def run(settings: Settings, what: str) -> None:
    listener = take_port(settings.host, settings.port) if what in ("all", "page") else None
    tipoff = Tipoff(settings)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # stop as tidily as after Ctrl+C
    if what == "once":
        tipoff.background.run_once()
        tipoff.store.note_worker("schedule", back_in_minutes=300)  # they can start late
        tipoff.store.close()
        return
    if what != "page":
        tipoff.background.start()
    try:
        if not tipoff.claude.has_key:
            print("The AI is off, so simple rules judge the deals. The README says how to turn it on.")
        if listener:
            home = settings.address or f"http://127.0.0.1:{settings.port}"
            print(f"Tipoff is at {home} (Ctrl+C stops it)", flush=True)
            server = uvicorn.Server(
                uvicorn.Config(tipoff.web, log_config=None, log_level="warning", timeout_graceful_shutdown=2)
            )
            server.run(sockets=[listener])
        else:
            print("Checking prices in the background (Ctrl+C stops it)", flush=True)
            threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        tipoff.background.stop()
        tipoff.store.close()


def take_port(host: str, port: int) -> socket.socket:
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((host, port))
    except OSError:
        raise Problem(
            f"Port {port} is taken. Is Tipoff already running? To use another port, set TIPOFF_PORT."
        ) from None
    return listener


if __name__ == "__main__":
    main()
