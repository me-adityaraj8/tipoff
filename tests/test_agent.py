"""The agent loop, its limits."""

import json
import time

import httpx2
import pytest
from pretend_ai import says, stops, tools, uses
from pydantic import BaseModel

from tipoff.agent import AI, AgentError, Answer, Step, Tool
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


def ask(ai, text="What is 2 + 3?"):
    return list(ai.run("test", "You add numbers.", [{"role": "user", "content": text}], TOOLS))


def test_it_runs_the_tools_it_picks_until_there_is_an_answer(ai, pretend):
    pretend.will(uses("add", a=2, b=3), uses("add", a=5, b=5), says("It's 10."))
    *steps, answer = ask(ai)

    assert steps == [Step("add", {"a": 2, "b": 3}), Step("add", {"a": 5, "b": 5})]
    assert isinstance(answer, Answer)
    assert answer.text == "It's 10."
    assert pretend.tool_results() == ["5", "10"]
    assert [m["role"] for m in pretend.requests[-1]["messages"]] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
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
def test_the_ai_is_told_what_went_wrong_and_can_carry_on(ai, pretend, call, explanation):
    pretend.will(call, says("Sorry about that."))
    answer = ask(ai)[-1]

    [result] = pretend.tool_results()
    assert result.startswith("Error: ")
    assert explanation in result
    assert answer.text == "Sorry about that."


def test_a_bug_in_a_tool_does_not_leak_its_details(ai, pretend):
    pretend.will(uses("add", a=0, b=1), says("That didn't work."))
    ask(ai)

    [result] = pretend.tool_results()
    assert result.startswith("Error: ")
    assert "secret" not in result


def test_it_gives_up_when_the_ai_keeps_going_in_circles(ai, pretend):
    pretend.will(*[uses("add", a=1, b=1) for _ in range(50)])

    with pytest.raises(AgentError, match="too many steps"):
        ask(ai)
    assert len(pretend.requests) < 15


@pytest.mark.parametrize("reason", ["length", "content_filter", "something_new"])
def test_an_unfinished_answer_is_never_used(ai, pretend, reason):
    pretend.will(stops(reason))

    with pytest.raises(AgentError):
        ask(ai)


def test_a_tool_call_that_was_cut_off_is_not_run(ai, pretend):
    pretend.will(uses("add", a=2, b=3) | {"finish_reason": "length"})
    steps = []

    with pytest.raises(AgentError):
        steps.extend(ai.run("test", "You add numbers.", [{"role": "user", "content": "2 + 3?"}], TOOLS))

    assert steps == []


# --- answers in a fixed form ----------------------------------------------------


class Sum(BaseModel):
    total: int


def ask_for_sum(ai, tools=TOOLS):
    question = [{"role": "user", "content": "What is 2 + 3?"}]
    return list(ai.run("test", "You add numbers.", question, tools, answer_as=Sum))[-1].text


def test_an_answer_that_already_has_the_right_form_needs_no_second_request(ai, pretend):
    pretend.will(uses("add", a=2, b=3), says('{"total": 5}'))

    assert ask_for_sum(ai) == '{"total": 5}'
    assert len(pretend.requests) == 2


def test_it_hands_in_its_answer_with_a_tool_of_its_own(ai, pretend):
    pretend.will(uses("add", a=2, b=3), uses("answer", total=5))
    question = [{"role": "user", "content": "What is 2 + 3?"}]
    *steps, answer = ai.run("test", "You add numbers.", question, TOOLS, answer_as=Sum)

    assert json.loads(answer.text) == {"total": 5}
    assert [step.tool for step in steps] == ["add"]  # handing it in isn't a step worth showing
    assert "answer" in tools(pretend.requests[0])


def test_an_answer_handed_in_wrongly_can_be_corrected(ai, pretend):
    pretend.will(uses("answer", total="five"), uses("answer", total=5))

    assert json.loads(ask_for_sum(ai)) == {"total": 5}
    assert pretend.tool_results()[0].startswith("Error: ")


def test_an_answer_in_the_wrong_form_is_asked_for_once_more(ai, pretend):
    pretend.will(says("It's 5."), says('{"total": 5}'))

    assert ask_for_sum(ai) == '{"total": 5}'
    first, second = pretend.requests
    assert "response_format" not in first  # it can't be used together with tools
    assert second["response_format"]["json_schema"]["schema"]["properties"].keys() == {"total"}
    assert "tools" not in second


def garbled() -> httpx2.Response:
    """What Groq sends when the model wrote a tool call that makes no sense."""
    error = {"message": "attempted to call tool 'json'", "code": "tool_use_failed"}
    return httpx2.Response(400, json={"error": error})


def test_a_garbled_tool_call_is_tried_once_more(ai, pretend):
    pretend.will(garbled(), says("5"))

    assert ask(ai)[-1].text == "5"
    first, second = pretend.requests
    assert (
        "attempted to call tool 'json'" in second["messages"][-1]["content"]
    )  # or it can't know what to fix
    assert second["messages"][:-1] == first["messages"]


def test_it_does_not_try_a_garbled_tool_call_forever(ai, pretend):
    pretend.will(garbled(), garbled(), says("5"))

    with pytest.raises(AgentError):
        ask(ai)
    assert len(pretend.requests) == 2


