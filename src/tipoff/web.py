"""The web page, and the small API behind it. Only this computer can reach it, unless it has an address."""

import json
import logging
from collections.abc import Generator, Iterator
from importlib.resources import files
from typing import Annotated

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import Receive, Scope, Send

from tipoff.chat import Chat
from tipoff.deals import DealsNow
from tipoff.drops import lowest_price, usual_price
from tipoff.login import COOKIE, KEPT_FOR, Login, TooManyTries
from tipoff.models import NoSuchWatch, Problem, in_plain_words
from tipoff.practice import LAMP, practice_shop
from tipoff.preview import Preview
from tipoff.settings import Settings
from tipoff.sources.fetch import Fetcher
from tipoff.sources.google import Google
from tipoff.store import NO_DATABASE, Store
from tipoff.trips import SearchTrip, StartTrip, start_trip
from tipoff.understand import understand
from tipoff.watches import (
    ChangeWatch,
    StartWatch,
    as_first_look,
    change_watch,
    read_link,
    start_watch,
)

log = logging.getLogger("tipoff")

STATIC = files("tipoff") / "static"


class Message(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Sentence(BaseModel):
    text: Annotated[str, StringConstraints(max_length=2000)]


class Password(BaseModel):
    password: Annotated[str, StringConstraints(max_length=200)]


class Link(BaseModel):
    link: str


class Answer(StreamingResponse):
    """An answer sent piece by piece. If the person leaves before the end, the work stops there."""

    media_type = "application/x-ndjson"

    def __init__(self, lines: Generator[str]):
        super().__init__(lines)
        self.lines = lines

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.lines.close()  # without this, the chat stays busy until Python cleans up


def _as_lines(events: Iterator[dict]) -> Generator[str]:
    """One line of JSON for each thing that happens, sent right away."""
    try:
        for event in events:
            yield json.dumps(event) + "\n"
    except Problem as problem:
        yield json.dumps({"error": str(problem)}) + "\n"
    except Exception:
        log.exception("An answer broke off")
        yield json.dumps({"error": "Something went wrong inside Tipoff."}) + "\n"
    finally:
        events.close()  # if the person left, the work stops here


def create_app(
    store: Store,
    chat: Chat,
    deals_now: DealsNow,
    preview: Preview,
    fetcher: Fetcher,
    google: Google,
    settings: Settings,
) -> FastAPI:
    app = FastAPI(title="Tipoff", openapi_url=None)
    own_addresses = [f"http://{name}:{settings.port}" for name in ("127.0.0.1", "localhost")]
    own_hosts = ["127.0.0.1", "localhost"]
    if settings.address:
        own_addresses.append(settings.address)
        own_hosts.append(settings.address.split("/")[2].split(":")[0])
    login = Login(settings.password.get_secret_value()) if settings.password else None
    safe_headers = {
        # The page may only run its own scripts and only talk to this server. Pictures come from the shops.
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
        f"img-src https: {' '.join(own_addresses)}; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    }
    if settings.address:
        safe_headers["Strict-Transport-Security"] = "max-age=31536000"  # browsers then insist on encryption

    def is_open(request: Request) -> bool:
        """Whether someone who hasn't signed in may see it: the public pages and their files."""
        path = request.url.path
        reading = request.method in ("GET", "HEAD")
        return path == "/api/login" or (
            reading and (path in ("/", "/login", LAMP) or path.startswith("/static/"))
        )

    def signed_in(request: Request) -> bool:
        return login is None or login.knows(request.cookies.get(COOKIE))

    @app.middleware("http")
    async def keep_other_websites_out(request: Request, call_next):
        # Browsers say which website a request comes from. Any site you visit could try to call this one.
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and origin not in own_addresses:
            response = JSONResponse({"error": "Only Tipoff's own page can do that."}, 403)
        elif not is_open(request) and not signed_in(request):
            response = JSONResponse({"error": "Sign in first."}, 401)
        else:
            response = await call_next(request)
        response.headers.update(safe_headers)
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=own_hosts)

    # --- problems, explained in plain words ---------------------------------------

    @app.exception_handler(Problem)
    async def show_problem(_: Request, problem: Problem) -> JSONResponse:
        status = {NoSuchWatch: 404, TooManyTries: 429}.get(type(problem), 400)
        return JSONResponse({"error": str(problem)}, status)

    @app.exception_handler(ValidationError)
    async def show_mistake(_: Request, mistake: ValidationError) -> JSONResponse:
        return JSONResponse({"error": in_plain_words(mistake.errors())}, 400)

    @app.exception_handler(RequestValidationError)
    async def show_bad_request(_: Request, mistake: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": in_plain_words(mistake.errors())}, 422)

    @app.exception_handler(psycopg.OperationalError)
    async def show_missing_database(_: Request, __: psycopg.OperationalError) -> JSONResponse:
        return JSONResponse({"error": NO_DATABASE}, 503)

    # --- the page -----------------------------------------------------------------

    @app.get("/")
    def page(request: Request) -> FileResponse:
        return FileResponse(STATIC / ("index.html" if signed_in(request) else "landing.html"))

    @app.get("/login")
    def login_page(request: Request) -> Response:
        return RedirectResponse("/", 303) if signed_in(request) else FileResponse(STATIC / "login.html")

    @app.post("/api/login")
    def sign_in(typed: Password) -> JSONResponse:
        cookie = login.sign_in(typed.password) if login else None
        if not cookie:
            return JSONResponse({"error": "That isn't the password."}, 403)
        response = JSONResponse({})
        response.set_cookie(
            COOKIE, cookie, KEPT_FOR, httponly=True, samesite="lax", secure=bool(settings.address)
        )
        return response

    @app.delete("/api/login")
    def sign_out() -> JSONResponse:
        response = JSONResponse({})
        response.delete_cookie(COOKIE)
        return response

    @app.get("/api/state")
    def state() -> dict:
        return {
            "watches": store.overview(),
            "alerts": store.recent_alerts(),
            "ai": {
                "on": chat.claude.has_key,
                "model": chat.claude.model,
                "spent": store.ai_spent_today(),
                "limit": chat.claude.limit_per_day,
            },
            "trips": google.has_key,  # whether flights, hotels and events can be searched
            "channels": settings.channels,
            "login": login is not None,
            "currency": settings.currency,
            "check_every_hours": settings.check_every_hours,
            "minutes_late": store.minutes_late(),
            "workers": store.workers(),
            "big_shops": [
                {"name": row["shop"], "pages": row["pages"], "problem": row["problem"]}
                for row in store.shop_lists()
            ],
        }

    @app.get("/api/deals/now")
    def look_at_deals_again() -> dict:
        return deals_now()

    @app.get("/api/turned-down")
    def turned_down() -> list[dict]:
        return store.turned_down()

    @app.get("/api/activity")
    def activity() -> list[dict]:
        return store.recent_runs(limit=40)

    # --- watches ------------------------------------------------------------------

    @app.post("/api/understand")
    def read_sentence(sentence: Sentence) -> dict:
        """What a sentence asks for, and which of its words said so. Quick enough to ask while they type."""
        wish = understand(sentence.text)
        return {**vars(wish), "title": wish.title}

    @app.post("/api/links/read")
    def look_at_link(wanted: Link) -> dict:
        found = read_link(wanted.link, fetcher)
        if isinstance(found, SearchTrip):
            return {"trip": found.model_dump()}
        return {
            "kind": found.kind,
            "starts_on": found.facts.get("starts"),
            "title": found.title,
            "price": found.price,
            "currency": found.currency,
            "available": found.available,
            "seller": found.seller,
            "picture": found.picture,
        }

    @app.post("/api/look")
    def look(wanted: StartWatch) -> StreamingResponse:
        """What it costs now in every shop, before anyone watches it."""
        return Answer(_as_lines(preview.live(as_first_look(wanted, settings))))

    @app.post("/api/watches")
    def add(wanted: StartWatch) -> dict:
        return {"id": start_watch(wanted, store, fetcher, settings).id}

    @app.post("/api/trips")
    def add_trip(wanted: StartTrip) -> dict:
        return {"id": start_trip(wanted, store, google, settings).id}

    @app.get("/api/watches/{watch_id}")
    def details(watch_id: int) -> dict:
        store.get_watch(watch_id)
        prices = store.price_history(watch_id)
        return {
            "decisions": store.recent_decisions(watch_id, limit=20),
            "prices": prices,
            "usual": usual_price(prices),
            "lowest": lowest_price(prices),
            "pages": store.followed_pages(watch_id),
            "runs": store.recent_runs(watch_id, limit=8),
        }

    @app.patch("/api/watches/{watch_id}")
    def change(watch_id: int, changes: dict) -> dict:
        nothing = dict.fromkeys(ChangeWatch.model_fields) | {"details": [], "avoid": []}
        wanted = ChangeWatch(**(nothing | changes | {"watch": watch_id}))
        change_watch(wanted, store, settings, clears=set(changes))
        return {"id": watch_id}

    @app.post("/api/watches/{watch_id}/check")
    def check_now(watch_id: int) -> dict:
        return {"id": store.check_now(watch_id).id}

    @app.post("/api/alerts/read")
    def seen() -> dict:
        store.mark_alerts_read()
        return {}

    # --- the chat -----------------------------------------------------------------

    @app.get("/api/chat")
    def chat_so_far() -> list[dict]:
        return store.chat_messages()

    @app.post("/api/chat")
    def say(message: Message) -> StreamingResponse:
        return Answer(_as_lines(chat.send(message.text)))

    @app.delete("/api/chat")
    def clear_chat() -> dict:
        store.clear_chat()
        return {}

    app.include_router(practice_shop())
    app.mount("/static", StaticFiles(directory=str(STATIC)))
    return app
