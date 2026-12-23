from datetime import datetime

import httpx

from radar.config import Interests
from radar.models import Item

URL = "https://hn.algolia.com/api/v1/search_by_date"


async def fetch(client: httpx.AsyncClient, interests: Interests, since: datetime) -> list[Item]:
    response = await client.get(
        URL,
        params={
            "tags": "story",
            "numericFilters": (
                f"points>={interests.hn_min_points},created_at_i>{int(since.timestamp())}"
            ),
            "hitsPerPage": 100,
        },
    )
    response.raise_for_status()
    hits = sorted(response.json()["hits"], key=lambda hit: hit["points"], reverse=True)
    return [
        Item(
            id=f"hn:{hit['objectID']}",
            source="Hacker News",
            title=hit["title"],
            url=hit.get("url") or f"https://news.ycombinator.com/item?id={hit['objectID']}",
            published=hit["created_at"],
            snippet=f"{hit['points']} points, {hit.get('num_comments') or 0} comments",
        )
        for hit in hits
    ]
