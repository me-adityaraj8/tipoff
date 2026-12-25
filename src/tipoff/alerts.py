"""Sending alerts by Telegram and email. (The web page shows alerts by itself.)

Alerts wait in the database. If sending fails, that channel is tried again later without repeating the others.
"""

import logging
from collections.abc import Callable

import httpx2

from tipoff.mail import Mailer, SendError, mailer
from tipoff.models import Problem, format_money
from tipoff.settings import Settings
from tipoff.store import Store

log = logging.getLogger("tipoff")

# Telegram puts the bot's secret token in the web address, and this library logs every address it opens.
logging.getLogger("httpx2").setLevel(logging.WARNING)

TELEGRAM_LIMIT = 4096  # characters in one message


class Sender:
    def __init__(self, store: Store, channels: dict[str, Callable[[dict], None]]):
        self.store = store
        self.channels = channels

    def run_next(self) -> bool:
        """Send the next waiting alert. Returns False when there's nothing to send."""
        delivery = self.store.take_next_delivery()
        if delivery is None:
            return False
        alert_id, channel = delivery["alert_id"], delivery["channel"]
        try:
            if channel not in self.channels:
                raise SendError(f"{channel} isn't set up in the .env file.")
            alert = self.store.get_alert(alert_id)
            if channel == "telegram" and alert["email"]:
                raise SendError("Telegram only works without accounts.")  # it's one person's own chat
            self.channels[channel](alert)
        except Problem as problem:
            self.store.fail_delivery(alert_id, channel, str(problem))
        except Exception:
            log.exception("Sending alert %s by %s failed", alert_id, channel)
            self.store.fail_delivery(alert_id, channel, "Something went wrong inside Tipoff.")
        else:
            self.store.finish_delivery(alert_id, channel)
        return True


def senders(settings: Settings) -> dict[str, Callable[[dict], None]]:
    """The channels that are set up in the .env file."""
    ready: dict[str, Callable[[dict], None]] = {}
    if "telegram" in settings.channels:
        ready["telegram"] = Telegram(settings.telegram_token.get_secret_value(), settings.telegram_chat_id)
    if send := mailer(settings):
        ready["email"] = Email(send, settings.email_to, settings.address)
    return ready


def write_message(alert: dict) -> tuple[str, str]:
    """The subject and the text of an alert."""
    items = alert["items"]
    name = " ".join(alert["watch_title"].split())
    limit = alert["target_price"] and format_money(alert["target_price"], alert["currency"])

    def cost(item: dict) -> str | None:
        return format_money(item["price"], item["currency"]) if item["price"] else None  # None once wiped

    # Without a price, it's an event whose price couldn't be read, or a deal whose price was wiped since.
    unknown = "price on the page" if alert["kind"] == "event" else f"under your {limit} limit"
    cheapest = cost(items[0])
    if len(items) == 1:
        subject = f"{name} for {cheapest}" if cheapest else f"{name}, {unknown}"
    else:
        subject = f"{len(items)} deals on {name}, " + (f"from {cheapest}" if cheapest else unknown)

    by = "with" if alert["kind"] == "flight" else "at"
    parts = []
    for item in items:
        first_line = cost(item) or unknown.capitalize()
        if cost(item) and alert["kind"] == "hotel":
            first_line += " a night"
        if item["seller"]:
            first_line += f" {by} {item['seller']}"
        check = item["check_first"] and f"Check first: {item['check_first']}"
        lines = (first_line, item["title"], item["reason"], check, item["url"])
        parts.append("\n".join(line for line in lines if line))
    return subject, "\n\n".join(parts)


class Telegram:
    def __init__(self, token: str, chat_id: str, transport: httpx2.BaseTransport | None = None):
        self._address = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id
        self._client = httpx2.Client(transport=transport, timeout=15)

    def __call__(self, alert: dict) -> None:
        text = "\n\n".join(write_message(alert))
        message = {
            "chat_id": self._chat_id,
            "text": text if len(text) <= TELEGRAM_LIMIT else text[: TELEGRAM_LIMIT - 1] + "…",
            "link_preview_options": {"is_disabled": True},
        }
        # Errors from the library include the address, and with it the token. So they're never passed on.
        try:
            response = self._client.post(self._address, json=message)
        except httpx2.HTTPError:
            raise SendError("Couldn't reach Telegram.") from None
        if response.status_code != 200:
            try:
                reason = response.json()["description"]
            except (ValueError, KeyError, TypeError):
                reason = f"error {response.status_code}"
            raise SendError(f"Telegram said: {reason}")


class Email:
    """Alerts for the owner of each watch, or for `to` where there are no accounts."""

    def __init__(self, send: Mailer, to: str | None = None, home: str | None = None):
        self._send = send
        self._to = to
        self._home = home

    def __call__(self, alert: dict) -> None:
        to = alert["email"] or self._to
        if not to:
            raise SendError("There's no address to send this alert to.")
        subject, body = write_message(alert)
        if alert["email"]:
            place = f" at {self._home}/#watch/{alert['watch_id']}" if self._home else ""
            body += f"\n\nYou get this because you asked Tipoff to watch it. Change or stop it{place}."
        # The same alert always gets the same ID, so a mail program can spot a repeat.
        self._send(to, subject, body, f"<tipoff.{alert['id']}.{alert['created_at']:%Y%m%d%H%M%S}@localhost>")
