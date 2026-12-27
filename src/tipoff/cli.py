"""The `tipoff` command, which is also what runs in the containers.

tipoff           the page, and checks in the background
tipoff page      only the page
tipoff worker    only the checks. They go on whether or not the page runs
tipoff once      one round of checks, then it quits. For a schedule such as cron
tipoff mcp       answers questions from other AI apps, which start it themselves
"""

import argparse
import logging
import os
import signal
import socket
import sys
import threading
from typing import TYPE_CHECKING

import uvicorn

from tipoff.accounts import Accounts
from tipoff.agent import AI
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
from tipoff.tracing import tracing_for
from tipoff.web import create_app

if TYPE_CHECKING:
    import openai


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
        self.tracing = tracing_for(settings)
        self.ai = AI(
            ai_client(settings),
            self.store,
            settings.model,
            settings.ai_tokens_per_day,
            self.tracing,
            settings.backups,
        )

        judge = RuleJudge()
        if self.ai.has_key:
            judge = ai_judge(settings, self.ai, catalog, fetcher)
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

        chat = Chat(self.ai, self.store, catalog, fetcher, google, settings)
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


def ai_judge(settings: Settings, ai: AI, catalog: Catalog, fetcher: Fetcher) -> JudgeAgent:
    if settings.judge == "single":
        return JudgeAgent(ai, catalog, fetcher)
    from tipoff.team import JudgeTeam  # LangGraph is slow to load, so only the team loads it

    return JudgeTeam(ai, catalog, fetcher)


def ai_client(settings: Settings) -> "openai.OpenAI | None":
    """None without a key. The library is slow to load, so it's left out then."""
    if not (settings.ai_key and settings.ai_key.get_secret_value()):
        return None
    import openai

    # Free limits are counted per minute, so a request may have to wait for its turn and try again.
    key = settings.ai_key.get_secret_value()
    return openai.OpenAI(api_key=key, base_url=settings.ai_address, timeout=90, max_retries=4)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="tipoff", description="Watches prices and tells you about real deals."
    )
    parser.add_argument(
        "what", nargs="?", default="all", choices=["all", "page", "worker", "once", "mcp"],
        help="all: the web page, and checks in the background (default). page: only the page. "
        "worker: only the checks. once: one round of checks, for a schedule such as cron. "
        "mcp: answers questions from other AI apps",
    )  # fmt: skip
    what = parser.parse_args().what

    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("psycopg.pool").setLevel(logging.ERROR)
    try:
        if what == "mcp":
            from tipoff.mcp_server import serve  # its library is slow to load, and nothing else needs it

            serve(read_settings())
        else:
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
        tipoff.tracing.close()
        tipoff.store.close()
        return
    if what != "page":
        tipoff.background.start()
    try:
        if not tipoff.ai.has_key:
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
        tipoff.tracing.close()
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
