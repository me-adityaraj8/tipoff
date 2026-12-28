"""Everything that touches the database, except the accounts in accounts.py.

Postgres is also the job queue. A worker takes the watch that has waited longest and locks it
for a few minutes. If the worker crashes, the lock runs out and another worker repeats the check.

What a person sees and changes goes through `store.of(person)`, which only knows that person's watches and
chat. The background jobs use the store itself and work for everyone.
"""

import copy
from collections.abc import Sequence
from datetime import date
from importlib.resources import files
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from tipoff.drops import level
from tipoff.models import TOO_EXPENSIVE, Decision, Listing, NewWatch, NoSuchWatch, Problem, Watch

LOCK_MINUTES = 5  # longer than any step of a check should take. Each new step starts the clock again
JUDGED_FOR_DAYS = 3  # a listing gone for longer than this counts as news when it returns
MAX_WATCHES = 25
MAX_WATCHES_EACH = 10  # when several people share the same computer
MAX_TRIES = 8  # for one alert on one channel, spread over about two hours
CHAT_LENGTH = 30  # messages the page shows and the agent knows about
KEEP_RUNS = 30  # for each watch
STILL_COUNTS = "interval '2 days'"  # how long a page's last price counts if it can't be read again

NO_DATABASE = "Tipoff can't reach its database. Start it with: docker compose up -d --wait db"

# Changing one of these makes it another item or trip, so the prices seen before no longer count.
SUBJECT = {"kind", "query", "url", "details", "origin", "place", "starts_on", "ends_on", "people", "nonstop"}

# Whose watch or message it is. Without accounts it's nobody's, and that's who the store works for.
MINE = "person_id IS NOT DISTINCT FROM %(me)s"

WATCH_COLUMNS = ", ".join(Watch.__dataclass_fields__)

ALERTS = """
    SELECT a.id, a.watch_id, a.created_at, a.read_at, w.kind, w.title AS watch_title,
           w.target_price, w.currency, (SELECT email FROM people WHERE id = w.person_id) AS email,
           (SELECT json_agg(json_build_object(
                       'id', d.id, 'title', d.title, 'price', d.price, 'currency', d.currency,
                       'seller', d.seller, 'url', d.url, 'reason', d.reason,
                       'check_first', d.check_first, 'evidence', d.evidence,
                       'judged_by', d.judged_by, 'source', d.source, 'offer_id', d.offer_id,
                       'turned_down', (  -- why a later look found it's no deal after all
                           SELECT later.reason FROM decisions later
                           WHERE later.watch_id = d.watch_id AND later.id > d.id AND NOT later.good
                             AND (later.offer_id = d.offer_id OR later.fingerprint = d.fingerprint)
                           ORDER BY later.id DESC LIMIT 1))
                       ORDER BY d.id)
            FROM decisions d WHERE d.alert_id = a.id) AS items,
           (SELECT coalesce(json_agg(json_build_object(
                       'channel', s.channel, 'status', s.status, 'last_error', s.last_error)
                       ORDER BY s.channel), '[]')
            FROM deliveries s WHERE s.alert_id = a.id) AS deliveries
    FROM alerts a JOIN watches w ON w.id = a.watch_id
"""


