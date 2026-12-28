"""The agent loop.

Ask the AI, run the tools it picks, hand back the results, and repeat until it has an answer.
The judge uses this loop. The chat does the same in chat_graph.py, as a graph that can also wait for a yes.

It speaks the form of API that Groq and most other providers share, so another one is a change of settings.

The functions here import the `openai` library themselves. Loading it is most of the work of starting
Tipoff, so that only happens when the AI is on.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from tipoff.models import Problem
from tipoff.store import Store
from tipoff.tracing import OFF, Nothing, Tracing, failed

if TYPE_CHECKING:
    import openai
    from openai.types.chat import ChatCompletion, ChatCompletionMessageToolCall
    from openai.types.chat.chat_completion import Choice

log = logging.getLogger("tipoff")

MAX_STEPS = 8
HAND_IN = "answer"  # the tool that ends a run whose answer has a fixed form
WORTH_WAITING = 60  # seconds. The limits per minute pass by themselves, but those per day don't
GARBLED = "tool_use_failed"  # what Groq calls a tool call that it refused
MAX_TOKENS = 3000  # per answer, including its thinking. Free limits count it before the answer is written


NO_KEY = "There's no AI key yet, so the AI is off."
USED_UP = "The AI's free limit is used up for now. Please try again later."
DAILY_LIMIT = "Tipoff has reached its daily AI limit. Please try again tomorrow."


class AgentError(Problem):
    """The agent couldn't finish."""


@dataclass(frozen=True)
class Tool:
    """Something the agent can do. `input` describes what it must provide, and checks it."""

    name: str
    description: str
    input: type[BaseModel]
    run: Callable[[Any], str]
    ask: Callable[[Any], dict] | None = None  # what the person must say yes to first. Only the chat can ask
    keep: bool = False  # whether its results may be saved while waiting for the person

    @property
    def definition(self) -> dict:
        """An input that has a default may be left out. Without any of those, the form is strict."""
        schema = schema_of(self.input)
        required = [name for name, field in self.input.model_fields.items() if field.is_required()]
        about = {"name": self.name, "description": self.description, "strict": schema["required"] == required}
        return {"type": "function", "function": about | {"parameters": schema | {"required": required}}}


@dataclass(frozen=True)
class Step:
    """The agent is about to use a tool."""

    tool: str
    input: dict


@dataclass(frozen=True)
class Answer:
    """The agent is done."""

    text: str
    model: str = ""  # which one gave it


