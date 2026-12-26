"""The agent loop.

Ask Claude, run the tools it picks, hand back the results, and repeat until it has an answer.
The chat and the judge both use this loop. They differ only in their instructions and tools.

The functions here import the `anthropic` library themselves. Loading it is most of the work of starting
Tipoff, so that only happens when the AI is on.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from tipoff.models import Problem
from tipoff.store import Store

if TYPE_CHECKING:
    import anthropic

log = logging.getLogger("tipoff")

MAX_STEPS = 8
MAX_TOKENS = 8000  # per answer, including its thinking

# US dollars per million tokens: sent, written by Claude, re-read from its cache.
PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-opus-4-8": (5.00, 25.00, 0.50),  # can step in when Opus 5.6 declines a request
}
HAS_BACKUP_MODEL = {"claude-opus-5-6", "claude-sonnet-5-6"}
BACKUP_MODEL_BETA = "server-side-fallback-2026-07-01"


class AgentError(Problem):
    """The agent couldn't finish."""


@dataclass(frozen=True)
class Tool:
    """Something the agent can do. `input` describes what it must provide, and checks it."""

    name: str
    description: str
    input: type[BaseModel]
    run: Callable[[Any], str]

    @property
    def definition(self) -> dict:
        import anthropic

        schema = anthropic.transform_schema(self.input)
        return {"name": self.name, "description": self.description, "strict": True, "input_schema": schema}


@dataclass(frozen=True)
class Step:
    """The agent is about to use a tool."""

    tool: str
    input: dict


@dataclass(frozen=True)
class Answer:
    """The agent is done. `messages` is the whole conversation, ready to be continued."""

    text: str
    messages: list[dict]


class Claude:
    def __init__(self, client: anthropic.Anthropic | None, store: Store, model: str, limit_per_day: float):
        self.client = client
        self._store = store
        self.model = model
        self.limit_per_day = limit_per_day

    @property
    def has_key(self) -> bool:
        return can_sign_in(self.client)

    def run(
        self,
        purpose: str,
        instructions: str,
        messages: list[dict],
        tools: list[Tool],
        answer_as: type[BaseModel] | None = None,
    ) -> Iterator[Step | Answer]:
        """Yield each Step as it happens, and an Answer at the end.

        Earlier messages are only ever added to, never edited. Claude's thinking is tied to the exact
        conversation it came from, so changing the past would make the API refuse the next request.
        """
        if not self.has_key:
            raise AgentError("There's no Claude key yet, so the AI is off.")
        messages = list(messages)
        tool_named = {tool.name: tool for tool in tools}
        for _ in range(MAX_STEPS):
            response = self._ask(purpose, instructions, messages, tools, answer_as)
            messages.append({"role": "assistant", "content": response.to_dict(mode="json")["content"]})

            if response.stop_reason == "end_turn":
                texts = [block.text for block in response.content if block.type == "text"]
                if not texts:
                    raise AgentError("Claude sent an empty answer. Please try again.")
                yield Answer(texts[-1] if answer_as else "\n\n".join(texts), messages)
                return
            if response.stop_reason == "refusal":
                raise AgentError("Claude declined to help with that.")
            if response.stop_reason != "tool_use":  # cut off, so any tool call in it may be incomplete
                raise AgentError("Claude stopped before it was done. Please try again.")

            results = []
            for block in response.content:
                if block.type == "tool_use":
                    yield Step(block.name, block.input)
                    results.append(_use(tool_named.get(block.name), block))
            messages.append({"role": "user", "content": results})
        raise AgentError("That took too many steps, so I stopped.")

    def _ask(self, purpose, instructions, messages, tools, answer_as) -> anthropic.types.beta.BetaMessage:
        self.check_limit()
        import anthropic

        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": instructions,
            "messages": messages,
            "output_config": {"effort": "medium"},
            "cache_control": {"type": "ephemeral"},  # re-reading the same conversation costs far less
        }
        if tools:
            request["tools"] = [tool.definition for tool in tools]
        if answer_as:
            schema = anthropic.transform_schema(answer_as)
            request["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        if self.model in HAS_BACKUP_MODEL:
            request |= {"betas": [BACKUP_MODEL_BETA], "fallbacks": "default"}

        try:
            response = self.client.beta.messages.create(**request)
        except anthropic.AnthropicError as problem:
            log.warning("Claude request failed: %s", problem)
            raise AgentError(explain(problem)) from problem

        self.record(purpose, response.model, response.usage)
        return response

    def check_limit(self) -> None:
        """Stops a request before it's sent, once today's money is spent."""
        if self._store.ai_spent_today() >= self.limit_per_day:
            raise AgentError(f"Tipoff has reached its daily AI limit of ${self.limit_per_day:.2f}.")

    def record(self, purpose: str, model: str, usage: anthropic.types.beta.BetaUsage) -> None:
        cost = cost_in_dollars(model, usage)
        self._store.record_ai_run(purpose, model, usage.input_tokens, usage.output_tokens, cost)


def can_sign_in(client: anthropic.Anthropic | None) -> bool:
    return bool(client and (client.api_key or client.auth_token or client.credentials))


def cost_in_dollars(model: str, usage: anthropic.types.beta.BetaUsage) -> float:
    # A model that's missing from the list is priced like the dearest one, so the limit still protects you.
    sent, written, reread = PRICES.get(model, max(PRICES.values()))
    return (
        usage.input_tokens * sent
        + (usage.cache_creation_input_tokens or 0) * sent * 1.25
        + (usage.cache_read_input_tokens or 0) * reread
        + usage.output_tokens * written
    ) / 1_000_000


def _use(tool: Tool | None, call: anthropic.types.beta.BetaToolUseBlock) -> dict:
    """Run one tool. Problems go back to Claude as an answer, so it can correct itself."""
    result = {"type": "tool_result", "tool_use_id": call.id}
    try:
        if tool is None:
            raise Problem(f"There's no tool called {call.name}")
        return result | {"content": tool.run(tool.input.model_validate(call.input))}
    except (Problem, ValidationError) as problem:
        return result | {"content": str(problem), "is_error": True}
    except Exception:
        log.exception("The tool %s failed", call.name)
        return result | {"content": "That failed because of a problem inside Tipoff.", "is_error": True}


def explain(problem: anthropic.AnthropicError) -> str:
    import anthropic

    if isinstance(problem, anthropic.PaymentRequiredError) or "credit balance" in str(problem).lower():
        return "Your Claude account is out of credit."
    if isinstance(problem, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "Claude didn't accept your key. Check ANTHROPIC_API_KEY in the .env file."
    if isinstance(problem, anthropic.RateLimitError | anthropic.OverloadedError):
        return "Claude is busy right now. Please try again in a minute."
    if isinstance(problem, anthropic.APIConnectionError):
        return "I couldn't reach Claude. Check the internet connection."
    return "Claude isn't working right now. The log has the details."
