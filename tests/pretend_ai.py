"""A stand-in for the AI's API, so tests need no key and no internet.

It works at the network level, so the real libraries are used. It speaks the form that Groq and most
others share, plays back scripted answers, and refuses requests that the real API is documented to refuse.
"""

import json
from itertools import count

import httpx2
import openai

_ids = count(1)
NOT_IN_STRICT_SCHEMAS = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "pattern",
    "format",
    "minItems",
    "maxItems",
}


def says(text: str) -> dict:
    return {"content": text, "finish_reason": "stop"}


def uses(tool: str, **inputs) -> dict:
    return {"tool": tool, "input": inputs, "finish_reason": "tool_calls"}


def uses_all(*calls: dict) -> dict:
    """Several tools at once."""
    return {"calls": list(calls), "finish_reason": "tool_calls"}


def stops(reason: str) -> dict:
    return {"content": "{", "finish_reason": reason}


class PretendAI:
    def __init__(self):
        self.turns: list = []
        self.turns_for: dict[str, list] = {}
        self.requests: list[dict] = []
        self.refused: list[str] = []
        self.usage = {"prompt_tokens": 1000, "completion_tokens": 100}

    def will(self, *turns) -> None:
        self.turns += turns

    def will_as(self, role: str, *turns) -> None:
        """What to answer when the instructions contain these words. Agents that work side by side need it,
        because nobody knows which of them asks first."""
        self.turns_for.setdefault(role, []).extend(turns)

    def asked_as(self, role: str) -> list[dict]:
        return [request for request in self.requests if role in instructions(request)]

    @property
    def client(self) -> openai.OpenAI:
        return openai.OpenAI(
            api_key="not-a-real-key",
            base_url="https://ai.example/v1",
            max_retries=0,
            http_client=openai.DefaultHttpxClient(transport=httpx2.MockTransport(self._answer)),
        )

    def tool_results(self) -> list[str]:
        """Everything the tools gave back in the latest request."""
        return [m["content"] for m in self.requests[-1]["messages"] if m["role"] == "tool"]

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if problem := self._problem(body):
            self.refused.append(problem)
            error = {"error": {"type": "invalid_request_error", "message": problem}}
            return httpx2.Response(400, json=error)
        self.requests.append(body)
        roles = [turns for role, turns in self.turns_for.items() if turns and role in instructions(body)]
        turn = (roles[0] if roles else self.turns).pop(0)
        if isinstance(turn, httpx2.Response):
            return turn
        message = {"role": "assistant", "content": turn.get("content"), "reasoning": "Hm."}
        if calls := turn.get("calls") or ([turn] if "tool" in turn else []):
            message["tool_calls"] = [
                {
                    "id": f"call_{next(_ids)}",
                    "type": "function",
                    "function": {"name": call["tool"], "arguments": json.dumps(call["input"])},
                }
                for call in calls
            ]
        reply = {
            "id": f"chatcmpl-{next(_ids)}",
            "object": "chat.completion",
            "created": 1,
            "model": body["model"],
            "choices": [{"index": 0, "message": message, "finish_reason": turn["finish_reason"]}],
            "usage": self.usage | {"total_tokens": sum(self.usage.values())},
        }
        return httpx2.Response(200, json=reply)

    def _problem(self, body: dict) -> str | None:
        if body.get("tools") and body.get("response_format"):
            return "tools and a fixed form of answer can't be used together"
        if body.get("stream"):
            return "a fixed form of answer can't be streamed"
        schemas = {tool["function"]["name"]: tool["function"] for tool in body.get("tools", [])}
        called = set(schemas)
        if (chosen := body.get("tool_choice")) and chosen["function"]["name"] not in called:
            return "a tool that it must use has to be one that it has"
        if form := body.get("response_format"):
            schemas["the answer"] = form["json_schema"]
        for name, about in schemas.items():
            schema = about.get("parameters") or about.get("schema")
            if name in called and "$ref" in json.dumps(schema):
                return f"{name} has a $ref. The model isn't shown what it points to, so it guesses"
            optional = set(schema["properties"]) - set(schema["required"])
            if about.get("strict") is not (not optional) or (optional and name not in called):
                return f"{name} is not strict, or only some of its inputs are required"
            for part in _objects(schema):
                if part.get("additionalProperties") is not False:
                    return f"{name} allows other fields"
                if part is not schema and set(part.get("required", [])) != set(part["properties"]):
                    return f"{name} has optional fields"
                if used := {k for p in part["properties"].values() for k in p} & NOT_IN_STRICT_SCHEMAS:
                    return f"{name} uses {used}"

        messages = body["messages"]
        if [m["role"] for m in messages[:2]] != ["system", "user"]:
            return "the instructions and the person's message come first"
        if any("reasoning" in m for m in messages):
            return "not every provider accepts its own reasoning back"
        waiting: set[str] = set()
        for message in messages:
            if message["role"] == "tool":
                if message["tool_call_id"] not in waiting:
                    return "a tool answered without being asked"
                waiting.discard(message["tool_call_id"])
            elif waiting:
                return "every tool call needs an answer before the next message"
            waiting |= {call["id"] for call in message.get("tool_calls") or []}
        return "every tool call needs an answer" if waiting else None


def instructions(request: dict) -> str:
    return request["messages"][0]["content"]


def question(request: dict) -> str:
    return request["messages"][1]["content"]


def tools(request: dict) -> list[str]:
    return [tool["function"]["name"] for tool in request.get("tools", [])]


def _objects(schema):
    """Every object that a schema describes, however deep."""
    if isinstance(schema, dict):
        if "properties" in schema:
            yield schema
        for part in schema.values():
            yield from _objects(part)
    elif isinstance(schema, list):
        for part in schema:
            yield from _objects(part)