class AI:
    """One way in to the AI. Free limits are counted per model, so when the first is used up a backup
    answers, and the first gets its turn again as soon as its provider allows."""

    def __init__(
        self,
        client: openai.OpenAI | None,
        store: Store,
        model: str,
        tokens_per_day: int,
        tracing: Tracing | Nothing = OFF,
        backups: Sequence[str] = (),
    ):
        self.client = client
        self._store = store
        self.model = model
        self.models = [model, *backups]
        self.tokens_per_day = tokens_per_day  # for each model
        self.tracing = tracing
        self._rests_until: dict[str, float] = {}

    @property
    def has_key(self) -> bool:
        return self.client is not None

    def run(
        self,
        purpose: str,
        instructions: str,
        messages: list[dict],
        tools: list[Tool],
        answer_as: type[BaseModel] | None = None,
    ) -> Iterator[Step | Answer]:
        """Yield each Step as it happens, and an Answer at the end."""
        if not self.has_key:
            raise AgentError(NO_KEY)
        trace = self.tracing.start(purpose, "agent", input=messages)
        try:
            for event in self._steps(purpose, instructions, messages, tools, answer_as, trace):
                if isinstance(event, Answer):
                    trace.update(output=event.text)
                yield event
        except AgentError as problem:
            failed(trace, str(problem))
            raise
        finally:  # also when nobody waits for the answer any more
            trace.end()

    def _steps(self, purpose, instructions, messages, tools, answer_as, trace) -> Iterator[Step | Answer]:
        if (
            answer_as and tools
        ):  # a request can't have both tools and a fixed form, so answering is a tool too
            instructions += f"\n\nWhen you're done, call {HAND_IN} with your final answer."
            tools = [*tools, Tool(HAND_IN, "Give your final answer", answer_as, lambda answer: "Done")]
        messages = [{"role": "system", "content": instructions}, *messages]
        tool_named = {tool.name: tool for tool in tools}
        for _ in range(MAX_STEPS):
            reply = self.ask(purpose, messages, tools, None if tools else answer_as, trace)
            choice = reply.choices[0]
            calls, text = read_reply(choice)
            messages.append(to_send_back(choice.message.content, calls))

            if not calls:
                if answer_as and tools and not _fits(answer_as, text):
                    messages.append({"role": "user", "content": "Give that answer again, as JSON only."})
                    tools = []  # without tools, the form is enforced
                    continue
                yield Answer(text, reply.model)
                return

            for call in calls:
                if answer_as and call.function.name == HAND_IN and _fits(answer_as, call.function.arguments):
                    yield Answer(call.function.arguments, reply.model)
                    return
                if call.function.name != HAND_IN:
                    yield Step(call.function.name, inputs_of(call))
                result = use(tool_named.get(call.function.name), call, trace)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        raise AgentError("That took too many steps, so I stopped.")

    def ask(self, purpose, messages, tools, answer_as, trace, must_use: str | None = None) -> ChatCompletion:
        """One question to the AI, within the daily limit. `must_use` names a tool that it has to use now."""
        import openai

        request: dict[str, Any] = {"max_completion_tokens": MAX_TOKENS, "messages": messages}
        if tools:
            request["tools"] = [tool.definition for tool in tools]
        if must_use:
            request["tool_choice"] = {"type": "function", "function": {"name": must_use}}
        if answer_as:
            form = {"name": answer_as.__name__, "strict": True, "schema": schema_of(answer_as)}
            request["response_format"] = {"type": "json_schema", "json_schema": form}

        try:
            try:
                response = self._send(request, trace)
            except openai.BadRequestError as problem:
                if problem.code != GARBLED:
                    raise
                wrong = (
                    f"That tool call was refused, so nothing happened. Correct it: {problem.message[:1000]}"
                )
                request["messages"] = [*messages, {"role": "user", "content": wrong}]
                response = self._send(request, trace)
        except openai.OpenAIError as problem:
            log.warning("AI request failed: %s", problem)
            raise AgentError(explain(problem)) from problem

        if used := response.usage:
            self._store.record_ai_run(purpose, response.model, used.prompt_tokens, used.completion_tokens)
        return response

    def _send(self, request: dict, trace: Any) -> ChatCompletion:
        """One request, to the first model that can take it."""
        import openai

        *others, last = self._ready()
        for model in others:
            try:  # once, because the next model is quicker than waiting for this one
                return self._send_to(model, self.client.with_options(max_retries=0), request, trace)
            except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError) as problem:
                self._let_rest(model, problem)
        try:
            return self._send_to(last, self.client, request, trace)
        except openai.RateLimitError as problem:
            self._let_rest(last, problem)
            raise

    def _ready(self) -> list[str]:
        """The models that can be asked now, the best first."""
        within = [m for m in self.models if self._store.ai_tokens_today(m) < self.tokens_per_day]
        if not within:
            raise AgentError(DAILY_LIMIT)
        now = time.monotonic()
        rests = {model: self._rests_until.get(model, 0) - now for model in within}
        if ready := [model for model in within if rests[model] <= 0]:
            return ready
        soonest = min(within, key=rests.get)
        if rests[soonest] > WORTH_WAITING:
            raise AgentError(USED_UP)
        return [soonest]

    def _let_rest(self, model: str, problem: openai.OpenAIError) -> None:
        response = getattr(problem, "response", None)
        wait = response.headers.get("retry-after", "") if response else ""
        seconds = float(wait) if wait.replace(".", "", 1).isdigit() else WORTH_WAITING
        self._rests_until[model] = time.monotonic() + seconds
        log.info("%s can't answer now, so it rests for %.0f seconds", model, seconds)

    def _send_to(self, model: str, client: openai.OpenAI, request: dict, trace: Any) -> ChatCompletion:
        """One request to one model, as one step of the trace."""
        import openai

        step = trace.start_observation(
            name="ask the AI", as_type="generation", model=model, input=request["messages"]
        )
        try:
            response = client.chat.completions.create(model=model, **request)
            response.model = model  # some providers answer with a longer name, which would count apart
            used = response.usage
            step.update(
                output=response.choices[0].message.model_dump(exclude_none=True),
                usage_details={"input": used.prompt_tokens, "output": used.completion_tokens}
                if used
                else None,
            )
            return response
        except openai.OpenAIError as problem:
            failed(step, explain(problem))
            raise
        finally:
            step.end()

    def check_limit(self) -> None:
        """For the team, which only asks the first model. Stops a request once today's share is used up."""
        if self._store.ai_tokens_today(self.model) >= self.tokens_per_day:
            raise AgentError(DAILY_LIMIT)

    def record(self, purpose: str, sent: int, written: int) -> None:
        self._store.record_ai_run(purpose, self.model, sent, written)


