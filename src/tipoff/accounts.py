"""Accounts, for a Tipoff that several people use.

People prove that an email address is theirs before they get an account: Tipoff sends a link, and they choose
their password behind it. The same link replaces a forgotten password. The answers on the page never say
whether an address has an account, only the email does.

The database holds no password, link or cookie, only what's needed to recognise one.
"""

import hashlib
import hmac
import re
import secrets
import threading
import time
from typing import NamedTuple

from tipoff.login import TooManyTries
from tipoff.mail import Mailer
from tipoff.models import Problem
from tipoff.store import Store

now = time.time

LEAST_LETTERS = 10  # in a password
WRONG_TRIES = 10  # for one account
WRONG_TRIES_IN = 15 * 60  # seconds
LINKS_AN_HOUR = 3  # to one address
LINKS_A_DAY = 100  # to everyone together. Brevo's free plan sends 300 emails a day, and alerts need some
SIGNED_IN_FOR = "interval '30 days'"
LINK_WORKS_FOR = "interval '1 hour'"
AT_ONCE = 2  # passwords checked at the same time. Each takes 16 MB, and a free host has 512


class WrongPassword(Problem):
    pass


class Person(NamedTuple):
    id: int
    email: str


class Pace:
    """Counts what each person did lately. It forgets when Tipoff restarts, which is fine for slowing down."""

    def __init__(self, seconds: float):
        self._seconds = seconds
        self._times: dict[object, list[float]] = {}
        self._lock = threading.Lock()

    def count(self, who: object) -> int:
        with self._lock:
            return len(self._recent(who))

    def note(self, who: object) -> None:
        with self._lock:
            if len(self._times) > 10_000:  # made-up addresses shouldn't fill the memory
                self._times = {one: times for one in self._times if (times := self._recent(one))}
            self._times[who] = [*self._recent(who), now()]

    def _recent(self, who: object) -> list[float]:
        return [then for then in self._times.get(who, []) if then > now() - self._seconds]


