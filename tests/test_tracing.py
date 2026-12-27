"""Tracing: what a recorded run looks like, and that nobody's words leave with it."""

import base64
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from threading import Thread

import httpx2
import pytest
from conftest import described, listing
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pretend_ai import says, stops, uses
from pydantic import BaseModel

from tipoff.agent import AI, AgentError, Tool
from tipoff.chat import Chat
from tipoff.evidence import Case, from_listing
from tipoff.judge import JudgeError
from tipoff.models import Problem
from tipoff.settings import Settings
from tipoff.team import JudgeTeam
from tipoff.tracing import OFF, Tracing, tracing_for

_numbers = count(1)


class Add(BaseModel):
    a: int
    b: int


def add(numbers: Add) -> str:
    if numbers.a == 13:
        raise Problem("13 is a private number")
    return str(numbers.a + numbers.b)


TOOLS = [Tool("add", "Add two numbers", Add, add)]


class Recorder:
    """Keeps what would have been sent to Langfuse."""

    def __init__(self, with_text: bool):
        self._sent = InMemorySpanExporter()
        # Langfuse shares one client between everything with the same key, so each test has its own.
        self.tracing = Tracing(
            f"pk-test-{next(_numbers)}", "sk-test", "https://langfuse.example", "test", with_text, self._sent
        )

    def spans(self) -> dict[str, dict]:
        self.tracing.flush()
        return {span.name: self._about(span) for span in self._sent.get_finished_spans()}

    def requests(self) -> dict[str, dict]:
        """Only the requests to the AI. One of the team's agents has the same name as its step."""
        self.tracing.flush()
        about = {span.name: self._about(span) for span in self._sent.get_finished_spans()
                 if span.attributes["langfuse.observation.type"] == "generation"}  # fmt: skip
        return about

    def everything(self) -> str:
        self.tracing.flush()
        return "\n".join(span.to_json() for span in self._sent.get_finished_spans())

    def traces(self) -> set[int]:
        self.tracing.flush()
        return {span.context.trace_id for span in self._sent.get_finished_spans()}

    def _about(self, span) -> dict:
        names = {one.context.span_id: one.name for one in self._sent.get_finished_spans()}
        short = {key.removeprefix("langfuse.observation."): value for key, value in span.attributes.items()}
        return short | {"inside": names.get(span.parent.span_id) if span.parent else None}


@pytest.fixture
def private():
    return Recorder(with_text=False)


@pytest.fixture
def full():
    return Recorder(with_text=True)


def traced(pretend, store, recorder) -> AI:
    return AI(pretend.client, store, "openai/gpt-oss-120b", 100_000, recorder.tracing)


def ask(ai, text="What is 2 + 3?"):
    return list(ai.run("chat", "You add numbers.", [{"role": "user", "content": text}], TOOLS))


def test_a_run_is_recorded_step_by_step(pretend, store, private):
    pretend.will(uses("add", a=2, b=3), says("It's 5."))
    ask(traced(pretend, store, private))

    spans = private.spans()
    assert {name: (one["type"], one["inside"]) for name, one in spans.items()} == {
        "chat": ("agent", None),
        "ask the AI": ("generation", "chat"),
        "add": ("tool", "chat"),
    }
    assert spans["ask the AI"]["model.name"] == "openai/gpt-oss-120b"
    assert json.loads(spans["ask the AI"]["usage_details"]) == {"input": 1000, "output": 100}
    assert len(private.traces()) == 1


def test_nobodys_words_are_sent(pretend, store, private):
    pretend.will(
        uses("add", a=13, b=77123), uses("invented-by-the-model", a=1, b=1), says("a private answer")
    )
    ask(traced(pretend, store, private), "my private question")

    sent = private.everything()
    assert "ask the AI" in sent
    for secret in ("private", "77123", "invented-by-the-model", "You add numbers"):
        assert secret not in sent