def test_without_tools_the_form_is_fixed_from_the_start(ai, pretend):
    pretend.will(says('{"total": 5}'))
    ask_for_sum(ai, tools=[])

    assert "response_format" in pretend.requests[0]


# --- the free limit -------------------------------------------------------------


def test_every_request_counts_towards_the_daily_limit(ai, pretend, store):
    pretend.usage = {"prompt_tokens": 1000, "completion_tokens": 500}
    pretend.will(uses("add", a=2, b=3), says("5"))
    ask(ai)

    assert store.ai_tokens_today() == 3000


def test_nothing_is_sent_once_the_daily_limit_is_reached(ai, pretend, store):
    store.record_ai_run("test", "openai/gpt-oss-120b", 90_000, 10_000)

    with pytest.raises(AgentError, match="limit"):
        ask(ai)
    assert pretend.requests == []


def test_what_was_used_yesterday_does_not_count(ai, pretend, store, sql):
    store.record_ai_run("test", "openai/gpt-oss-120b", 100_000, 0)
    sql("UPDATE ai_runs SET created_at = now() - interval '25 hours'")
    pretend.will(says("5"))

    assert ask(ai)[-1].text == "5"


# --- when the AI can't be reached -----------------------------------------------


@pytest.mark.parametrize(
    ("status", "message", "explanation"),
    [
        (401, "Invalid API Key", "key"),
        (429, "Rate limit reached", "free limit"),
        (413, "Request too large", "too long"),
        (500, "oops", "isn't working"),
    ],
)
def test_problems_with_the_ai_are_explained(ai, pretend, status, message, explanation):
    pretend.will(httpx2.Response(status, json={"error": {"message": message}}))

    with pytest.raises(AgentError, match=explanation):
        ask(ai)


def test_without_a_key_it_says_so_instead_of_crashing(store):
    ai = AI(None, store, model="openai/gpt-oss-120b", tokens_per_day=1)

    assert ai.has_key is False
    with pytest.raises(AgentError, match="no AI key"):
        ask(ai)


# --- backup models ----------------------------------------------------------------


def used_up(seconds=864) -> httpx2.Response:
    """What Groq sends when a model's free limit for today is gone. Each model has its own."""
    error = {"message": "Rate limit reached on requests per day", "code": "rate_limit_exceeded"}
    return httpx2.Response(429, json={"error": error}, headers={"retry-after": str(seconds)})


@pytest.fixture
def three(pretend, store):
    return AI(pretend.client, store, "big", 100_000, backups=("small", "other"))


def models(pretend) -> list[str]:
    return [request["model"] for request in pretend.requests]


def test_a_backup_answers_when_the_limit_is_used_up(three, pretend):
    pretend.will(used_up(), says("5"))
    [answer] = ask(three)
    assert (answer.text, answer.model) == ("5", "small")
    assert models(pretend) == ["big", "small"]


def test_a_model_that_is_used_up_is_left_alone_for_a_while(three, pretend, monkeypatch):
    pretend.will(used_up(), says("5"), says("6"))
    ask(three)
    ask(three)
    assert models(pretend) == ["big", "small", "small"]

    later = time.monotonic() + 865
    monkeypatch.setattr("tipoff.agent.time.monotonic", lambda: later)
    pretend.will(says("7"))
    ask(three)
    assert models(pretend)[-1] == "big"


@pytest.mark.parametrize("status", [500, 503])
def test_a_backup_also_helps_when_a_model_is_down(three, pretend, status):
    pretend.will(httpx2.Response(status, json={"error": {"message": "oops"}}), says("5"))
    assert ask(three)[-1].text == "5"


def test_a_wrong_key_is_not_tried_on_every_model(three, pretend):
    pretend.will(httpx2.Response(401, json={"error": {"message": "Invalid API Key"}}))
    with pytest.raises(AgentError, match="key"):
        ask(three)
    assert models(pretend) == ["big"]


def test_when_every_model_is_used_up_it_says_so_and_stops_asking(three, pretend):
    pretend.will(used_up(), used_up(), used_up())
    for _ in range(2):
        with pytest.raises(AgentError, match="free limit"):
            ask(three)
    assert models(pretend) == ["big", "small", "other"]


def test_a_short_wait_is_tried_again_when_there_is_nothing_else(three, pretend):
    pretend.will(used_up(900), used_up(900), used_up(5), says("5"))
    with pytest.raises(AgentError, match="free limit"):
        ask(three)
    assert ask(three)[-1].text == "5"
    assert models(pretend)[-1] == "other"


def test_each_model_has_a_daily_limit_of_its_own(three, pretend, store):
    store.record_ai_run("chat", "big", 100_000, 0)
    pretend.will(says("5"))
    ask(three)
    assert models(pretend) == ["small"]
    assert store.ai_tokens_today("big") == 100_000
    assert store.ai_tokens_today("small") == 1_100
    assert store.ai_tokens_today() == 101_100


def test_tools_carry_on_with_the_backup(three, pretend):
    pretend.will(uses("add", a=2, b=3), used_up(), says("5"))
    assert ask(three)[-1].text == "5"
    assert pretend.tool_results() == ["5"]
