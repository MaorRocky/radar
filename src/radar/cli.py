import asyncio
import json
import logging
import signal
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import typer

from radar.agent import build_agent
from radar.config import Interests, Settings
from radar.cycle import Radar
from radar.observability import Observability
from radar.sources import collect
from radar.store import Store
from radar.telegram import Telegram

app = typer.Typer(help="Radar: a proactive research agent.", no_args_is_help=True)
log = logging.getLogger("radar")


@app.callback()
def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(
        logging.WARNING
    )  # it logs URLs, and Telegram's hold the token


@asynccontextmanager
async def open_radar() -> AsyncIterator[Radar]:
    settings = Settings()
    if not settings.openrouter_api_key:
        raise typer.BadParameter("OPENROUTER_API_KEY is not set. Copy .env.example to .env first.")
    interests = Interests.load(settings.interests_path)
    store, telegram = Store(settings.db_path), Telegram.from_settings(settings)
    obs = Observability.from_settings(settings)
    try:
        yield Radar(settings, interests, store, build_agent(settings), telegram, obs)
    finally:
        obs.shutdown()
        if telegram:
            await telegram.aclose()
        store.close()


@app.command()
def fetch() -> None:
    """Show what the sources return right now. Needs no API keys."""

    async def run() -> None:
        settings = Settings()
        items, failed = await collect(settings, Interests.load(settings.interests_path))
        for item in items:
            print(f"{item.published:%m-%d %H:%M}  {item.source:<15} {item.title[:90]}")
        print(f"\n{len(items)} items. Failed sources: {', '.join(failed) or 'none'}")

    asyncio.run(run())


@app.command()
def once() -> None:
    """Run a single cycle and print the result."""

    async def run() -> None:
        async with open_radar() as radar:
            print(json.dumps(await radar.run_cycle(), indent=2, ensure_ascii=False))

    asyncio.run(run())


@app.command()
def serve() -> None:
    """Run forever: a cycle every INTERVAL_MINUTES, plus the feedback buttons."""

    async def cycles(radar: Radar) -> None:
        while True:
            try:
                await radar.run_cycle()
            except Exception:
                log.exception("cycle failed; its items will be retried next time")
            await asyncio.sleep(radar.settings.interval_minutes * 60)

    async def run() -> None:
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        async with open_radar() as radar:
            tasks = [asyncio.create_task(cycles(radar))]
            if radar.telegram:
                listener = radar.telegram.listen(radar.store, radar.obs.record_feedback)
                tasks.append(asyncio.create_task(listener))
            await stop.wait()
            log.info("shutting down")
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(run())


@app.command()
def stats() -> None:
    """Show local totals, including how many rated alerts were useful."""
    store = Store(Settings().db_path)
    totals = store.stats()
    store.close()
    rated = totals["useful"] + totals["not_useful"]
    precision = f"{totals['useful'] / rated:.0%}" if rated else "no ratings yet"
    print(json.dumps({**totals, "precision": precision}, indent=2))
