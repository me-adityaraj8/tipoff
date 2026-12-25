"""Sending one email: through a mail server, or through Brevo.

Free hosts often block the ports that mail servers use. Brevo takes emails as ordinary web requests, which
always get through (https://developers.brevo.com/reference/sendtransacemail).
"""

import logging
import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage

import httpx2

from tipoff.models import Problem
from tipoff.settings import Settings

log = logging.getLogger("tipoff")

Mailer = Callable[..., None]  # (to, subject, text, message_id=None)


class SendError(Problem):
    """Something couldn't be sent. The message must never include a password or token."""


def mailer(settings: Settings) -> Mailer | None:
    """The way to send email that's set up, if there is one."""
    if not settings.can_mail:
        return None
    if settings.brevo_key and settings.email_from:
        return Brevo(settings.brevo_key.get_secret_value(), settings.email_from)
    password = settings.smtp_password.get_secret_value() if settings.smtp_password else None
    return Smtp(settings.smtp_host, settings.smtp_port, settings.smtp_user, password, settings.sender)


class Brevo:
    def __init__(self, key: str, sender: str, transport: httpx2.BaseTransport | None = None):
        self._sender = sender
        self._client = httpx2.Client(transport=transport, timeout=15, headers={"api-key": key})

    def __call__(self, to: str, subject: str, text: str, message_id: str | None = None) -> None:
        email = {
            "sender": {"name": "Tipoff", "email": self._sender},
            "to": [{"email": to}],
            "subject": " ".join(subject.split()),
            "textContent": text,
        }
        try:
            response = self._client.post("https://api.brevo.com/v3/smtp/email", json=email)
        except httpx2.HTTPError:
            raise SendError("The email service couldn't be reached.") from None
        if response.is_success:
            return
        log.warning("Brevo refused an email with status %s", response.status_code)
        if response.status_code in (401, 403):
            raise SendError("The email service didn't accept Tipoff's key.")
        raise SendError("The email service refused the message. Try again later.")


class Smtp:
    def __init__(self, host: str, port: int, user: str | None, password: str | None, sender: str):
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._sender = sender

    def __call__(self, to: str, subject: str, text: str, message_id: str | None = None) -> None:
        message = EmailMessage()
        message["Subject"] = " ".join(subject.split())
        message["From"] = self._sender
        message["To"] = to
        if message_id:
            message["Message-ID"] = message_id
        message.set_content(text)
        try:
            with self._connect() as server:
                if self._user:
                    server.login(self._user, self._password or "")
                server.send_message(message)
        except smtplib.SMTPAuthenticationError:
            raise SendError("The mail server didn't accept the username or password.") from None
        except (smtplib.SMTPException, OSError):
            raise SendError("The mail server couldn't be reached, or refused the message.") from None

    def _connect(self) -> smtplib.SMTP:
        encryption = ssl.create_default_context()
        if self._port == 465:  # encrypted from the first byte
            return smtplib.SMTP_SSL(self._host, self._port, timeout=15, context=encryption)
        server = smtplib.SMTP(self._host, self._port, timeout=15)
        server.starttls(context=encryption)
        return server
