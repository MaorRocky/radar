"""One proactive cycle: collect, decide, queue, deliver, measure."""

import logging
import time
from dataclasses import dataclass

from langchain_core.callbacks import UsageMetadataCallbackHandler

from radar.agent import build_prompt
from radar.config import Interests, Settings
from radar.models import Alert, Decision, Item
from radar.observability import CycleTrace, Observability
from radar.sources import collect
from radar.store import Store
from radar.telegram import Telegram, TelegramError, format_alert

log = logging.getLogger(__name__)


@dataclass
class Radar:
    settings: Settings
    interests: Interests
    store: Store
    agent: object
    telegram: Telegram | None
    obs: Observability

    async def run_cycle(self) -> dict:
        started = time.monotonic()
        metrics: dict[str, float | bool] = {"cycle_ok": False}
        output: dict = {}
        with self.obs.cycle() as trace:
            try:
                output = await self._run(trace, metrics)
                metrics["cycle_ok"] = True
            finally:
                metrics["duration_s"] = round(time.monotonic() - started, 1)
                trace.finish(output, metrics)
        log.info("cycle: %s", metrics)
        return {**output, "metrics": metrics}

    async def _run(self, trace: CycleTrace, metrics: dict) -> dict:
        # Send anything a previous cycle queued but couldn't deliver, even on a quiet cycle.
        await self.deliver()

        items, failed_sources = await collect(self.settings, self.interests)
        candidates = self.store.unseen(items)[: self.settings.max_candidates]
        metrics |= {
            "candidates": len(candidates),
            "failed_sources": len(failed_sources),
            "alerts": 0,
            "tokens": 0,
        }
        if not candidates:
            return {"skipped": "nothing new"}
        if self.store.tokens_today() >= self.settings.max_tokens_per_day:
            return {"skipped": "daily token limit reached"}
        room = self.settings.max_alerts_per_day - self.store.alerts_today()
        if room <= 0:
            return {"skipped": "daily alert limit reached"}

        decision = await self._decide(trace, metrics, candidates)
        accepted = select_alerts(decision, candidates, self.settings.min_score, room)
        self.store.commit_cycle(candidates, accepted, trace.trace_id)
        metrics["alerts"] = len(accepted)
        metrics["interrupted"] = bool(accepted)
        await self.deliver()
        return {
            "alerts": [alert.model_dump() for alert, _ in accepted],
            "reasoning": decision.reasoning,
        }

    async def _decide(self, trace: CycleTrace, metrics: dict, items: list[Item]) -> Decision:
        usage = UsageMetadataCallbackHandler()
        prompt = build_prompt(self.interests, self.store.recent_alerts(), items)
        try:
            result = await self.agent.ainvoke(
                {"messages": [{"role": "user", "content": prompt}]},
                config={"callbacks": [usage, *trace.callbacks], "recursion_limit": 150},
            )
        finally:  # a failed run still cost tokens
            metrics["tokens"] = sum(u["total_tokens"] for u in usage.usage_metadata.values())
            self.store.add_tokens(metrics["tokens"])
        decision = result.get("structured_response")
        if decision is None:
            raise RuntimeError("the agent stopped without a decision (call limit reached?)")
        return decision

    async def deliver(self) -> None:
        for alert in self.store.undelivered():
            if self.telegram:
                try:
                    await self.telegram.send_alert(alert)
                except TelegramError as error:
                    log.warning("alert %s stays queued: %s", alert["id"], error)
                    continue
            else:
                print(f"\n{format_alert(alert)}\n")
            self.store.mark_delivered(alert["id"])


def select_alerts(
    decision: Decision, candidates: list[Item], min_score: int, room: int
) -> list[tuple[Alert, Item]]:
    """Apply the limits in code: the model proposes, it doesn't get the last word."""
    by_id = {item.id: item for item in candidates}
    accepted: dict[str, tuple[Alert, Item]] = {}
    for alert in sorted(decision.alerts, key=lambda a: a.score, reverse=True):
        if alert.item_id in by_id and alert.score >= min_score:
            accepted.setdefault(alert.item_id, (alert, by_id[alert.item_id]))
    return list(accepted.values())[:room]
