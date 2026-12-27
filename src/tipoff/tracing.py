"""Tracing: a record of every AI run in Langfuse, step by step.

A run shows which requests went to the AI, which tools it picked, how long each took, how many tokens it
used and where it failed. The people who use Tipoff never agreed to more than that, so a live run leaves out
everything anyone wrote: messages, watches, listings and answers. Only scoring sends the text too, because
its listings are made up.

What may leave is a list of what's allowed, and not of what isn't. If Langfuse starts to record something
new, it stays here until somebody decides otherwise.

Langfuse is only loaded when it's set up.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExporter

    from tipoff.settings import Settings

PROBLEM = "problem"  # only ever one of Tipoff's own explanations, so it's safe to send
MAY_LEAVE = {
    "langfuse.observation.type",
    "langfuse.observation.level",
    "langfuse.observation.model.name",
    "langfuse.observation.usage_details",
    f"langfuse.observation.metadata.{PROBLEM}",
    "langfuse.environment",
}
MAY_LEAVE_TOO = "langfuse.internal."  # how Langfuse finds the first step of a run


class Tracing:
    def __init__(
        self,
        public_key: str,
        secret_key: str,
        address: str,
        environment: str,
        with_text: bool,
        sender: SpanExporter | None = None,
    ):
        # Langfuse uploads pictures that it finds in a text by a way of its own, past the filter below.
        os.environ["LANGFUSE_MEDIA_UPLOAD_ENABLED"] = "false"
        from langfuse import Langfuse

        self.with_text = with_text
        self._public_key = public_key
        sender = sender or _sender(public_key, secret_key, address)
        self._langfuse = Langfuse(
            public_key=public_key,
            secret_key=secret_key,
            base_url=address,
            environment=environment,
            span_exporter=sender if with_text else WithoutText(sender),
        )

    def start(self, name: str, kind: str, **about) -> Any:
        """The first step of a run. Steps inside it come from its own start_observation.

        Each step is handed on by hand. Langfuse can also keep track of the current one by itself, but a chat
        answer is streamed, and its parts can be made in different threads.
        """
        return self._langfuse.start_observation(name=name, as_type=kind, **about)

    def for_langchain(self, step: Any) -> list:
        """What LangChain and LangGraph need to record everything they do inside this step."""
        from langfuse.langchain import CallbackHandler

        inside = {"trace_id": step.trace_id, "parent_span_id": step.id}
        return [CallbackHandler(public_key=self._public_key, trace_context=inside)]

    def flush(self) -> None:
        self._langfuse.flush()

    def close(self) -> None:
        """Send what's left. A round of checks on GitHub ends before Langfuse would have sent it."""
        self._langfuse.shutdown()


class Nothing:
    """Stands in for tracing, and for each step, when Langfuse isn't set up."""

    def start(self, *args, **about) -> Nothing:
        return self

    start_observation = update = end = start

    def for_langchain(self, step: Any) -> list:
        return []

    def flush(self) -> None: ...

    close = flush


OFF = Nothing()


def tracing_for(settings: Settings, environment: str = "", with_text: bool = False) -> Tracing | Nothing:
    public, secret = settings.langfuse_public_key, settings.langfuse_secret_key
    if not (public and secret):
        return OFF
    environment = environment or ("live" if settings.address else "local")
    return Tracing(public, secret.get_secret_value(), settings.langfuse_address, environment, with_text)


def failed(step: Any, explanation: str) -> None:
    step.update(level="ERROR", metadata={PROBLEM: explanation})


def _sender(public_key: str, secret_key: str, address: str) -> SpanExporter:
    """Sends steps to Langfuse, the way its own library does."""
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    login = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    return OTLPSpanExporter(
        endpoint=f"{address.rstrip('/')}/api/public/otel/v1/traces",
        headers={
            "Authorization": f"Basic {login}",
            "x-langfuse-public-key": public_key,
            "x-langfuse-ingestion-version": "4",
        },
        timeout=5,
    )


class WithoutText:
    """The last stop before a step is sent. It makes a new one, with only what may leave.

    Langfuse has a filter too, but it can't change the text of an error, and an error can repeat what the AI
    or a person wrote.
    """

    def __init__(self, sender: SpanExporter):
        self._sender = sender
        self.shutdown = sender.shutdown
        self.force_flush = sender.force_flush

    def export(self, spans: Sequence[ReadableSpan]) -> Any:
        return self._sender.export([_shape_of(span) for span in spans])


def _shape_of(span: ReadableSpan) -> ReadableSpan:
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.trace import Status

    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes={
            name: value
            for name, value in span.attributes.items()
            if name in MAY_LEAVE or name.startswith(MAY_LEAVE_TOO)
        },
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )
