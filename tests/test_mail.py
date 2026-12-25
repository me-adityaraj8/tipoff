"""Sending one email, over the web or through a mail server."""

import json

import httpx2
import pytest

from tipoff.mail import Brevo, SendError, mailer
from tipoff.settings import Settings

KEY = "very-secret-key"


def brevo(answer) -> Brevo:
    return Brevo(KEY, "hi@tipoff.example", transport=httpx2.MockTransport(answer))


def test_brevo_gets_the_email_the_way_it_wants_it():
    asked = []

    def answer(request):
        asked.append(request)
        return httpx2.Response(201, json={"messageId": "<1@brevo>"})

    brevo(answer)("asha@example.com", "A lamp\nBcc: x@example.com", "It's cheap.")
    [request] = asked
    assert (request.method, str(request.url)) == ("POST", "https://api.brevo.com/v3/smtp/email")
    assert request.headers["api-key"] == KEY
    assert json.loads(request.content) == {
        "sender": {"name": "Tipoff", "email": "hi@tipoff.example"},
        "to": [{"email": "asha@example.com"}],
        "subject": "A lamp Bcc: x@example.com",
        "textContent": "It's cheap.",
    }


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500])
def test_a_refusal_is_explained_without_the_key(status):
    broken = brevo(lambda _: httpx2.Response(status, json={"code": "x", "message": f"bad {KEY}"}))
    with pytest.raises(SendError) as shown:
        broken("asha@example.com", "Hi", "Hi")
    assert KEY not in str(shown.value)


def test_no_connection_is_explained():
    def answer(request):
        raise httpx2.ConnectError("no route")

    with pytest.raises(SendError, match="couldn't be reached"):
        brevo(answer)("asha@example.com", "Hi", "Hi")


def test_brevo_is_used_when_its_key_is_there():
    base = {"_env_file": None, "email_from": "hi@tipoff.example"}
    assert isinstance(mailer(Settings(**base, brevo_key=KEY, smtp_host="mail.example")), Brevo)
    assert mailer(Settings(**base, smtp_host="mail.example"))
    assert mailer(Settings(**base)) is None
    assert Settings(**base, brevo_key=KEY, email_to="me@example.com").channels == ["browser", "email"]
