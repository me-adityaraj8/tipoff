"""The web page, and the small API behind it. Only this computer can reach it, unless it has an address.

With accounts, every address that shows or changes something takes the person's own `Mine` store.
"""

import json
import logging
from collections.abc import Generator, Iterator
from importlib.resources import files
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import Receive, Scope, Send

from tipoff.accounts import Accounts, Pace, WrongPassword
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
SEARCHES_A_MINUTE = 20  # for each person


class Message(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Sentence(BaseModel):
    text: Annotated[str, StringConstraints(max_length=2000)]


ShortText = Annotated[str, StringConstraints(max_length=300)]


class Password(BaseModel):
    password: ShortText
    email: ShortText = ""


class Email(BaseModel):
    email: ShortText


class NewPassword(BaseModel):
    token: ShortText
    password: ShortText


class YesOrNo(BaseModel):
    id: str
    yes: bool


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
    accounts: Accounts | None = None,
) -> FastAPI:
    if settings.accounts and not accounts:
        raise ValueError("Accounts are on, but there's nothing to check them with")
    app = FastAPI(title="Tipoff", openapi_url=None)
    own_addresses = [f"http://{name}:{settings.port}" for name in ("127.0.0.1", "localhost")]
    own_hosts = ["127.0.0.1", "localhost"]
    if settings.address:
        own_addresses.append(settings.address)
        own_hosts.append(settings.address.split("/")[2].split(":")[0])
    login = Login(settings.password.get_secret_value()) if settings.password and not accounts else None
    searches = Pace(60)
    landing = (STATIC / "landing.html").read_text()
    if accounts:
        shown = "data-accounts" if google.has_key else "data-accounts data-products-only"
        landing = landing.replace('<html lang="en">', f'<html lang="en" {shown}>', 1)
    doors = {"/login": "signin.html" if accounts else "login.html"}  # pages for who isn't signed in
    if accounts:
        doors |= {"/join": "join.html", "/forgot": "forgot.html", "/password": "password.html"}
        doors["/privacy"] = "privacy.html"
    ways_in = {"/api/login", "/api/join", "/api/password"} if accounts else {"/api/login"}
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
        return path in ways_in or (reading and (path in ("/", *doors, LAMP) or path.startswith("/static/")))

    def signed_in(request: Request) -> bool:
        if accounts:
            return request.state.person is not None
        return login is None or login.knows(request.cookies.get(COOKIE))

    async def respond(request: Request, call_next) -> Response:
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD") and origin and origin not in own_addresses:
            return JSONResponse({"error": "Only Tipoff's own page can do that."}, 403)
        request.state.person = None
        if accounts and not request.url.path.startswith("/static/"):
            try:
                cookie = request.cookies.get(COOKIE)
                request.state.person = await run_in_threadpool(accounts.who, cookie)
            except psycopg.OperationalError:
                return JSONResponse({"error": NO_DATABASE}, 503)
        if not is_open(request) and not signed_in(request):
            return JSONResponse({"error": "Sign in first."}, 401)
        return await call_next(request)

    def mine(request: Request) -> Store:
        """The store with only what belongs to whoever is asking."""
        return store.of(request.state.person.id) if accounts else store

    def slowly(request: Request) -> None:
        """Every search goes out to other websites, so nobody gets to do hundreds."""
        if not accounts:
            return
        person = request.state.person.id
        if searches.count(person) >= SEARCHES_A_MINUTE:
            raise TooManyTries("That's a lot of searches. Wait a minute, then go on.")
        searches.note(person)

    Mine = Annotated[Store, Depends(mine)]
    slow = [Depends(slowly)]

    @app.middleware("http")
    async def keep_other_websites_out(request: Request, call_next):
        # Browsers say which website a request comes from. Any site you visit could try to call this one.
        response = await respond(request, call_next)
        response.headers.update(safe_headers)
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=own_hosts)

    # --- problems, explained in plain words ---------------------------------------

    @app.exception_handler(Problem)
    async def show_problem(_: Request, problem: Problem) -> JSONResponse:
        status = {NoSuchWatch: 404, TooManyTries: 429, WrongPassword: 403}.get(type(problem), 400)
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
    def page(request: Request) -> Response:
        return FileResponse(STATIC / "index.html") if signed_in(request) else HTMLResponse(landing)

    def door(request: Request) -> Response:
        path = request.url.path
        if signed_in(request) and path in ("/login", "/join"):
            return RedirectResponse("/", 303)
        return FileResponse(STATIC / doors[path])

    for path in doors:
        app.get(path)(door)

    @app.post("/api/login")
    def sign_in(typed: Password) -> JSONResponse:
        if accounts:
            return let_in(accounts.sign_in(typed.email, typed.password))
        cookie = login.sign_in(typed.password) if login else None
        if not cookie:
            return JSONResponse({"error": "That isn't the password."}, 403)
        return let_in(cookie)

    def let_in(cookie: str) -> JSONResponse:
        response = JSONResponse({})
        response.set_cookie(
            COOKIE, cookie, KEPT_FOR, httponly=True, samesite="lax", secure=bool(settings.address)
        )
        return response

    @app.delete("/api/login")
    def sign_out(request: Request) -> JSONResponse:
        if accounts:
            accounts.sign_out(request.cookies.get(COOKIE))
        response = JSONResponse({})
        response.delete_cookie(COOKIE)
        return response

    if accounts:

        @app.post("/api/join")
        def send_link(typed: Email) -> dict:
            accounts.send_link(typed.email)
            return {}

        @app.post("/api/password")
        def choose_password(typed: NewPassword) -> JSONResponse:
            return let_in(accounts.choose_password(typed.token, typed.password))

        @app.delete("/api/account")
        def delete_account(typed: Password, request: Request) -> JSONResponse:
            accounts.delete(request.state.person, typed.password)
            return sign_out(request)

    @app.get("/api/state")
    def state(request: Request, mine: Mine) -> dict:
        return {
            "account": {"email": request.state.person.email} if accounts else None,
            "watches": mine.overview(),
            "alerts": mine.recent_alerts(),
            "ai": {
                "on": chat.ai.has_key,
                "model": chat.ai.model,
                "used": store.ai_tokens_today(),
                "limit": chat.ai.tokens_per_day * len(chat.ai.models),
            },
            "trips": google.has_key,  # whether flights, hotels and events can be searched
            "channels": settings.channels,
            "login": bool(login or accounts),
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
    def look_at_deals_again(mine: Mine) -> dict:
        return deals_now(mine)

    @app.get("/api/turned-down")
    def turned_down(mine: Mine) -> list[dict]:
        return mine.turned_down()

    @app.get("/api/activity")
    def activity(mine: Mine) -> list[dict]:
        return mine.recent_runs(limit=40)

    # --- watches ------------------------------------------------------------------

    @app.post("/api/understand")
    def read_sentence(sentence: Sentence) -> dict:
        """What a sentence asks for, and which of its words said so. Quick enough to ask while they type."""
        wish = understand(sentence.text)
        return {**vars(wish), "title": wish.title}

    @app.post("/api/links/read", dependencies=slow)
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

    @app.post("/api/look", dependencies=slow)
    def look(wanted: StartWatch) -> StreamingResponse:
        """What it costs now in every shop, before anyone watches it."""
        return Answer(_as_lines(preview.live(as_first_look(wanted, settings))))

    @app.post("/api/watches", dependencies=slow)
    def add(wanted: StartWatch, mine: Mine) -> dict:
        return {"id": start_watch(wanted, mine, fetcher, settings).id}

    @app.post("/api/trips", dependencies=slow)
    def add_trip(wanted: StartTrip, mine: Mine) -> dict:
        return {"id": start_trip(wanted, mine, google, settings).id}

    @app.get("/api/watches/{watch_id}")
    def details(watch_id: int, mine: Mine) -> dict:
        mine.get_watch(watch_id)  # refuses someone else's, and has to come first
        prices = mine.price_history(watch_id)
        return {
            "decisions": mine.recent_decisions(watch_id, limit=20),
            "prices": prices,
            "usual": usual_price(prices),
            "lowest": lowest_price(prices),
            "pages": mine.followed_pages(watch_id),
            "runs": mine.recent_runs(watch_id, limit=8),
        }

    @app.patch("/api/watches/{watch_id}")
    def change(watch_id: int, changes: dict, mine: Mine) -> dict:
        nothing = dict.fromkeys(ChangeWatch.model_fields) | {"details": [], "avoid": []}
        wanted = ChangeWatch(**(nothing | changes | {"watch": watch_id}))
        change_watch(wanted, mine, settings, clears=set(changes))
        return {"id": watch_id}

    @app.post("/api/watches/{watch_id}/check", dependencies=slow)
    def check_now(watch_id: int, mine: Mine) -> dict:
        return {"id": mine.check_now(watch_id).id}

    @app.post("/api/alerts/read")
    def seen(mine: Mine) -> dict:
        mine.mark_alerts_read()
        return {}

    # --- the chat -----------------------------------------------------------------

    @app.get("/api/chat")
    def chat_so_far(mine: Mine) -> list[dict]:
        return mine.chat_messages()

    @app.post("/api/chat", dependencies=slow)
    def say(message: Message, mine: Mine) -> StreamingResponse:
        return Answer(_as_lines(chat.of(mine).send(message.text)))

    @app.get("/api/chat/question")
    def waiting_question(mine: Mine) -> dict | None:
        return mine.chat_question()

    @app.post("/api/chat/answer", dependencies=slow)
    def answer_question(answer: YesOrNo, mine: Mine) -> StreamingResponse:
        return Answer(_as_lines(chat.of(mine).reply(answer.id, answer.yes)))

    @app.delete("/api/chat")
    def clear_chat(mine: Mine) -> dict:
        mine.clear_chat()
        return {}

    if not accounts:  # or anyone could write on a page that everyone can read
        app.include_router(practice_shop())
    app.mount("/static", StaticFiles(directory=str(STATIC)))
    return app
