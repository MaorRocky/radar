"""End to end through the real Deep Agents graph, with scripted models and no network."""

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langfuse import Langfuse
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import Field

from radar import cycle as cycle_module
from radar.agent import build_agent
from radar.cycle import Radar, select_alerts
from radar.models import Decision
from radar.observability import Observability
from radar.telegram import TelegramError


class ScriptedModel(GenericFakeChatModel):
    seen: list = Field(default_factory=list)  # the messages of each call

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(messages)
        return super()._generate(messages, *args, **kwargs)


def reply(content="", tool_calls=()):
    return AIMessage(
        content=content,
        tool_calls=list(tool_calls),
        usage_metadata={"input_tokens": 90, "output_tokens": 10, "total_tokens": 100},
        response_metadata={"model_name": "scripted", "cost": 0.01},
    )


class FakeTelegram:
    def __init__(self, fail=False):
        self.fail, self.sent = fail, []

    async def send_alert(self, alert):
        if self.fail:
            raise TelegramError("down")
        self.sent.append(alert["headline"])


@pytest.fixture
def radar_with(settings, interests, store, monkeypatch):
    def make(items, main_replies, investigator_replies=(), obs=None, telegram=None):
        async def fake_collect(*_):
            return items, []

        monkeypatch.setattr(cycle_module, "collect", fake_collect)
        agent = build_agent(
            settings,
            model=ScriptedModel(messages=iter(main_replies)),
            investigator_model=ScriptedModel(messages=iter(investigator_replies)),
        )
        return Radar(
            settings, interests, store, agent, telegram or FakeTelegram(), obs or Observability()
        )

    return make


def investigate(item_id):
    return {
        "name": "task",
        "args": {"description": f"Check {item_id}", "subagent_type": "investigator"},
        "id": "call-1",
    }


async def test_investigates_alerts_and_traces(radar_with, make_item, make_alert, store):
    scores = []
    exporter = InMemorySpanExporter()
    client = Langfuse(
        public_key="pk-test",
        secret_key="sk-test",
        base_url="http://langfuse.invalid",
        span_exporter=exporter,
        httpx_client=httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(207, json={}))
        ),
    )
    client.create_score = lambda **kwargs: scores.append(kwargs)
    final = Decision(alerts=[make_alert("hn:1")], reasoning="One stood out.")
    radar = radar_with(
        [make_item("hn:1"), make_item("hn:2")],
        [reply(tool_calls=[investigate("hn:1")]), reply(final.model_dump_json())],
        [reply("It is real.")],
        obs=Observability(client),
    )

    result = await radar.run_cycle()

    assert radar.telegram.sent == ["Big news"]
    assert result["metrics"]["tokens"] == 300  # two main calls and one sub-agent call
    assert result["metrics"]["cost_usd"] == 0.03
    assert store.tokens_today() == 300
    assert store.unseen([make_item("hn:1"), make_item("hn:2")]) == []

    client.flush()
    spans = exporter.get_finished_spans()
    assert len({span.context.trace_id for span in spans}) == 1
    assert {"radar-cycle", "investigator"} <= {span.name for span in spans}
    by_name = {score["name"]: score for score in scores}
    assert by_name["alerts"]["value"] == 1
    assert by_name["interrupted"]["data_type"] == "BOOLEAN"

    alert = store.recent_alerts()[0]
    assert alert["trace_id"] == f"{spans[0].context.trace_id:032x}"
    radar.obs.record_feedback(store.set_feedback(alert["id"], useful=False))
    assert (scores[-1]["name"], scores[-1]["value"]) == ("user_feedback", 0.0)
    assert scores[-1]["trace_id"] == alert["trace_id"]


async def test_nothing_new_never_calls_the_model(radar_with, make_item, store):
    store.commit_cycle([make_item("hn:1")], [], None)
    radar = radar_with([make_item("hn:1")], [])  # an empty script would raise if called
    result = await radar.run_cycle()
    assert result["skipped"] == "nothing new"


async def test_token_limit_stops_the_model(radar_with, make_item, store, settings):
    store.add_tokens(settings.max_tokens_per_day)
    result = await radar_with([make_item()], []).run_cycle()
    assert result["skipped"] == "daily token limit reached"


async def test_failed_run_keeps_items_and_counts_tokens(radar_with, make_item, store):
    radar = radar_with([make_item()], [reply(tool_calls=[investigate("hn:1")])], [])
    with pytest.raises(Exception):  # noqa: B017  the script runs out mid-run
        await radar.run_cycle()
    assert len(store.unseen([make_item()])) == 1
    assert store.tokens_today() == 100


async def test_undelivered_alert_is_retried(radar_with, make_item, make_alert, store):
    final = Decision(alerts=[make_alert()], reasoning="").model_dump_json()
    radar = radar_with([make_item()], [reply(final)], telegram=FakeTelegram(fail=True))
    await radar.run_cycle()
    assert len(store.undelivered()) == 1

    radar.telegram.fail = False
    await radar.run_cycle()  # nothing new, but the queued alert still goes out
    assert radar.telegram.sent == ["Big news"]
    assert store.undelivered() == []


async def test_min_score_sets_the_bar_in_prompt_and_code(settings, make_item, make_alert):
    settings.min_score = 65
    final = Decision(alerts=[make_alert(score=70)], reasoning="").model_dump_json()
    model = ScriptedModel(messages=iter([reply(final)]))
    agent = build_agent(settings, model=model, investigator_model=model)
    result = await agent.ainvoke({"messages": [("user", "go")]})

    assert "The user's bar is 65:" in model.seen[0][0].text
    decision = result["structured_response"]
    assert len(select_alerts(decision, [make_item()], settings.min_score, room=5)) == 1


def test_limits_are_enforced_in_code(make_item, make_alert):
    decision = Decision(
        alerts=[
            make_alert("hn:1", 80),
            make_alert("hn:1", 95),
            make_alert("hn:2", 99),
            make_alert("hn:3", 40),
            make_alert("made-up", 100),
        ],
        reasoning="",
    )
    items = [make_item(f"hn:{n}") for n in (1, 2, 3)]
    picked = select_alerts(decision, items, min_score=75, room=5)
    assert [(a.item_id, a.score) for a, _ in picked] == [("hn:2", 99), ("hn:1", 95)]
    assert len(select_alerts(decision, items, min_score=75, room=1)) == 1


def test_decision_schema_is_strict():
    schema = Decision.model_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["$defs"]["Alert"]["additionalProperties"] is False