def schema_of(shape: type[BaseModel]) -> dict:
    """What a tool's inputs or an answer must look like, in the strict form that providers enforce."""
    import openai

    schema = openai.pydantic_function_tool(shape)["function"]["parameters"]
    return _plain(schema, schema.get("$defs", {}))


def _plain(schema: Any, parts: dict) -> Any:
    """Everything spelled out in place, because a model isn't shown what a "$ref" points to and guesses.
    Without "format", which not every provider knows. Pydantic still checks dates itself."""
    if isinstance(schema, list):
        return [_plain(one, parts) for one in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        schema = parts[schema["$ref"].split("/")[-1]] | {k: v for k, v in schema.items() if k != "$ref"}
    return {
        key: _plain(value, parts)
        for key, value in schema.items()
        if key != "$defs" and not (key == "format" and isinstance(value, str))
    }


def read_reply(choice: Choice) -> tuple[list[ChatCompletionMessageToolCall], str]:
    """The tools it wants to use, or else its answer."""
    if choice.finish_reason not in ("stop", "tool_calls"):  # any tool call in it may be incomplete
        raise AgentError(unfinished(choice.finish_reason))
    calls = choice.message.tool_calls or []
    text = (choice.message.content or "").strip()
    if not calls and not text:
        raise AgentError("The AI sent an empty answer. Please try again.")
    return calls, text


def to_send_back(text: str | None, calls: list[ChatCompletionMessageToolCall]) -> dict:
    """What the AI said, as part of the next request. Its reasoning stays out: some providers refuse it."""
    message: dict[str, Any] = {"role": "assistant", "content": text or ""}
    if calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments},
            }
            for call in calls
        ]
    return message


def _fits(shape: type[BaseModel], text: str) -> bool:
    try:
        shape.model_validate_json(text)
    except ValidationError:
        return False
    return True


def inputs_of(call: ChatCompletionMessageToolCall) -> dict:
    try:
        inputs = json.loads(call.function.arguments)
    except ValueError:
        return {}
    return inputs if isinstance(inputs, dict) else {}


def use(tool: Tool | None, call: ChatCompletionMessageToolCall, trace: Any) -> str:
    """Run one tool, as one step of the trace."""
    name = tool.name if tool else "a tool that doesn't exist"  # the AI made that name up, from anything
    step = trace.start_observation(name=name, as_type="tool", input=inputs_of(call))
    result = _run(tool, call)
    step.update(output=result, level="WARNING" if result.startswith("Error: ") else None)
    step.end()
    return result


def _run(tool: Tool | None, call: ChatCompletionMessageToolCall) -> str:
    """Problems go back to the AI as an answer, so it can correct itself."""
    try:
        if tool is None:
            raise Problem(f"There's no tool called {call.function.name}")
        return tool.run(tool.input.model_validate_json(call.function.arguments))
    except (Problem, ValidationError) as problem:
        return f"Error: {problem}"
    except Exception:
        log.exception("The tool %s failed", call.function.name)
        return "Error: That failed because of a problem inside Tipoff."


def unfinished(reason: str) -> str:
    if reason == "content_filter":
        return "The AI declined to help with that."
    return "The AI stopped before it was done. Please try again."


def explain(problem: openai.OpenAIError) -> str:
    import openai

    if isinstance(problem, openai.ContentFilterFinishReasonError):
        return unfinished("content_filter")
    if isinstance(problem, openai.LengthFinishReasonError):
        return unfinished("length")
    if isinstance(problem, openai.AuthenticationError | openai.PermissionDeniedError):
        return "The AI didn't accept your key. Check TIPOFF_AI_KEY."
    if isinstance(problem, openai.RateLimitError):
        return USED_UP
    if isinstance(problem, openai.APIStatusError) and problem.status_code == 413:
        return "That's too long for the AI's free limit. Try a shorter message, or clear the chat."
    if isinstance(problem, openai.APIConnectionError):
        return "I couldn't reach the AI. Check the internet connection."
    return "The AI isn't working right now. The log has the details."
