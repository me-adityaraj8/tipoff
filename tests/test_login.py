"""The login that Tipoff needs once other people can reach its address."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from test_web import open_page

from tipoff import login
from tipoff.models import Problem
from tipoff.settings import Settings, read_settings

ADDRESS = "https://tipoff.example"
PASSWORD = "correct horse battery"


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr(login, "now", lambda: now[0])
    return now


@pytest.fixture
def web(claude, store, shops, clock) -> TestClient:
    settings = Settings(_env_file=None, address=ADDRESS, password=SecretStr(PASSWORD))
    return TestClient(open_page(claude, store, shops, settings).app, base_url=ADDRESS)


def sign_in(web, password: str = PASSWORD):
    return web.post("/api/login", json={"password": password}, headers={"origin": ADDRESS})


def test_nothing_private_shows_before_you_sign_in(web):
    for path in (
        "/api/state",
        "/api/turned-down",
        "/api/activity",
        "/api/chat",
        "/api/watches/1",
        "/nothing",
    ):
        answer = web.get(path)
        assert (answer.status_code, answer.json()) == (401, {"error": "Sign in first."})
    for path in ("/api/watches", "/api/chat", "/api/look", "/api/links/read"):
        assert web.post(path, json={}).status_code == 401
    assert web.put("/practice/lamp", json={}).status_code == 401
    assert "page.js" not in web.get("/").text


def test_visitors_see_what_tipoff_is_and_where_to_sign_in(web):
    assert "landing.js" in web.get("/").text
    assert 'href="/login"' in web.get("/").text
    assert "login.js" in web.get("/login").text


def test_the_login_page_steps_aside_once_you_are_in(web, claude, store, shops):
    sign_in(web)
    answer = web.get("/login", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (303, "/")

    without_password = open_page(claude, store, shops, Settings(_env_file=None))
    assert without_password.get("/login", follow_redirects=False).headers["location"] == "/"


def test_the_password_opens_the_page_and_a_wrong_one_does_not(web):
    wrong = sign_in(web, "something else entirely")
    assert (wrong.status_code, wrong.json()) == (403, {"error": "That isn't the password."})
    assert "set-cookie" not in wrong.headers

    assert sign_in(web).status_code == 200
    assert "page.js" in web.get("/").text
    assert web.get("/api/state").json()["login"] is True


def test_scripts_cannot_read_the_cookie_and_it_only_travels_encrypted(web):
    cookie = sign_in(web).headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    assert PASSWORD not in cookie


def test_a_made_up_or_changed_cookie_is_refused(web, clock):
    sign_in(web)
    good = web.cookies["tipoff"]
    until, _, signature = good.partition(".")
    for bad in (
        "",
        ".",
        "x",
        "1.1",
        f"{int(until) + 1}.{signature}",
        f"{until}.{signature[:-1]}",
        f"²{good}",
    ):
        web.cookies.clear()
        header = {"cookie": f"tipoff={bad}".encode()}
        assert web.get("/api/state", headers=header).status_code == 401


def test_you_stay_signed_in_for_thirty_days(web, clock):
    sign_in(web)
    good = {"cookie": f"tipoff={web.cookies['tipoff']}"}
    web.cookies.clear()
    clock[0] += 29 * 86_400
    assert web.get("/api/state", headers=good).status_code == 200
    clock[0] += 2 * 86_400
    assert web.get("/api/state", headers=good).status_code == 401


def test_signing_out_and_a_new_password_both_end_it(web, claude, store, shops):
    sign_in(web)
    cookie = {"cookie": f"tipoff={web.cookies['tipoff']}"}
    changed = Settings(_env_file=None, address=ADDRESS, password=SecretStr("another long password"))
    other = TestClient(open_page(claude, store, shops, changed).app, base_url=ADDRESS)
    assert other.get("/api/state", headers=cookie).status_code == 401

    assert web.delete("/api/login", headers={"origin": ADDRESS}).status_code == 200
    assert web.get("/api/state").status_code == 401


def test_guessing_is_slow(web, clock):
    for _ in range(10):
        assert sign_in(web, "a wrong password").status_code == 403
    too_many = sign_in(web)  # even the right one has to wait, or guessing would still pay off
    assert too_many.status_code == 429
    assert "minute" in too_many.json()["error"]

    clock[0] += 61
    assert sign_in(web).status_code == 200


def test_only_its_own_address_works(web):
    sign_in(web)
    own = web.post("/api/alerts/read", headers={"origin": ADDRESS})
    assert own.status_code == 200
    evil = web.post("/api/alerts/read", headers={"origin": "https://evil.example"})
    assert evil.status_code == 403
    assert web.get("/api/state", headers={"host": "evil.example"}).status_code == 400
    assert "max-age" in web.get("/").headers["strict-transport-security"]


def test_the_practice_shop_can_be_read_by_the_checks(web):
    """They open it like any other shop's page, so they can't sign in."""
    assert "Brass desk lamp" in web.get("/practice/lamp").text


def test_without_a_password_there_is_no_login(claude, store, shops):
    web = open_page(claude, store, shops, Settings(_env_file=None))
    assert web.get("/api/state").json()["login"] is False
    assert "page.js" in web.get("/").text


def test_a_public_address_needs_a_long_password(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIPOFF_ADDRESS", ADDRESS)
    with pytest.raises(Problem, match="TIPOFF_PASSWORD"):
        read_settings()
    monkeypatch.setenv("TIPOFF_PASSWORD", "too short")
    with pytest.raises(Problem, match="12") as short:
        read_settings()
    assert "too short" not in str(short.value)
    monkeypatch.setenv("TIPOFF_PASSWORD", PASSWORD)
    assert read_settings().address == ADDRESS
    for wrong in ("tipoff.example", "http://tipoff.example", "https://tipoff.example/page"):
        monkeypatch.setenv("TIPOFF_ADDRESS", wrong)
        with pytest.raises(Problem, match="https://"):
            read_settings()


def test_a_host_that_names_the_address_itself_needs_no_setting(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://tipoff-x1.onrender.com")
    with pytest.raises(Problem, match="TIPOFF_PASSWORD"):  # so it can't go online without one by mistake
        read_settings()
    monkeypatch.setenv("TIPOFF_PASSWORD", PASSWORD)
    assert read_settings().address == "https://tipoff-x1.onrender.com"
    monkeypatch.setenv("TIPOFF_ADDRESS", ADDRESS)
    assert read_settings().address == ADDRESS
