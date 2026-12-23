"""Collect new items. Plain code, no LLM: an empty cycle costs nothing."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from itertools import chain, zip_longest

import httpx

from radar.config import Interests, Settings
from radar.models import Item
from radar.sources import arxiv, github, hackernews

log = logging.getLogger(__name__)
USER_AGENT = "radar-agent/0.1"


async def collect(settings: Settings, interests: Interests) -> tuple[list[Item], list[str]]:
    """Return recent items, interleaved by source, and the names of sources that failed."""
    since = datetime.now(UTC) - timedelta(days=interests.max_age_days)
    async with httpx.AsyncClient(
        timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        jobs = {
            "hackernews": hackernews.fetch(client, interests, since),
            "arxiv": arxiv.fetch(client, interests),
            "github": github.fetch(client, interests, settings.github_token),
        }
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)

    failed, batches = [], []
    for name, result in zip(jobs, results, strict=True):
        if isinstance(result, BaseException):
            log.warning("source %s failed: %r", name, result)
            failed.append(name)
        else:
            batches.append([item for item in result if item.published >= since])

    # Interleaving stops a noisy source from filling the candidate limit alone.
    mixed = [item for item in chain.from_iterable(zip_longest(*batches)) if item]
    return mixed, failed
