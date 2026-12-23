from datetime import UTC, datetime

import pytest

from radar.config import Interests, Settings
from radar.models import Alert, Item
from radar.store import Store


@pytest.fixture
def settings(monkeypatch) -> Settings:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    return Settings(_env_file=None)


@pytest.fixture
def interests() -> Interests:
    return Interests(about_me="Builds agents", topics=["agents"], github_repos=["a/b"])


@pytest.fixture
def store():
    store = Store(":memory:")
    yield store
    store.close()


@pytest.fixture
def make_item():
    def make(id: str = "hn:1", **kwargs) -> Item:
        defaults = {
            "source": "Hacker News",
            "title": f"Title {id}",
            "url": "https://example.com/post",
            "published": datetime.now(UTC),
        }
        return Item(id=id, **{**defaults, **kwargs})

    return make


@pytest.fixture
def make_alert():
    def make(item_id: str = "hn:1", score: int = 90, **kwargs) -> Alert:
        defaults = {"headline": "Big news", "summary": "It happened.", "why_it_matters": "Agents."}
        return Alert(item_id=item_id, score=score, **{**defaults, **kwargs})

    return make
