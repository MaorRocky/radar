from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Item(BaseModel):
    """Something new from a source. `id` is stable, so it is also the dedupe key."""

    id: str
    source: str
    title: str
    url: str
    published: datetime
    snippet: str = ""


class Alert(BaseModel):
    model_config = ConfigDict(extra="forbid")  # strict schemas need this

    item_id: str = Field(description="Exact id of the candidate this alert is about")
    headline: str = Field(description="Under 90 characters")
    summary: str = Field(description="What happened, in 2-3 plain sentences")
    why_it_matters: str = Field(description="One sentence tying it to this user's interests")
    score: int = Field(description="0-100: how much the user would want to be interrupted")


class Decision(BaseModel):
    """The agent's final answer. An empty `alerts` list is a normal, good outcome."""

    model_config = ConfigDict(extra="forbid")

    alerts: list[Alert]
    reasoning: str = Field(description="Two sentences on what was picked and what was left out")
