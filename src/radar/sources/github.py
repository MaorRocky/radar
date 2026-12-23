import asyncio

import httpx
from pydantic import SecretStr

from radar.config import Interests
from radar.models import Item


async def fetch(
    client: httpx.AsyncClient, interests: Interests, token: SecretStr | None
) -> list[Item]:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token.get_secret_value()}"

    async def releases(repo: str) -> list[Item]:
        response = await client.get(
            f"https://api.github.com/repos/{repo}/releases",
            params={"per_page": 5},
            headers=headers,
        )
        response.raise_for_status()
        return [
            Item(
                id=f"gh:{repo}:{release['id']}",
                source="GitHub release",
                title=f"{repo} {release['tag_name']}",
                url=release["html_url"],
                published=release["published_at"],
                snippet=(release.get("body") or "")[:600],
            )
            for release in response.json()
            if not release["draft"]
        ]

    batches = await asyncio.gather(*(releases(repo) for repo in interests.github_repos))
    return sorted((i for batch in batches for i in batch), key=lambda i: i.published, reverse=True)
