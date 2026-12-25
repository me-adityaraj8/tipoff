"""The whole program, started the way a person starts it. Nothing here can reach the real Claude."""

import os
import re
import signal
import socket
import subprocess
import sys
import time

import httpx2
import pytest
from conftest import PATIENCE, SERVER, TEST_DB, described, linked, listing

from tipoff.cli import take_port
from tipoff.models import Decision
from tipoff.settings import Settings


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Program:
    """A running `tipoff` command."""

    def __init__(self, folder, *words, **settings):
        self.port = settings.setdefault("TIPOFF_PORT", str(free_port()))
        self.home = f"http://127.0.0.1:{self.port}"
        # An empty folder as home, and no keys, so that it can't find your .env file or your Claude account.
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC", "TIPOFF"))}
        ours = {"TIPOFF_DATABASE_URL": f"{SERVER}/{TEST_DB}", "TIPOFF_BIG_SHOPS": "false"}
        env = clean | {"HOME": str(folder)} | ours | settings
        self.process = subprocess.Popen(
            [sys.executable, "-m", "tipoff.cli", *words],
            cwd=folder, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )  # fmt: skip

    def call(self, method, path, **body):
        response = httpx2.request(method, self.home + path, json=body or None, timeout=PATIENCE)
        assert response.is_success, response.text
        return response.json()

    def wait_for(self, something):
        deadline = time.monotonic() + PATIENCE
        while time.monotonic() < deadline:
            try:
                if found := something():
                    return found
            except httpx2.ConnectError:
                assert self.process.poll() is None, self.process.stdout.read()
            time.sleep(0.05)
        raise AssertionError("waited too long")

    def end_by_itself(self) -> tuple[int, str]:
        output, _ = self.process.communicate(timeout=PATIENCE)
        return self.process.returncode, output

    def end(self, how=signal.SIGINT) -> tuple[int, str]:
        if self.process.poll() is None:
            self.process.send_signal(how)
        output, _ = self.process.communicate(timeout=PATIENCE)
        return self.process.returncode, output


@pytest.fixture
def program(store, tmp_path):
    running = []

    def start(*words, **settings):
        running.append(Program(tmp_path, *words, **settings))
        return running[-1]

    yield start
    for one in running:
        if one.process.poll() is None:
            one.process.kill()
        one.process.communicate()


LAMP = {"price": 2499, "available": True, "condition": "new", "description": "Solid brass."}


def test_a_price_drop_in_the_practice_shop_becomes_an_alert(program):
    tipoff = program()
    tipoff.wait_for(lambda: tipoff.call("GET", "/api/state"))
    lamp = f"{tipoff.home}/practice/lamp"
    watch = tipoff.call(
        "POST", "/api/watches", title="Desk lamp", search_words=None, link=lamp, target_price=2000,
        condition="new", wants="", details=[], avoid=[], sellers="any", channels=["browser"],
        check_every_hours=None,
    )  # fmt: skip
    path = f"/api/watches/{watch['id']}"
    assert [p["price"] for p in tipoff.wait_for(lambda: tipoff.call("GET", path)["prices"])] == [2499_00]
    assert tipoff.call("GET", "/api/state")["alerts"] == []

    tipoff.call("PUT", "/practice/lamp", **(LAMP | {"price": 1799}))
    tipoff.call("POST", f"{path}/check")
    [alert] = tipoff.wait_for(lambda: tipoff.call("GET", "/api/state")["alerts"])
    [item] = alert["items"]
    assert item["price"] == 1799_00

    now = tipoff.call("GET", "/api/deals/now")[str(item["id"])]
    assert (now["price"], now["available"], now["changed"]) == (1799_00, True, False)
    assert now["picture"].startswith(tipoff.home)
    assert "<svg" in httpx2.get(now["picture"]).text

    code, output = tipoff.end()
    assert code == 0
    assert tipoff.home in output
    assert "Traceback" not in output


def test_a_worker_checks_without_the_page(program, store):
    store.add_watch(linked(url="http://127.0.0.1:9/lamp"))  # refused, which is a result without the internet
    worker = program("worker")
    worker.wait_for(lambda: store.list_watches()[0].failures == 1)
    worker.wait_for(store.workers)  # it signs in, so that the page can tell that someone is checking

    code, output = worker.end(signal.SIGTERM)
    assert code == 0
    assert "Traceback" not in output