class Store:
    person: int | None = None  # whose things it shows

    def __init__(self, url: str, read_only: bool = False):
        def prepare(conn: psycopg.Connection) -> None:
            if read_only:
                conn.read_only = True  # then Postgres itself refuses every change

        try:
            psycopg.connect(url, connect_timeout=5).close()  # says so at once if it isn't running
        except psycopg.OperationalError:
            raise Problem(NO_DATABASE) from None
        self.pool = ConnectionPool(
            url,
            min_size=1,
            max_size=10,
            timeout=5,
            open=False,
            check=self._check_connection,
            configure=prepare,
            kwargs={"row_factory": dict_row},
        )
        self.pool.open(wait=True)

    def _check_connection(self, conn: psycopg.Connection) -> None:
        """Free databases pause, which cuts every connection at once. The pool finds that out one by one and
        waits longer each time, so replace all the dead ones as soon as the first turns up."""
        try:
            ConnectionPool.check_connection(conn)
        except psycopg.OperationalError:
            self.pool.check()
            raise

    def of(self, person: int | None) -> "Store":
        """The same database, but only with what belongs to one person."""
        theirs = copy.copy(self)
        theirs.person = person
        return theirs

    def close(self) -> None:
        self.pool.close()

    def create_tables(self) -> None:
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(8321)")  # the page and a worker can start together
            conn.execute(files("tipoff").joinpath("schema.sql").read_text())

    # --- managing watches ---------------------------------------------------------

    def add_watch(self, new: NewWatch) -> Watch:
        """Save a watch. Asking for the same item again updates the one you have."""
        fields = _for_postgres(new.model_dump())
        most = MAX_WATCHES_EACH if self.person else MAX_WATCHES
        with self.pool.connection() as conn:
            conn.execute("SELECT 1 FROM people WHERE id = %s FOR UPDATE", [self.person])  # one at a time
            same = conn.execute(
                f"""
                SELECT id FROM watches
                WHERE {MINE} AND status <> 'stopped' AND (url = %(url)s OR (
                    lower(query) = lower(%(query)s) AND kind = %(kind)s
                    AND lower(details::text) = lower(%(details)s::jsonb::text)
                    AND lower(origin) = lower(%(origin)s) AND lower(place) = lower(%(place)s)
                    AND starts_on IS NOT DISTINCT FROM %(starts_on)s
                    AND ends_on IS NOT DISTINCT FROM %(ends_on)s))
                """,
                fields | {"me": self.person},
            ).fetchone()
            if not same:
                count = conn.execute(
                    f"SELECT count(*) AS n FROM watches WHERE {MINE} AND status <> 'stopped'",
                    {"me": self.person},
                ).fetchone()
                if count["n"] >= most:
                    raise Problem(f"You already have {most} watches. Stop one to add another.")
                fields["person_id"] = self.person
                row = conn.execute(
                    f"INSERT INTO watches ({', '.join(fields)}) VALUES ({', '.join(['%s'] * len(fields))}) "
                    f"RETURNING {WATCH_COLUMNS}",
                    list(fields.values()),
                ).fetchone()
                return Watch(**row)
        return self.change_watch(same["id"], status="active", **new.model_dump())

    def change_watch(self, watch_id: int, **changes: Any) -> Watch:
        """Change a watch and check it again soon.

        Clearing the lock throws away a check that's already running with the old settings.
        """
        current = self.get_watch(watch_id)
        settings = {name: changes.get(name, getattr(current, name)) for name in NewWatch.model_fields}
        if unknown := set(changes) - {*settings, "status"}:
            raise ValueError(f"Can't change {', '.join(sorted(unknown))}")
        wanted = NewWatch(**settings)  # raises ValueError if the result makes no sense

        is_another = any(getattr(wanted, name) != getattr(current, name) for name in SUBJECT & set(changes))
        changes = _for_postgres(wanted.model_dump(include=set(changes)) | changes)
        new_values = "".join(f"{name} = %s, " for name in changes)
        with self.pool.connection() as conn:
            row = conn.execute(
                f"UPDATE watches SET {new_values} next_check_at = now(), lock = NULL, locked_until = NULL "
                f"WHERE id = %s RETURNING {WATCH_COLUMNS}",
                [*changes.values(), watch_id],
            ).fetchone()
            if is_another:
                conn.execute("DELETE FROM prices WHERE watch_id = %s", [watch_id])
                conn.execute("DELETE FROM pages WHERE watch_id = %s", [watch_id])
                conn.execute("UPDATE watches SET picture = NULL WHERE id = %s", [watch_id])
            if wanted.target_price != current.target_price:
                conn.execute("UPDATE decisions SET level = NULL WHERE watch_id = %s", [watch_id])
        return Watch(**row)

    def check_now(self, watch_id: int) -> Watch:
        return self.change_watch(watch_id)

    def get_watch(self, watch_id: int) -> Watch:
        with self.pool.connection() as conn:
            row = conn.execute(
                f"SELECT {WATCH_COLUMNS} FROM watches WHERE id = %(id)s AND {MINE}",
                {"id": watch_id, "me": self.person},
            ).fetchone()
        if not row:
            raise NoSuchWatch(f"There's no watch number {watch_id}.")
        return Watch(**row)

    def list_watches(self) -> list[Watch]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT {WATCH_COLUMNS} FROM watches WHERE {MINE} AND status <> 'stopped' ORDER BY id DESC",
                {"me": self.person},
            ).fetchall()
        return [Watch(**row) for row in rows]

    def stopped_watches(self, limit: int = 5) -> list[Watch]:
        """The latest ones, so that "bring it back" is possible."""
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT {WATCH_COLUMNS} FROM watches WHERE {MINE} AND status = 'stopped' "
                "ORDER BY id DESC LIMIT %(limit)s",
                {"me": self.person, "limit": limit},
            ).fetchall()
        return [Watch(**row) for row in rows]

    def stop_what_is_over(self) -> None:
        """A flight that left can't get cheaper. Events may be on until the last day that was given."""
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE watches SET status = 'stopped' WHERE status = 'active' "
                "AND CASE kind WHEN 'event' THEN coalesce(ends_on, starts_on) ELSE starts_on END < %s",
                [date.today()],
            )

    # --- the queue ----------------------------------------------------------------

    def take_next_check(self) -> Watch | None:
        """Lock the watch that has waited longest and return it, or None if nothing is due.

        SKIP LOCKED lets many workers do this at once without waiting for, or repeating, each other.
        """
        with self.pool.connection() as conn:
            row = conn.execute(
                f"""
                UPDATE watches
                SET lock = gen_random_uuid(), locked_until = now() + %s * interval '1 minute'
                WHERE id = (
                    SELECT id FROM watches
                    WHERE status = 'active' AND next_check_at <= now()
                      AND (locked_until IS NULL OR locked_until < now())
                    ORDER BY next_check_at
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING {WATCH_COLUMNS}
                """,
                [LOCK_MINUTES],
            ).fetchone()
        return Watch(**row) if row else None

    def start_run(self, watch: Watch) -> int:
        """Begin the record of one check. An older one that never ended was cut off."""
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE runs SET finished_at = now(), failed = true, outcome = 'This check was cut off.' "
                "WHERE watch_id = %s AND finished_at IS NULL",
                [watch.id],
            )
            return conn.execute(
                "INSERT INTO runs (watch_id) VALUES (%s) RETURNING id", [watch.id]
            ).fetchone()["id"]

    def note_steps(self, run: int, watch: Watch, steps: list[dict]) -> None:
        """Save what the check has done so far, and hold on to the watch for a few more minutes."""
        with self.pool.connection() as conn:
            conn.execute("UPDATE runs SET steps = %s WHERE id = %s", [Jsonb(steps), run])
            conn.execute(
                "UPDATE watches SET locked_until = now() + %s * interval '1 minute' "
                "WHERE id = %s AND lock = %s",
                [LOCK_MINUTES, watch.id, watch.lock],
            )

    def finish_check(
        self,
        watch: Watch,
        decisions: list[Decision],
        seen: Listing | None = None,
        found: Sequence[Listing] = (),
        *,
        pages: Sequence[Listing] = (),
        misfits: Sequence[Listing] = (),
        run: int | None = None,
        steps: Sequence[dict] = (),
        looked: int = 0,
        outcome: str = "",
        keep_runs: int = KEEP_RUNS,
    ) -> bool:
        """Save everything from one check together. False means the lock was lost and nothing was saved.

        `seen` is the listing whose price goes into the history. `found` is all that a Google search found,
        so that earlier deals show today's price. `pages` are those of big shops, each with a history of its
        own, and `misfits` the ones that turned out to sell something else.
        """
        with self.pool.connection() as conn:
            still_mine = conn.execute(
                """
                UPDATE watches
                SET lock = NULL, locked_until = NULL, failures = 0, last_error = NULL, last_check_at = now(),
                    next_check_at = now() + check_every_hours * interval '1 hour' * (0.9 + random() * 0.2),
                    picture = coalesce(%s, picture), starts_on = coalesce(%s, starts_on)
                WHERE id = %s AND lock = %s
                RETURNING id
                """,
                [
                    seen.picture or None if seen else None,
                    seen.facts.get("starts") if seen else None,  # an event can move to another day
                    watch.id,
                    watch.lock,
                ],
            ).fetchone()
            if not still_mine:
                _finish_run(conn, run, steps, looked, "The watch changed meanwhile, so it's checked again.")
                return False

            again = [item for item in found if item.source == "google"]
            if again:
                conn.execute(
                    """
                    UPDATE decisions d SET last_seen_at = now(), price_now = offer.price
                    FROM unnest(%s::text[], %s::bigint[]) AS offer (id, price)
                    WHERE d.watch_id = %s AND d.offer_id = offer.id
                    """,
                    [[item.id for item in again], [item.price for item in again], watch.id],
                )

            if seen and seen.source != "catalog":
                conn.execute(
                    "INSERT INTO prices (watch_id, price, available) VALUES (%s, %s, %s)",
                    [watch.id, seen.price, seen.available],
                )
            if pages or misfits:
                _save_pages(conn, watch, pages, misfits)
            _save_decisions(conn, watch, decisions)
            _finish_run(conn, run, steps, looked, outcome)
            conn.execute(
                "DELETE FROM runs WHERE watch_id = %s AND id NOT IN "
                "(SELECT id FROM runs WHERE watch_id = %s ORDER BY id DESC LIMIT %s)",
                [watch.id, watch.id, keep_runs],
            )
        return True

    def fail_check(
        self, watch: Watch, error: str, run: int | None = None, steps: Sequence[dict] = ()
    ) -> None:
        """Release the watch and wait before trying again: 5 minutes, then 10, 20, 40..."""
        with self.pool.connection() as conn:
            conn.execute(
                """
                UPDATE watches
                SET lock = NULL, locked_until = NULL, failures = failures + 1, last_error = %s,
                    next_check_at = now() + (0.9 + random() * 0.2) * LEAST(
                        interval '5 minutes' * power(2, LEAST(failures, 10)),
                        check_every_hours * interval '1 hour')
                WHERE id = %s AND lock = %s
                """,
                [error, watch.id, watch.lock],
            )
            _finish_run(conn, run, steps, 0, error, failed=True)

    def not_yet_judged(self, watch_id: int, listings: list[Listing]) -> list[Listing]:
        """Leave out listings that were already judged at this price, and note which offers are still up.

        Verdicts without an offer are from the first version, which didn't check the shops. They don't count.
        """
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                UPDATE decisions SET last_seen_at = now()
                WHERE watch_id = %s AND last_seen_at > now() - %s * interval '1 day' AND offer_id IS NOT NULL
                  AND (fingerprint = ANY(%s) OR (good AND offer_id = ANY(%s)))
                RETURNING fingerprint
                """,
                [
                    watch_id,
                    JUDGED_FOR_DAYS,
                    [item.fingerprint for item in listings],
                    [item.offer for item in listings],
                ],
            ).fetchall()
        judged = {row["fingerprint"] for row in rows}
        return [item for item in listings if item.fingerprint not in judged]

    def already_told(self, watch_id: int) -> list[dict]:
        """The alerts whose offers were still up in the last few days."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT offer_id, price, level FROM decisions "
                "WHERE watch_id = %s AND good AND last_seen_at > now() - %s * interval '1 day'",
                [watch_id, JUDGED_FOR_DAYS],
            ).fetchall()

    def reopen_what_rules_turned_down(self) -> None:
        """Once the AI is on, it should look at these too. You've already heard about the good ones.

        This runs at every start, so it only makes them look long gone. The reasons stay for whoever asks why.
        """
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE decisions SET last_seen_at = 'epoch' "
                "WHERE judged_by = 'rules' AND NOT good AND last_seen_at > 'epoch'"
            )

    def minutes_late(self) -> float:
        """How long the most overdue check has waited. If this keeps growing, no worker is running."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT extract(epoch FROM now() - min(next_check_at)) / 60 AS late FROM watches "
                "WHERE status = 'active' AND (locked_until IS NULL OR locked_until < now())"
            ).fetchone()
        return max(0.0, float(row["late"] or 0))

    # --- what people see ----------------------------------------------------------

    def overview(self) -> list[dict]:
        """Every watch, with the last thing it saw and did."""
        columns = ", ".join(f"w.{name}" for name in Watch.__dataclass_fields__ if name != "lock")
        with self.pool.connection() as conn:
            return conn.execute(
                f"""
                SELECT {columns}, w.picture,
                       (SELECT row_to_json(x) FROM (
                            SELECT good, reason, price, currency, decided_at FROM decisions
                            WHERE watch_id = w.id ORDER BY id DESC LIMIT 1) x) AS last_decision,
                       (SELECT row_to_json(x) FROM (
                            SELECT price, available, seen_at FROM prices
                            WHERE watch_id = w.id AND page_id IS NULL
                            ORDER BY seen_at DESC LIMIT 1) x) AS last_price,
                       (SELECT coalesce(json_agg(x ORDER BY x.available DESC, x.price, x.shop), '[]') FROM (
                            SELECT DISTINCT ON (shop) shop, url, title, picture, price, available, seen_at
                            FROM pages WHERE watch_id = w.id AND fits AND seen_at > now() - {STILL_COUNTS}
                            ORDER BY shop, available DESC, price, id) x) AS shops,
                       (SELECT coalesce(json_agg(x ORDER BY x.seen_at), '[]') FROM (
                            SELECT price, available, seen_at FROM prices
                            WHERE watch_id = w.id AND page_id IS NULL AND seen_at > now() - interval '30 days'
                            ORDER BY seen_at DESC LIMIT 120) x) AS recent_prices,
                       (SELECT row_to_json(x) FROM (
                            SELECT id, started_at, finished_at, steps, looked, failed, outcome FROM runs
                            WHERE watch_id = w.id ORDER BY id DESC LIMIT 1) x) AS run,
                       (SELECT count(*) FROM decisions WHERE watch_id = w.id AND NOT good) AS turned_down
                FROM watches w WHERE w.{MINE} AND w.status <> 'stopped' ORDER BY w.id DESC
                """,
                {"me": self.person},
            ).fetchall()

    def price_history(self, watch_id: int) -> list[dict]:
        """The watch's own price at each check. For something in several shops, that's the best one."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT price, available, seen_at FROM prices "
                "WHERE watch_id = %s AND page_id IS NULL ORDER BY seen_at",
                [watch_id],
            ).fetchall()

    def followed_pages(self, watch_id: int) -> list[dict]:
        """The pages of big shops that fit, cheapest first, each with its price history."""
        with self.pool.connection() as conn:
            return conn.execute(
                """
                SELECT p.id, p.shop, p.url, p.title, p.picture, p.price, p.available, p.seen_at,
                       (SELECT coalesce(json_agg(x ORDER BY x.seen_at), '[]') FROM (
                            SELECT price, available, seen_at FROM prices WHERE page_id = p.id) x) AS prices
                FROM pages p WHERE p.watch_id = %s AND p.fits ORDER BY p.available DESC, p.price, p.id
                """,
                [watch_id],
            ).fetchall()

    def pages_to_skip(self, watch_id: int) -> set[str]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                "SELECT url FROM pages WHERE watch_id = %s AND NOT fits", [watch_id]
            ).fetchall()
        return {row["url"] for row in rows}

    def recent_runs(self, watch_id: int | None = None, limit: int = 10) -> list[dict]:
        """What the last checks did, of one watch or of all."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT r.id, r.watch_id, w.title AS watch_title, w.kind, r.started_at, r.finished_at, "
                "r.steps, r.looked, r.failed, r.outcome FROM runs r JOIN watches w ON w.id = r.watch_id "
                f"WHERE w.{MINE} AND (r.watch_id = %(watch)s "
                "OR (%(watch)s::bigint IS NULL AND w.status <> 'stopped')) "
                "ORDER BY r.id DESC LIMIT %(limit)s",
                {"me": self.person, "watch": watch_id, "limit": limit},
            ).fetchall()

    def note_worker(self, name: str, back_in_minutes: float = 0.75) -> None:
        """Sign in. A worker that doesn't come back in time isn't running any more."""
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO workers (name, back_at) VALUES (%s, now() + %s * interval '1 minute') "
                "ON CONFLICT (name) DO UPDATE SET seen_at = now(), back_at = excluded.back_at",
                [name, back_in_minutes],
            )
            conn.execute("DELETE FROM workers WHERE back_at < now() - interval '1 day'")

    def workers(self) -> list[dict]:
        """The programs that check in the background these days."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT name, seen_at, back_at FROM workers WHERE back_at > now() ORDER BY name"
            ).fetchall()

    def recent_alerts(self, limit: int = 30) -> list[dict]:
        with self.pool.connection() as conn:
            return conn.execute(
                f"{ALERTS} WHERE w.{MINE} ORDER BY a.id DESC LIMIT %(limit)s",
                {"me": self.person, "limit": limit},
            ).fetchall()

    def unread_deals(self, limit: int = 50) -> list[dict]:
        """The deals that are still new, with the price that the last check saw where that may be kept."""
        with self.pool.connection() as conn:
            return conn.execute(
                f"""
                SELECT d.id, d.source, d.url, d.fingerprint, d.price, d.currency,
                       coalesce(d.picture, w.picture) AS picture, last.*
                FROM decisions d
                JOIN alerts a ON a.id = d.alert_id
                JOIN watches w ON w.id = d.watch_id
                LEFT JOIN LATERAL (
                    (SELECT price AS last_price, available, seen_at AS checked_at FROM prices
                     WHERE d.source = 'page' AND watch_id = w.id AND page_id IS NULL
                     ORDER BY seen_at DESC LIMIT 1)
                    UNION ALL
                    SELECT price, available, seen_at FROM pages
                    WHERE d.source = 'shop' AND watch_id = w.id AND url = d.url
                    UNION ALL
                    SELECT CASE WHEN d.last_seen_at >= w.last_check_at THEN d.price_now END,
                           d.last_seen_at >= w.last_check_at, w.last_check_at
                    WHERE d.source = 'google'
                ) last ON true
                WHERE a.read_at IS NULL AND w.{MINE}
                ORDER BY d.id DESC
                LIMIT %(limit)s
                """,
                {"me": self.person, "limit": limit},
            ).fetchall()

    def get_alert(self, alert_id: int) -> dict:
        """Anyone's alert, for sending it."""
        with self.pool.connection() as conn:
            return conn.execute(f"{ALERTS} WHERE a.id = %s", [alert_id]).fetchone()

    def mark_alerts_read(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE alerts a SET read_at = now() FROM watches w "
                f"WHERE w.id = a.watch_id AND w.{MINE} AND a.read_at IS NULL",
                {"me": self.person},
            )

    def recent_decisions(self, watch_id: int, limit: int | None = 20, good: bool | None = None) -> list[dict]:
        """What the judge said lately, or only what it approved or turned down.

        The latest check comes first, and its cheapest listing before the others: people ask about those most.
        """
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT id, good, reason, check_first, evidence, judged_by, source, title, seller, price, "
                "currency, url, decided_at FROM decisions "
                "WHERE watch_id = %(watch)s AND (%(good)s::boolean IS NULL OR good = %(good)s) "
                "ORDER BY decided_at DESC, id LIMIT %(limit)s",
                {"watch": watch_id, "good": good, "limit": limit},
            ).fetchall()

    def turned_down(self, limit: int = 60) -> list[dict]:
        """What was cheap enough but didn't pass, and why. Only the last word on each offer counts."""
        with self.pool.connection() as conn:
            return conn.execute(
                f"""
                SELECT * FROM (
                    SELECT DISTINCT ON (d.watch_id, coalesce(d.offer_id, d.url))
                           d.id, d.watch_id, w.title AS watch_title, w.kind, d.good, d.reason, d.evidence,
                           d.judged_by, d.source, d.title, d.seller, d.price, d.currency, d.url, d.decided_at
                    FROM decisions d JOIN watches w ON w.id = d.watch_id
                    WHERE w.{MINE} AND w.status <> 'stopped'
                    ORDER BY d.watch_id, coalesce(d.offer_id, d.url), d.id DESC
                ) last_word WHERE NOT good ORDER BY id DESC LIMIT %(limit)s
                """,
                {"me": self.person, "limit": limit},
            ).fetchall()

    def wipe_expired_details(self) -> None:
        """Shopify lets apps keep catalog prices for 10 minutes and titles for 24 hours."""
        with self.pool.connection() as conn:
            # What's left of a chat that was cut off, and questions that nobody answered for a week
            conn.execute(
                "DELETE FROM chat_runs WHERE created_at < now() - "
                "CASE WHEN questions IS NULL THEN interval '10 minutes' ELSE interval '7 days' END"
            )
            conn.execute(
                "UPDATE decisions SET price = NULL "
                "WHERE source = 'catalog' AND decided_at < now() - interval '10 minutes'"
            )
            conn.execute(
                "UPDATE decisions SET title = NULL, seller = NULL "
                "WHERE source = 'catalog' AND decided_at < now() - interval '24 hours'"
            )

    # --- sending alerts -----------------------------------------------------------

    def take_next_delivery(self) -> dict | None:
        """Hold the next unsent alert for a minute and return it, so nobody else sends it too."""
        with self.pool.connection() as conn:
            return conn.execute(
                """
                UPDATE deliveries SET attempts = attempts + 1, next_try_at = now() + interval '1 minute'
                WHERE (alert_id, channel) = (
                    SELECT alert_id, channel FROM deliveries
                    WHERE status = 'waiting' AND next_try_at <= now()
                    ORDER BY next_try_at
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING alert_id, channel
                """
            ).fetchone()

    def finish_delivery(self, alert_id: int, channel: str) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE deliveries SET status = 'sent', sent_at = now(), last_error = NULL "
                "WHERE alert_id = %s AND channel = %s",
                [alert_id, channel],
            )

    def fail_delivery(self, alert_id: int, channel: str, error: str) -> None:
        """Wait before trying again: 1 minute, then 2, 4, 8... After enough tries, give up."""
        with self.pool.connection() as conn:
            conn.execute(
                """
                UPDATE deliveries
                SET last_error = %s,
                    status = CASE WHEN attempts >= %s THEN 'failed' ELSE 'waiting' END,
                    next_try_at = now() + interval '1 minute' * power(2, attempts - 1)
                WHERE alert_id = %s AND channel = %s
                """,
                [error, MAX_TRIES, alert_id, channel],
            )

    # --- the AI's limit ------------------------------------------------------------

    def record_ai_run(self, purpose: str, model: str, input_tokens: int, output_tokens: int) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO ai_runs (purpose, model, input_tokens, output_tokens) VALUES (%s, %s, %s, %s)",
                [purpose, model, input_tokens, output_tokens],
            )

    def ai_tokens_today(self, model: str | None = None) -> int:
        """Sent and written in the last 24 hours, by one model or by all of them."""
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT coalesce(sum(input_tokens + output_tokens), 0) AS used FROM ai_runs "
                "WHERE created_at > now() - interval '24 hours' "
                "AND (%(model)s::text IS NULL OR model = %(model)s)",
                {"model": model},
            ).fetchone()
        return int(row["used"])

    # --- the product lists of big shops -------------------------------------------

    def take_shop_list(self, shops: list[str]) -> str | None:
        """Claim a list that should be loaded: it's missing, 3 days old, or failed 6 hours ago."""
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO shop_lists (shop) SELECT unnest(%s::text[]) ON CONFLICT DO NOTHING", [shops]
            )
            row = conn.execute(
                """
                UPDATE shop_lists SET asked_at = now(), problem = 'Its product list is being loaded.'
                WHERE shop = (
                    SELECT shop FROM shop_lists
                    WHERE shop = ANY(%s) AND (asked_at IS NULL OR asked_at < now()
                        - CASE problem WHEN '' THEN interval '3 days' ELSE interval '6 hours' END)
                    ORDER BY loaded_at NULLS FIRST, asked_at NULLS FIRST, shop
                    LIMIT 1 FOR UPDATE SKIP LOCKED)
                RETURNING shop
                """,
                [shops],
            ).fetchone()
        return row["shop"] if row else None

    def save_shop_list(self, shop: str, pages: dict[str, str]) -> None:
        """Replace a shop's list. One that lost most of its pages is damaged, so the old one stays."""
        with self.pool.connection() as conn:
            before = conn.execute("SELECT count(*) AS n FROM shop_pages WHERE shop = %s", [shop]).fetchone()[
                "n"
            ]
            if len(pages) <= before / 2 or not pages:
                problem = f"Its new product list has only {len(pages)} pages, so I kept the old one."
                conn.execute("UPDATE shop_lists SET problem = %s WHERE shop = %s", [problem, shop])
                return
            conn.execute("DELETE FROM shop_pages WHERE shop = %s", [shop])
            with conn.cursor().copy("COPY shop_pages (url, shop, name) FROM STDIN") as copy:
                for url, name in pages.items():
                    copy.write_row((url, shop, name))
            conn.execute("UPDATE shop_lists SET problem = '', loaded_at = now() WHERE shop = %s", [shop])
            if not before:  # a shop to look in that wasn't there before. Others may follow in a moment
                conn.execute(
                    "UPDATE watches SET next_check_at = least(next_check_at, now() + interval '2 minutes') "
                    "WHERE status = 'active' AND kind = 'shopping' AND query IS NOT NULL"
                )

    def note_shop_problem(self, shop: str, problem: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE shop_lists SET problem = %s WHERE shop = %s", [problem, shop])

    def shop_lists(self) -> list[dict]:
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT *, (SELECT count(*) FROM shop_pages p WHERE p.shop = l.shop) AS pages "
                "FROM shop_lists l ORDER BY shop"
            ).fetchall()

    def has_shop_pages(self, shops: list[str]) -> bool:
        with self.pool.connection() as conn:
            return bool(
                conn.execute("SELECT 1 FROM shop_pages WHERE shop = ANY(%s) LIMIT 1", [shops]).fetchone()
            )

    def shop_pages_with(self, words: list[str], shops: list[str]) -> list[dict]:
        """Pages whose name has all these words, also where a shop joins or splits them."""
        if not words:
            return []
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT shop, url, name FROM shop_pages "
                "WHERE replace(name, ' ', '') LIKE ALL(%s) AND shop = ANY(%s) ORDER BY url LIMIT 5000",
                [[f"%{word}%" for word in words], shops],
            ).fetchall()

    def site(self, address: str) -> dict | None:
        """What's known about a web address, or None if it's time to ask (again)."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT registered_on FROM sites WHERE address = %s "
                "AND (registered_on IS NOT NULL OR asked_at > now() - interval '1 hour')",
                [address],
            ).fetchone()

    def save_site(self, address: str, registered_on: date | None) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO sites (address, registered_on) VALUES (%s, %s) ON CONFLICT (address) "
                "DO UPDATE SET registered_on = excluded.registered_on, asked_at = now()",
                [address, registered_on],
            )

    # --- the chat -----------------------------------------------------------------

    def chat_messages(self) -> list[dict]:
        """The latest messages, oldest first."""
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"SELECT role, text, steps, created_at FROM chat_messages WHERE {MINE} "
                "ORDER BY id DESC LIMIT %(limit)s",
                {"me": self.person, "limit": CHAT_LENGTH},
            ).fetchall()
        return rows[::-1]

    def save_chat_turn(self, asked: str, answer: str, steps: list[str]) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO chat_messages (person_id, role, text, steps) "
                "VALUES (%s, 'person', %s, '{}'), (%s, 'tipoff', %s, %s)",
                [self.person, asked, self.person, answer, steps],
            )

    def start_chat_run(self, asked: str) -> str:
        """Everything saved for this message goes along with this row, so an unfinished one ends here."""
        with self.pool.connection() as conn:
            conn.execute(f"DELETE FROM chat_runs WHERE {MINE}", {"me": self.person})
            row = conn.execute(
                "INSERT INTO chat_runs (person_id, asked) VALUES (%s, %s) RETURNING id", [self.person, asked]
            ).fetchone()
        return row["id"]

    def wait_for_yes(self, run: str, questions: list[dict], steps: list[str]) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE chat_runs SET questions = %s, steps = %s WHERE id = %s",
                [Jsonb(questions), steps, run],
            )

    def chat_question(self) -> dict | None:
        """What the chat is waiting for, if anything."""
        with self.pool.connection() as conn:
            return conn.execute(
                "SELECT id, asked, steps, questions, created_at FROM chat_runs "
                f"WHERE {MINE} AND questions IS NOT NULL",
                {"me": self.person},
            ).fetchone()

    def take_chat_question(self, run: str) -> dict | None:
        """Hands it out once, so a second click finds nothing to answer."""
        with self.pool.connection() as conn:
            return conn.execute(
                "UPDATE chat_runs SET questions = NULL, created_at = now() "
                f"WHERE id = %(run)s AND {MINE} AND questions IS NOT NULL RETURNING id, asked, steps",
                {"run": run, "me": self.person},
            ).fetchone()

    def end_chat_run(self, run: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM chat_runs WHERE id = %s", [run])

    def clear_chat(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(f"DELETE FROM chat_runs WHERE {MINE}", {"me": self.person})
            conn.execute(f"DELETE FROM chat_messages WHERE {MINE}", {"me": self.person})


def _save_pages(conn, watch: Watch, pages: Sequence[Listing], misfits: Sequence[Listing]) -> None:
    for item in [*pages, *misfits]:
        fits = item in pages
        page = conn.execute(
            """
            INSERT INTO pages (watch_id, shop, url, title, picture, fits, price, available)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (watch_id, url) DO UPDATE
            SET title = excluded.title, picture = excluded.picture, fits = excluded.fits,
                price = excluded.price, available = excluded.available, seen_at = now()
            RETURNING id
            """,
            [watch.id, item.seller, item.url, item.title, item.picture, fits, item.price, item.available],
        ).fetchone()
        if fits:
            conn.execute(
                "INSERT INTO prices (watch_id, page_id, price, available) VALUES (%s, %s, %s, %s)",
                [watch.id, page["id"], item.price, item.available],
            )
    # A page that couldn't be read just now still counts for a while, or the best price would jump about.
    best = conn.execute(
        f"""
        INSERT INTO prices (watch_id, price, available)
        SELECT watch_id, price, available FROM pages
        WHERE watch_id = %s AND fits AND seen_at > now() - {STILL_COUNTS}
        ORDER BY available DESC, price LIMIT 1 RETURNING price
        """,
        [watch.id],
    ).fetchone()
    if best:
        conn.execute(
            "UPDATE watches SET picture = (SELECT picture FROM pages WHERE watch_id = %s AND fits "
            "AND picture <> '' ORDER BY available DESC, price, id LIMIT 1) WHERE id = %s AND picture IS NULL",
            [watch.id, watch.id],
        )


def _save_decisions(conn, watch: Watch, decisions: list[Decision]) -> None:
    alert_id = None
    if any(d.good for d in decisions):
        alert_id = conn.execute(
            "INSERT INTO alerts (watch_id) VALUES (%s) RETURNING id", [watch.id]
        ).fetchone()["id"]
        for channel in watch.channels:
            if channel != "browser":  # the page shows alerts by itself
                conn.execute(
                    "INSERT INTO deliveries (alert_id, channel) VALUES (%s, %s)", [alert_id, channel]
                )

    # A listing that's judged again at the same price has one reason to be turned down: the latest.
    conn.execute(
        "DELETE FROM decisions WHERE watch_id = %s AND NOT good AND fingerprint = ANY(%s)",
        [watch.id, [d.listing.fingerprint for d in decisions]],
    )
    for d in sorted(decisions, key=lambda d: d.listing.price or TOO_EXPENSIVE):
        item = d.listing
        values = {
            "watch_id": watch.id,
            "alert_id": alert_id if d.good else None,
            "fingerprint": item.fingerprint,
            "good": d.good,
            "reason": d.reason,
            "check_first": d.check_first,
            "evidence": Jsonb([vars(one) for one in d.evidence]),
            "judged_by": d.judged_by,
            "source": item.source,
            "url": item.url,
            "title": item.title,
            "seller": item.seller,
            "price": item.price,
            "currency": item.currency,
            "offer_id": item.offer,
            "level": level(item, watch.target_price),
            "price_now": item.price if item.source == "google" else None,
            "picture": None if item.source == "catalog" else item.picture,  # only shown next to its listing
        }
        conn.execute(
            f"INSERT INTO decisions ({', '.join(values)}) VALUES ({', '.join(['%s'] * len(values))})",
            list(values.values()),
        )


def _finish_run(
    conn, run: int | None, steps: Sequence[dict], looked: int, outcome: str, failed: bool = False
) -> None:
    if run is not None:
        conn.execute(
            "UPDATE runs SET finished_at = now(), steps = %s, looked = %s, outcome = %s, failed = %s "
            "WHERE id = %s",
            [Jsonb(list(steps)), looked, outcome, failed, run],
        )


def _for_postgres(fields: dict) -> dict:
    if "details" not in fields:
        return fields
    details = [one if isinstance(one, dict) else one.model_dump() for one in fields["details"]]
    return fields | {"details": Jsonb(details)}
