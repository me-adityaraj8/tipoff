"""A stand-in for the Claude API, so tests need no key, no money and no internet.

It works at the network level, so the real SDK is used. It plays back scripted answers, and it
refuses requests that the real API is documented to refuse.
"""

import json
from itertools import count

import anthropic
import httpx2

_ids = count(1)
NOT_IN_STRICT_SCHEMAS = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
}


def says(text: str) -> list[dict]:
    return [
        {"type": "thinking", "thinking": "", "signature": f"sig-{next(_ids)}"},
        {"type": "text", "text": text},
    ]


def uses(tool: str, **inputs) -> list[dict]:
    n = next(_ids)
    return [
        {"type": "thinking", "thinking": "", "signature": f"sig-{n}"},
        {"type": "tool_use", "id": f"toolu_{n}", "name": tool, "input": inputs},
    ]


def stops(reason: str) -> dict:
    return {"content": [{"type": "text", "text": "{"}], "stop_reason": reason}


class PretendClaude:
    def __init__(self):
        self.turns: list = []
        self.turns_for: dict[str, list] = {}
        self.requests: list[dict] = []
        self.refused: list[str] = []
        self.usage = {"input_tokens": 1000, "output_tokens": 100}
        self.served_by: str | None = None

    def will(self, *turns) -> None:
        self.turns += turns

    def will_as(self, role: str, *turns) -> None:
        """What to answer when the instructions contain these words. Agents that work side by side need it,
        because nobody knows which of them asks first."""
        self.turns_for.setdefault(role, []).extend(turns)

    def asked_as(self, role: str) -> list[dict]:
        return [request for request in self.requests if role in request.get("system", "")]

    @property
    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="not-a-real-key",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self._answer)),
        )

    def tool_results(self) -> list[dict]:
        """Everything the tools gave back in the latest request."""
        return [
            block
            for message in self.requests[-1]["messages"]
            if isinstance(message["content"], list)
            for block in message["content"]
            if block["type"] == "tool_result"
        ]

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if problem := self._problem(body):
            self.refused.append(problem)
            error = {"type": "error", "error": {"type": "invalid_request_error", "message": problem}}
            return httpx2.Response(400, json=error)
        self.requests.append(body)
        roles = [turns for role, turns in self.turns_for.items() if turns and role in body.get("system", "")]
        turn = (roles[0] if roles else self.turns).pop(0)
        if isinstance(turn, httpx2.Response):
            return turn
        if isinstance(turn, list):
            wants_tool = any(block["type"] == "tool_use" for block in turn)
            turn = {"content": turn, "stop_reason": "tool_use" if wants_tool else "end_turn"}
        reply = {
            "id": f"msg_{next(_ids)}",
            "type": "message",
            "role": "assistant",
            "model": self.served_by or body["model"],
            "stop_sequence": None,
            "usage": self.usage,
        }
        return httpx2.Response(200, json=reply | turn)

    def _problem(self, body: dict) -> str | None:
        if banned := {"temperature", "top_p", "top_k", "tool_choice", "thinking"} & set(body):
            return f"not supported for this model: {banned}"
        for tool in body.get("tools", []):
            schema = tool["input_schema"]
            if tool.get("strict") is not True or schema.get("additionalProperties") is not False:
                return f"{tool['name']} is not strict"
            if set(schema["required"]) != set(schema["properties"]):
                return f"{tool['name']} has optional inputs"
            if used := {k for p in schema["properties"].values() for k in p} & NOT_IN_STRICT_SCHEMAS:
                return f"{tool['name']} uses {used}"
        inputs = [p for tool in body.get("tools", []) for p in tool["input_schema"]["properties"].values()]
        if sum("anyOf" in p for p in inputs) > 16:
            return "more than 16 inputs can be null, which Haiku 5.5 doesn't allow"

        messages = body["messages"]
        if messages[0]["role"] != "user":
            return "the first message must be from the user"
        for before, after in zip(messages, [*messages[1:], None], strict=True):
            asked = {b["id"] for b in _blocks(before) if b["type"] == "tool_use"}
            answered = (
                {b["tool_use_id"] for b in _blocks(after) if b["type"] == "tool_result"} if after else set()
            )
            if asked != answered:
                return "every tool_use needs a tool_result in the next message"

        for earlier in self.requests:  # earlier parts of the same conversation must come back unchanged
            sent = earlier["messages"]
            if messages[0] == sent[0] and len(messages) > len(sent):
                same_setup = all(earlier.get(k) == body.get(k) for k in ("system", "tools", "model"))
                if messages[: len(sent)] != sent or not same_setup:
                    return "an earlier part of the conversation was edited"
        return None


def _blocks(message: dict) -> list[dict]:
    return message["content"] if isinstance(message["content"], list) else []