def test_the_page_can_run_without_checking(program, store):
    store.add_watch(linked(url="http://127.0.0.1:9/lamp"))
    page = program("page")
    state = page.wait_for(lambda: page.call("GET", "/api/state"))
    code, output = page.end()

    assert state["workers"] == []
    assert store.list_watches()[0].failures == 0
    assert (code, "Traceback" in output) == (0, False)


def test_one_round_can_be_started_by_a_schedule(program, store):
    store.add_watch(linked(url="http://127.0.0.1:9/lamp"))
    code, output = program("once").end_by_itself()

    assert (code, "Traceback" in output) == (0, False)
    assert store.list_watches()[0].failures == 1
    assert store.workers()  # it's expected to come back


def test_docker_can_stop_it_tidily(program):
    tipoff = program()
    tipoff.wait_for(lambda: tipoff.call("GET", "/api/state"))

    code, output = tipoff.end(signal.SIGTERM)
    assert code == 0
    assert "Traceback" not in output


def test_only_this_computer_can_reach_it_unless_a_container_needs_more():
    assert Settings(_env_file=None).host == "127.0.0.1"
    for host in ("127.0.0.1", "0.0.0.0"):
        with take_port(host, free_port()) as listener:
            assert listener.getsockname()[0] == host


def test_old_shop_details_are_wiped_in_the_background(program, store, sql):
    store.add_watch(described())
    store.finish_check(store.take_next_check(), [Decision(listing(), True, "A real one.", "test")])
    sql("UPDATE decisions SET decided_at = now() - interval '11 minutes'")
    worker = program("worker")

    worker.wait_for(lambda: store.recent_alerts()[0]["items"][0]["price"] is None)


@pytest.mark.parametrize(("key", "left"), [("", 1), ("made-up", 0)])
def test_turning_on_the_ai_gives_it_a_look_at_what_the_rules_turned_down(program, store, key, left):
    watch = store.add_watch(described())
    store.finish_check(
        store.take_next_check(), [Decision(listing(), False, "It looks like a case.", "rules")]
    )
    tipoff = program(ANTHROPIC_API_KEY=key, TIPOFF_AI_LIMIT_PER_DAY="0")
    tipoff.wait_for(lambda: tipoff.call("GET", "/api/state"))

    assert len(store.recent_decisions(watch.id)) == left


def test_without_its_database_it_says_how_to_start_it(program):
    code, output = program(TIPOFF_DATABASE_URL=f"postgresql://x:y@127.0.0.1:{free_port()}/x").end_by_itself()

    assert code == 1
    assert "docker compose up -d --wait db" in output
    assert "Traceback" not in output


def test_starting_it_twice_is_explained(program):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        code, output = program(TIPOFF_PORT=str(port)).end_by_itself()

    assert code == 1
    assert re.search(rf"Port {port} .*TIPOFF_PORT", output, re.DOTALL)
    assert "Traceback" not in output


def test_a_mistake_in_the_env_file_is_explained(program, tmp_path):
    (tmp_path / ".env").write_text("TIPOFF_CHECK_EVERY_HOURS=500\nTIPOFF_TELEGRAM_TOKEN=very-secret\n")
    code, output = program().end_by_itself()

    assert code == 1
    assert "check every hours" in output and "168" in output
    assert "very-secret" not in output
    assert "Traceback" not in output


@pytest.mark.parametrize("sign_in", ["none", "empty key", "key", "browser"])
def test_the_ai_library_is_only_loaded_when_the_ai_may_be_on(tmp_path, sign_in):
    """It's most of the work of starting, and a small free host wakes up whenever somebody visits."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC", "TIPOFF"))}
    env["HOME"] = str(tmp_path)
    if sign_in in ("key", "empty key"):
        env["ANTHROPIC_API_KEY"] = "made-up" if sign_in == "key" else ""
    if sign_in == "browser":  # where "ant auth login" keeps it
        (tmp_path / ".config" / "anthropic").mkdir(parents=True)
    code = (
        "import sys; from tipoff.cli import claude_client; from tipoff.settings import read_settings; "
        "client = claude_client(read_settings()); print('anthropic' in sys.modules, client is not None)"
    )
    told = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, text=True, capture_output=True)

    needed = sign_in in ("key", "browser")
    assert told.stdout.split() == [str(needed), str(needed)], told.stderr
