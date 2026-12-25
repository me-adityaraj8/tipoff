"""The agent loop, its costs and its limits."""

import httpx2
import pytest
from pretend_claude import says, stops, uses
from pydantic import BaseModel

from tipoff.agent import AgentError, Answer, Claude, Step, Tool
from tipoff.models import Problem


class Add(BaseModel):
    a: int
    b: int


def add(numbers: Add) -> str:
    if numbers.a == 13:
        raise Problem("13 is unlucky")
    if numbers.a == 0:
        raise RuntimeError("secret internals")
    return str(numbers.a + numbers.b)


TOOLS = [Tool("add", "Add two numbers", Add, add)]


def ask(claude, text="What is 2 + 3?"):
    return list(claude.run("test", "You add numbers.", [{"role": "user", "content": text}], TOOLS))


def test_it_runs_the_tools_claude_picks_until_there_is_an_answer(claude, pretend):
    pretend.will(uses("add", a=2, b=3), uses("add", a=5, b=5), says("It's 10."))
    *steps, answer = ask(claude)

    assert steps == [Step("add", {"a": 2, "b": 3}), Step("add", {"a": 5, "b": 5})]
    assert isinstance(answer, Answer)
    assert answer.text == "It's 10."
    assert [r["content"] for r in pretend.tool_results()] == ["5", "10"]
    assert [m["role"] for m in answer.messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]


@pytest.mark.parametrize(
    ("call", "explanation"),
    [
        (uses("add", a=13, b=1), "13 is unlucky"),
        (uses("add", a="lots", b=1), "valid integer"),
        (uses("subtract", a=1, b=1), "no tool called subtract"),
    ],
    ids=["refused by the tool", "nonsense input", "a tool that doesn't exist"],
)
def test_claude_is_told_what_went_wrong_and_can_carry_on(claude, pretend, call, explanation):
    pretend.will(call, says("Sorry about that."))
    answer = ask(claude)[-1]

    [result] = pretend.tool_results()
    assert result["is_error"] is True
    assert explanation in result["content"]
    assert answer.text == "Sorry about that."


def test_a_bug_in_a_tool_does_not_leak_its_details(claude, pretend):
    pretend.will(uses("add", a=0, b=1), says("That didn't work."))
    ask(claude)

    [result] = pretend.tool_results()
    assert result["is_error"] is True
    assert "secret" not in result["content"]


def test_it_gives_up_when_claude_keeps_going_in_circles(claude, pretend):
    pretend.will(*[uses("add", a=1, b=1) for _ in range(50)])

    with pytest.raises(AgentError, match="too many steps"):
        ask(claude)
    assert len(pretend.requests) < 15


@pytest.mark.parametrize("reason", ["max_tokens", "refusal", "schema_enforcement_failed", "server_timeout"])
def test_an_unfinished_answer_is_never_used(claude, pretend, reason):
    pretend.will(stops(reason))

    with pytest.raises(AgentError):
        ask(claude)


def test_a_tool_call_that_was_cut_off_is_not_run(claude, pretend):
    pretend.will({"content": uses("add", a=2, b=3), "stop_reason": "max_tokens"})
    steps = []

    with pytest.raises(AgentError):
        steps.extend(claude.run("test", "You add numbers.", [{"role": "user", "content": "2 + 3?"}], TOOLS))

    assert steps == []


# --- money ----------------------------------------------------------------------


def test_every_call_is_paid_for_from_the_daily_limit(claude, pretend, store):
    # Opus 5.6: $4 per million sent, $5 written to cache, $0.20 re-read from cache, $20 per million answered.
    pretend.usage = {
        "input_tokens": 1000,
        "cache_creation_input_tokens": 2000,
        "cache_read_input_tokens": 10_000,
        "output_tokens": 500,
    }
    pretend.will(says("5"))
    ask(claude)

    assert store.ai_spent_today() == pytest.approx(0.004 + 0.010 + 0.002 + 0.010)


def test_nothing_is_sent_once_the_daily_limit_is_reached(claude, pretend, store):
    store.record_ai_run("test", "claude-opus-5-6", 0, 0, 0.51)

    with pytest.raises(AgentError, match="limit"):
        ask(claude)
    assert pretend.requests == []


def test_yesterdays_spending_does_not_count(claude, pretend, store, sql):
    store.record_ai_run("test", "claude-opus-5-6", 0, 0, 0.51)
    sql("UPDATE ai_runs SET created_at = now() - interval '25 hours'")
    pretend.will(says("5"))

    assert ask(claude)[-1].text == "5"


def test_a_model_we_have_no_price_for_is_never_counted_as_free(claude, pretend, store):
    pretend.served_by = "claude-something-newer"
    pretend.will(says("5"))
    ask(claude)

    assert store.ai_spent_today() >= (1000 * 4 + 100 * 20) / 1_000_000


# --- when Claude can't be reached -----------------------------------------------


def error(status, kind, message):
    return httpx2.Response(status, json={"type": "error", "error": {"type": kind, "message": message}})


@pytest.mark.parametrize(
    ("response", "explanation"),
    [
        (error(401, "authentication_error", "invalid x-api-key"), "key"),
        (error(400, "invalid_request_error", "Your credit balance is too low"), "credit"),
        (error(429, "rate_limit_error", "slow down"), "busy"),
        (error(529, "overloaded_error", "overloaded"), "busy"),
        (error(500, "api_error", "oops"), "isn't working"),
    ],
)
def test_problems_with_claude_are_explained(claude, pretend, response, explanation):
    pretend.will(response)

    with pytest.raises(AgentError, match=explanation):
        ask(claude)


def test_the_backup_model_option_is_only_sent_to_models_that_have_it(pretend, store):
    for model in ("claude-opus-5-6", "claude-haiku-5-5"):
        pretend.will(says("5"))
        ask(Claude(pretend.client, store, model=model, limit_per_day=1))
    opus, haiku = pretend.requests

    assert opus["fallbacks"] == "default"
    assert "fallbacks" not in haiku


def test_without_a_key_it_says_so_instead_of_crashing(pretend, store):
    client = pretend.client
    client.api_key = None
    claude = Claude(client, store, model="claude-opus-5-6", limit_per_day=1)

    assert claude.has_key is False
    with pytest.raises(AgentError, match="no Claude key"):
        ask(claude)