class Accounts:
    def __init__(
        self, store: Store, send: Mailer, home: str, owner: str | None = None, most_people: int = 100
    ):
        self._pool = store.pool
        self._send = send
        self._home = home
        self._owner = owner and read_email(owner)
        self._most_people = most_people
        self._wrong = Pace(WRONG_TRIES_IN)
        self._checking = threading.BoundedSemaphore(AT_ONCE)
        self._nobody = self._scramble(secrets.token_urlsafe())  # takes as long to compare as a real one

    # --- a link by email ------------------------------------------------------------

    def send_link(self, typed: str) -> None:
        """Email a link for choosing a password, whether that's a first one or a new one."""
        email = read_email(typed)
        token = secrets.token_urlsafe(32)
        with self._pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(8322)")  # counting and adding belong together
            conn.execute("DELETE FROM mail_links WHERE created_at < now() - interval '1 day'")
            sent = conn.execute(
                "SELECT count(*) AS today, count(*) FILTER "
                "(WHERE email = %s AND created_at > now() - interval '1 hour') AS here FROM mail_links",
                [email],
            ).fetchone()
            if sent["here"] >= LINKS_AN_HOUR:
                raise TooManyTries("I just sent that address a few emails. Look in spam, or try in an hour.")
            if sent["today"] >= LINKS_A_DAY:
                raise TooManyTries("Too many people are signing up today. Try again tomorrow.")
            conn.execute("INSERT INTO mail_links (token, email) VALUES (%s, %s)", [_mark(token), email])
            known = conn.execute("SELECT 1 FROM people WHERE email = %s", [email]).fetchone()
            full = not known and self._is_full(conn, email)
        try:
            self._send(email, *_letter(f"{self._home}/password#{token}", bool(known), full))
        except Problem:
            with self._pool.connection() as conn:
                conn.execute("DELETE FROM mail_links WHERE token = %s", [_mark(token)])
            raise

    def choose_password(self, token: str, password: str) -> str:
        """Use up a link. Returns the cookie of someone who's now signed in, here and nowhere else."""
        if len(password) < LEAST_LETTERS:
            raise Problem(f"Your password needs at least {LEAST_LETTERS} characters.")
        gone = Problem("That link doesn't work any more. Ask for a new one.")
        works = f"token = %s AND NOT used AND created_at > now() - {LINK_WORKS_FOR}"
        with self._pool.connection() as conn:
            if not conn.execute(f"SELECT 1 FROM mail_links WHERE {works}", [_mark(token)]).fetchone():
                raise gone
        scrambled = self._scramble(password)
        with self._pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(8322)")
            link = conn.execute(f"SELECT email FROM mail_links WHERE {works}", [_mark(token)]).fetchone()
            if not link:
                raise gone
            email = link["email"]
            conn.execute("UPDATE mail_links SET used = true WHERE email = %s", [email])
            person = conn.execute(
                "UPDATE people SET password = %s WHERE email = %s RETURNING id", [scrambled, email]
            ).fetchone()
            if not person:
                if self._is_full(conn, email):
                    raise Problem("Tipoff is full right now. Try again another day.")
                person = conn.execute(
                    "INSERT INTO people (email, password) VALUES (%s, %s) RETURNING id", [email, scrambled]
                ).fetchone()
            if email == self._owner:
                _take_over(conn, person["id"])
            conn.execute("DELETE FROM sessions WHERE person_id = %s", [person["id"]])
            return _start_session(conn, person["id"])

    def _is_full(self, conn, email: str) -> bool:
        count = conn.execute("SELECT count(*) AS n FROM people").fetchone()["n"]
        return email != self._owner and count >= self._most_people

    # --- signing in and out -----------------------------------------------------------

    def sign_in(self, typed: str, password: str) -> str:
        """The cookie for the right password. It's as slow and says the same when there's no such account."""
        email = " ".join(typed.lower().split())
        if self._wrong.count(email) >= WRONG_TRIES:
            raise TooManyTries("Too many tries. Wait 15 minutes, or ask for a new password.")
        with self._pool.connection() as conn:
            person = conn.execute("SELECT id, password FROM people WHERE email = %s", [email]).fetchone()
        right = self._matches(password, person["password"] if person else self._nobody)
        if not person or not right:
            self._wrong.note(email)
            raise WrongPassword("That email and password don't match.")
        with self._pool.connection() as conn:
            conn.execute(f"DELETE FROM sessions WHERE created_at < now() - {SIGNED_IN_FOR}")
            return _start_session(conn, person["id"])

    def who(self, cookie: str | None) -> Person | None:
        if not cookie:
            return None
        with self._pool.connection() as conn:
            row = conn.execute(
                "SELECT p.id, p.email FROM sessions s JOIN people p ON p.id = s.person_id "
                f"WHERE s.token = %s AND s.created_at > now() - {SIGNED_IN_FOR}",
                [_mark(cookie)],
            ).fetchone()
        return Person(**row) if row else None

    def sign_out(self, cookie: str | None) -> None:
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM sessions WHERE token = %s", [_mark(cookie or "")])

    def delete(self, person: Person, password: str) -> None:
        """Remove an account with everything in it. The password proves that it's not just an open browser."""
        try:
            self.sign_in(person.email, password)
        except WrongPassword:
            raise WrongPassword("That isn't your password.") from None
        with self._pool.connection() as conn:
            conn.execute("DELETE FROM mail_links WHERE email = %s", [person.email])
            conn.execute("DELETE FROM people WHERE id = %s", [person.id])  # the rest goes along with it

    # --- passwords ----------------------------------------------------------------------

    def _scramble(self, password: str) -> bytes:
        salt = secrets.token_bytes(16)
        return salt + self._work_out(password, salt)

    def _matches(self, password: str, scrambled: bytes) -> bool:
        return hmac.compare_digest(self._work_out(password, scrambled[:16]), scrambled[16:])

    def _work_out(self, password: str, salt: bytes) -> bytes:
        """Slow on purpose, so that a stolen database doesn't give the passwords away."""
        if not self._checking.acquire(timeout=10):
            raise TooManyTries("Many people are signing in right now. Try again in a moment.")
        try:
            return hashlib.scrypt(password.encode(errors="replace"), salt=salt, n=2**14, r=8, p=5)
        finally:
            self._checking.release()


def read_email(typed: str) -> str:
    email = typed.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^\s@,;:<>()\[\]\\\"]+@[a-z0-9-]+(\.[a-z0-9-]+)+", email):
        raise Problem("That doesn't look like an email address.")
    return email


def _mark(token: str) -> bytes:
    """What the database keeps. Tokens are long and random, so this doesn't have to be slow."""
    return hashlib.sha256(token.encode(errors="replace")).digest()


def _start_session(conn, person_id: int) -> str:
    cookie = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, person_id) VALUES (%s, %s)", [_mark(cookie), person_id])
    return cookie


def _take_over(conn, person_id: int) -> None:
    """What was there before there were accounts belongs to the owner."""
    conn.execute(
        "UPDATE watches SET person_id = %s, channels = CASE channels WHEN '{telegram}' THEN '{browser}' "
        "ELSE array_remove(channels, 'telegram') END WHERE person_id IS NULL",
        [person_id],
    )
    conn.execute("UPDATE chat_messages SET person_id = %s WHERE person_id IS NULL", [person_id])


def _letter(link: str, known: bool, full: bool) -> tuple[str, str]:
    if full:
        return (
            "Tipoff is full right now",
            "Someone asked for a Tipoff account with this address. There's no room for more people at the "
            "moment. Try again another day.",
        )
    end = "The link works once, for an hour. If you didn't ask for it, ignore this email and nothing changes."
    if known:
        return "Choose a new Tipoff password", f"Choose a new password here:\n{link}\n\n{end}"
    return "Finish signing up for Tipoff", f"Choose your password here:\n{link}\n\n{end}"
