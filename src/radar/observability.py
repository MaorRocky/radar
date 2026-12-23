"""Langfuse tracing and metrics. Everything is a no-op when no keys are set.

One cycle is one trace: the LLM calls, tool calls, sub-agents, tokens and cost come from the
LangChain callback, and the product metrics are attached to the same trace as scores.
"""

import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from langfuse import Langfuse, propagate_attributes
from langfuse.langchain import CallbackHandler

from radar.config import Settings

log = logging.getLogger(__name__)


class SpendTracker(BaseCallbackHandler):
    """Adds up tokens and OpenRouter's reported cost across the agent and its sub-agents."""

    def __init__(self) -> None:
        self.tokens = 0
        self.cost_usd = 0.0
        self._lock = threading.Lock()  # sub-agents finish in parallel

    def on_llm_end(self, response: LLMResult, **kwargs) -> None:
        for generation in (g for batch in response.generations for g in batch):
            message = getattr(generation, "message", None)
            if message is None:
                continue
            usage = getattr(message, "usage_metadata", None) or {}
            with self._lock:
                self.tokens += usage.get("total_tokens", 0)
                self.cost_usd += message.response_metadata.get("cost") or 0


class CycleTrace:
    """Handle for one cycle's trace."""

    def __init__(self, client: Langfuse | None, span=None) -> None:
        self._client = client
        self._span = span
        self.trace_id: str | None = client.get_current_trace_id() if client else None

    @property
    def callbacks(self) -> list[BaseCallbackHandler]:
        return [CallbackHandler()] if self._client else []

    def finish(self, output: dict, metrics: dict[str, float | bool]) -> None:
        if not self._client:
            return
        self._span.update(output=output)
        for name, value in metrics.items():
            self._client.create_score(
                trace_id=self.trace_id,
                name=name,
                value=float(value),
                data_type="BOOLEAN" if isinstance(value, bool) else "NUMERIC",
            )


class Observability:
    def __init__(self, client: Langfuse | None = None) -> None:
        self._client = client

    @classmethod
    def from_settings(cls, settings: Settings) -> "Observability":
        if not (settings.langfuse_public_key and settings.langfuse_secret_key):
            log.info("Langfuse is off: no keys set")
            return cls()
        return cls(
            Langfuse(
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key.get_secret_value(),
                base_url=settings.langfuse_base_url,
                environment=settings.langfuse_tracing_environment,
            )
        )

    @contextmanager
    def cycle(self) -> Iterator[CycleTrace]:
        if not self._client:
            yield CycleTrace(None)
            return
        with (
            self._client.start_as_current_observation(name="radar-cycle", as_type="agent") as span,
            propagate_attributes(
                trace_name="radar-cycle",
                session_id=f"radar-{datetime.now(UTC):%Y-%m-%d}",  # groups a day's cycles
                tags=["radar"],
            ),
        ):
            yield CycleTrace(self._client, span)

    def record_feedback(self, alert: sqlite3.Row) -> None:
        """Score the trace that produced the alert. Changing a vote updates the same score."""
        if self._client and alert["trace_id"]:
            self._client.create_score(
                score_id=f"feedback-{alert['trace_id']}-{alert['id']}",
                trace_id=alert["trace_id"],
                name="user_feedback",
                value=float(alert["feedback"]),
                data_type="BOOLEAN",
                comment=alert["headline"],
            )

    def flush(self) -> None:
        if self._client:
            self._client.flush()

    def shutdown(self) -> None:
        if self._client:
            self._client.shutdown()
