import re

import feedparser
import httpx

from radar.config import Interests
from radar.models import Item

URL = "https://export.arxiv.org/api/query"


def _clean(text: str) -> str:
    return " ".join(text.split())


async def fetch(client: httpx.AsyncClient, interests: Interests) -> list[Item]:
    if not interests.arxiv_query:
        return []
    response = await client.get(
        URL,
        params={
            "search_query": interests.arxiv_query,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
            "max_results": 40,
        },
    )
    response.raise_for_status()
    return [
        Item(
            # Drop the version suffix, so a revised paper is not a new item.
            id="arxiv:" + re.sub(r"v\d+$", "", entry.id.rsplit("/abs/", 1)[-1]),
            source="arXiv",
            title=_clean(entry.title),
            url=entry.id.replace("http://", "https://"),
            published=entry.published,
            snippet=_clean(entry.summary)[:600],
        )
        for entry in feedparser.parse(response.content).entries
    ]
