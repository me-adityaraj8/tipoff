"""The chat agent as a graph, so that it can stop in the middle and wait for a yes.

    think -> check -> act -> think ... until there's an answer
                \\-> confirm -/   when something needs a yes first

LangGraph saves a waiting graph in Postgres, as a checkpoint. A web page can be closed and a free host falls
asleep, so the answer may come days later and to another process, which goes on from the same point.

The yes comes from the person's click, never through the AI. So nothing that the AI reads can give it.

LangGraph is slow to load, so this file is only imported when someone uses the chat.
"""

import threading
from typing import Any, TypedDict
from weakref import WeakSet

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt
from openai.types.chat import ChatCompletionMessageToolCall as Call
from psycopg.rows import dict_row
from pydantic import ValidationError

from tipoff.agent import AI, MAX_STEPS, AgentError, Step, Tool, inputs_of, read_reply, to_send_back, use
from tipoff.models import Problem
from tipoff.store import Store

DONE = "done"  # sent when something happened that the person said yes to

SAID_NO = "The person said no, so nothing was changed. Leave it as it is."
CHANGED = (
    "Error: Something changed since the person was asked, so nothing was done. Look again, then ask again."
)
NOT_KEPT = "This result isn't kept while waiting for the person. Look again if you need it."

_ready: WeakSet = WeakSet()  # the databases that have LangGraph's tables
_setting_up = threading.Lock()


class State(TypedDict, total=False):
    """Everything that's saved while it waits, so only plain values."""

    messages: list[dict]
    rounds: int
    questions: dict[str, dict]  # for each tool call that needs a yes, what the person is shown
    refused: dict[str, str]  # for each one that makes no sense, why
    yes: bool
    answer: str


def saver_for(store: Store) -> PostgresSaver:
    """Keeps checkpoints in Tipoff's own database."""
    with _setting_up:
        if store.pool not in _ready:
            # It creates its tables itself, one at a time, which only works outside a transaction.
            with psycopg.connect(store.pool.conninfo, autocommit=True, row_factory=dict_row) as conn:
                PostgresSaver(conn).setup()
            _ready.add(store.pool)
    # Only plain values are read back, so what's in the database can't make Python run anything.
    return PostgresSaver(store.pool, serde=JsonPlusSerializer(allowed_msgpack_modules=None))


def build(
    ai: AI, tools: list[Tool], trace: Any, saver: PostgresSaver, first: str | None = None
) -> CompiledStateGraph:
    """`first` names the tool that it has to use before anything else."""
    tool_named = {tool.name: tool for tool in tools}

    def think(state: State) -> State:
        if state.get("rounds", 0) >= MAX_STEPS:
            raise AgentError("That took too many steps, so I stopped.")
        must_use = None if state.get("rounds") else first
        reply = ai.ask("chat", state["messages"], tools, None, trace, must_use).choices[0]
        calls, text = read_reply(reply)
        messages = [*state["messages"], to_send_back(reply.message.content, calls)]
        return {"messages": messages, "rounds": state.get("rounds", 0) + 1, "answer": text}

    def check(state: State) -> State:
        """Finds what needs a yes, before anything happens."""
        questions, refused = {}, {}
        for call in _calls(state):
            tool = tool_named.get(call.function.name)
            if tool and tool.ask:
                try:
                    questions[call.id] = _question(tool, call)
                except (Problem, ValidationError) as problem:
                    refused[call.id] = f"Error: {problem}"
        messages = _without_results(state["messages"], tool_named) if questions else state["messages"]
        return {"messages": messages, "questions": questions, "refused": refused, "yes": False}

    def confirm(state: State) -> State:
        # Stops here. After the answer, this function starts again and interrupt() returns it.
        return {"yes": interrupt(list(state["questions"].values())) is True}

    def act(state: State) -> State:
        tell = get_stream_writer()
        results = []
        for call in _calls(state):
            tool = tool_named.get(call.function.name)
            if call.id in state["refused"]:
                result = state["refused"][call.id]
            elif call.id in state["questions"]:
                result = _do_if_yes(state, tool, call, tell)
            else:
                tell(Step(call.function.name, inputs_of(call)))
                result = use(tool, call, trace)
            results.append({"role": "tool", "tool_call_id": call.id, "content": result})
        return {"messages": [*state["messages"], *results], "questions": {}, "refused": {}, "yes": False}

    def _do_if_yes(state: State, tool: Tool, call: Call, tell) -> str:
        if not state["yes"]:
            return SAID_NO
        try:
            same = _question(tool, call) == state["questions"][call.id]
        except Problem:
            same = False
        if not same:  # the yes was for something else
            return CHANGED
        result = use(tool, call, trace)
        if not result.startswith("Error: "):
            tell(DONE)
        return result

    graph = StateGraph(State)
    for step in (think, check, confirm, act):
        graph.add_node(step.__name__, step)
    graph.add_edge(START, "think")
    graph.add_conditional_edges("think", lambda state: "check" if _calls(state) else END, ["check", END])
    graph.add_conditional_edges(
        "check", lambda state: "confirm" if state["questions"] else "act", ["confirm", "act"]
    )
    graph.add_edge("confirm", "act")
    graph.add_edge("act", "think")
    return graph.compile(checkpointer=saver)


def _calls(state: State) -> list[Call]:
    """The tools that the AI just asked for."""
    return [Call.model_validate(call) for call in state["messages"][-1].get("tool_calls", [])]


def _question(tool: Tool, call: Call) -> dict:
    return tool.ask(tool.input.model_validate_json(call.function.arguments))


def _without_results(messages: list[dict], tool_named: dict[str, Tool]) -> list[dict]:
    """Shops only allow keeping what a search found for a short time, and an answer can take days."""
    names = {
        call["id"]: call["function"]["name"] for message in messages for call in message.get("tool_calls", [])
    }
    keep = {name for name, tool in tool_named.items() if tool.keep}
    return [
        message | {"content": NOT_KEPT}
        if message["role"] == "tool" and names.get(message["tool_call_id"]) not in keep
        else message
        for message in messages
    ]