def test_pictures_in_a_text_are_not_uploaded(pretend, store, private, monkeypatch):
    from langfuse._task_manager.media_manager import MediaManager

    monkeypatch.setattr(MediaManager, "_process_media", lambda *a, **k: pytest.fail("it was uploaded"))
    pretend.will(says("Nice."))
    ask(traced(pretend, store, private), "data:image/png;base64,aGVsbG8=")
    assert "aGVsbG8" not in private.everything()


def test_made_up_listings_can_be_recorded_in_full(pretend, store, full):
    pretend.will(uses("add", a=2, b=3), says("It's 5."))
    ask(traced(pretend, store, full))

    spans = full.spans()
    assert "What is 2 + 3?" in spans["chat"]["input"]
    assert spans["chat"]["output"] == "It's 5."
    assert json.loads(spans["add"]["input"]) == {"a": 2, "b": 3}
    assert spans["add"]["output"] == "5"


def test_a_failed_run_says_so(pretend, store, private):
    pretend.will(httpx2.Response(429, json={"error": {"message": "private details", "code": "rate_limit"}}))
    with pytest.raises(AgentError):
        ask(traced(pretend, store, private))

    spans = private.spans()
    assert spans["chat"]["level"] == spans["ask the AI"]["level"] == "ERROR"
    assert "free limit is used up" in spans["chat"]["metadata.problem"]
    assert "private details" not in private.everything()


def test_a_tool_that_refuses_is_marked(pretend, store, private):
    pretend.will(uses("add", a=13, b=1), says("Sorry."))
    ask(traced(pretend, store, private))
    assert private.spans()["add"]["level"] == "WARNING"


def test_a_run_that_nobody_waits_for_is_still_finished(pretend, store, private):
    pretend.will(uses("add", a=2, b=3))
    run = traced(pretend, store, private).run("chat", "Add.", [{"role": "user", "content": "2 + 3"}], TOOLS)
    next(run)
    run.close()  # the person closed the page
    assert "chat" in private.spans()


# --- the team ---------------------------------------------------------------------


def judge(pretend, store, shops, recorder):
    watch = store.add_watch(described(wants="a private wish"))
    item = listing(title="Apple iPhone 17 Pro 256GB private title")
    team = JudgeTeam(traced(pretend, store, recorder), shops.catalog, shops.fetcher)
    return team(watch, [Case(item, tuple(from_listing(watch, item)))], [])


def the_team_answers(pretend, shops):
    shops.sells(120_000_00)
    asked = {"who": "price", "listing": 1, "question": "a private question"}
    verdict = {"listing": 1, "reason": "a private reason", "good": True, "check_first": ""}
    pretend.will_as("You plan", says(json.dumps({"assignments": [asked]})))
    pretend.will_as("You research", uses("compare_prices", words="private words"), says("private report"))
    pretend.will_as("You decide whether", says(json.dumps({"verdicts": [verdict]})))
    pretend.will_as("You challenge", says(json.dumps({"objections": []})))


def test_the_team_is_one_trace_with_every_agent_in_it(pretend, store, shops, private):
    the_team_answers(pretend, shops)
    [decision] = judge(pretend, store, shops, private)

    assert decision.good
    spans = private.spans()
    asked = private.requests()
    assert set(asked) == {"judge: planner", "judge: price", "judge", "judge: critic"}
    assert all(json.loads(one["usage_details"])["input"] == 1000 for one in asked.values())
    assert spans["team"]["inside"] is None
    assert spans["compare_prices"]["type"] == "tool"
    assert len(private.traces()) == 1


def test_nobodys_words_are_sent_by_the_team(pretend, store, shops, private):
    the_team_answers(pretend, shops)
    judge(pretend, store, shops, private)
    assert "judge: planner" in private.everything()
    assert "private" not in private.everything()
    assert "iPhone" not in private.everything()


@pytest.mark.parametrize("answer", [says('{"private": 1}'), stops("length")], ids=["unclear", "cut off"])
def test_a_failed_team_says_so_without_the_details(pretend, store, shops, private, answer):
    pretend.will_as("You plan", answer)
    with pytest.raises(JudgeError):
        judge(pretend, store, shops, private)

    assert private.spans()["team"]["level"] == "ERROR"
    assert "private" not in private.everything()


def test_the_teams_words_can_be_recorded_in_full(pretend, store, shops, full):
    the_team_answers(pretend, shops)
    judge(pretend, store, shops, full)
    assert "a private reason" in full.everything()


def test_the_chat_is_recorded_without_anyones_words_before_and_after_a_yes(pretend, store, shops, private):
    watch = store.add_watch(described(title="A private phone"))
    ai = traced(pretend, store, private)
    chat = Chat(ai, store, shops.catalog, shops.fetcher, shops.google, Settings(_env_file=None))
    pretend.will(
        uses("pause_or_stop", watches=[watch.id], to="paused"), says("Your private phone is paused.")
    )
    *_, asked = chat.send("Pause my private phone")
    list(chat.reply(asked["ask"]["id"], True))

    assert private.spans()["pause_or_stop"]["inside"] == "chat"
    assert len(private.traces()) == 2  # nobody knows how long the answer takes, so each part is one
    assert "private" not in private.everything()


# --- turning it on ----------------------------------------------------------------


@pytest.mark.parametrize("keys", [{}, {"langfuse_public_key": "pk"}, {"langfuse_secret_key": "sk"}])
def test_it_is_off_until_both_keys_are_there(keys):
    assert tracing_for(Settings(_env_file=None, **keys)) is OFF


def test_live_runs_never_carry_text():
    settings = Settings(_env_file=None, langfuse_public_key="pk-live-test", langfuse_secret_key="sk")
    tracing = tracing_for(settings)
    assert tracing is not OFF
    assert tracing.with_text is False
    tracing.close()


def test_a_broken_langfuse_doesnt_stop_an_answer(pretend, store):
    class Broken(InMemorySpanExporter):
        def export(self, spans):
            raise RuntimeError("Langfuse is down")

    tracing = Tracing("pk-broken", "sk", "https://langfuse.example", "test", False, Broken())
    pretend.will(says("It's 5."))
    [answer] = ask(AI(pretend.client, store, "openai/gpt-oss-120b", 100_000, tracing))
    tracing.flush()
    assert answer.text == "It's 5."


# --- over the wire ----------------------------------------------------------------


@pytest.fixture
def langfuse():
    """A web server on this computer that notes what it's sent."""
    received = []

    class Note(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.path, self.headers["Authorization"], body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args): ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Note)
    Thread(target=server.serve_forever, daemon=True).start()
    server.received = received
    server.address = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()


def test_the_rest_is_sent_when_tipoff_stops(pretend, store, langfuse):
    settings = Settings(
        _env_file=None,
        langfuse_public_key="pk-wire",
        langfuse_secret_key="sk-wire",
        langfuse_address=langfuse.address,
    )
    tracing = tracing_for(settings)
    pretend.will(says("a private answer"))
    ask(AI(pretend.client, store, "openai/gpt-oss-120b", 100_000, tracing), "a private question")
    tracing.close()

    [(path, login, body)] = langfuse.received
    assert path == "/api/public/otel/v1/traces"
    assert login == "Basic " + base64.b64encode(b"pk-wire:sk-wire").decode()
    assert b"ask the AI" in body
    assert b"private" not in body


@pytest.mark.parametrize("keys", [False, True], ids=["no keys", "keys"])
def test_langfuse_is_only_loaded_when_it_is_set_up(tmp_path, keys):
    env = {k: v for k, v in os.environ.items() if not k.startswith("TIPOFF")} | {"HOME": str(tmp_path)}
    if keys:
        env |= {"TIPOFF_LANGFUSE_PUBLIC_KEY": "pk", "TIPOFF_LANGFUSE_SECRET_KEY": "sk"}
    code = (
        "import sys, tipoff.cli; from tipoff.settings import read_settings; "
        "from tipoff.tracing import tracing_for; tracing_for(read_settings()); "
        "print('langfuse' in sys.modules)"
    )
    told = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, text=True, capture_output=True)
    assert told.stdout.split() == [str(keys)], told.stderr
