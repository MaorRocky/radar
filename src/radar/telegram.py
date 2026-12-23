"""Deliver alerts to Telegram, and turn the 👍/👎 buttons into feedback."""

import asyncio
import html
import logging
import sqlite3
from collections.abc import Callable

import httpx

from radar.config import Settings
from radar.store import Store

log = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    """Never contains the request URL, because that URL holds the bot token."""


def format_alert(alert: sqlite3.Row) -> str:
    def esc(key: str) -> str:
        return html.escape(str(alert[key]))

    return (
        f"<b>{esc('headline')}</b>\n\n{esc('summary')}\n\n"
        f"<i>Why you: {esc('why_it_matters')}</i>\n\n"
        f'<a href="{esc("url")}">{esc("source")}</a> · score {alert["score"]}'
    )


class Telegram:
    def __init__(self, token: str, chat_id: int) -> None:
        self.chat_id = chat_id
        self._base = f"https://api.telegram.org/bot{token}/"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(15, read=60))

    @classmethod
    def from_settings(cls, settings: Settings) -> "Telegram | None":
        if settings.telegram_bot_token and settings.telegram_chat_id:
            return cls(settings.telegram_bot_token.get_secret_value(), settings.telegram_chat_id)
        return None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, **payload):
        try:
            response = await self._client.post(self._base + method, json=payload)
            data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise TelegramError(f"{method}: {type(error).__name__}") from None
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description')}")
        return data["result"]

    async def send_alert(self, alert: sqlite3.Row) -> None:
        buttons = [
            {"text": "👍 Useful", "callback_data": f"fb:{alert['id']}:1"},
            {"text": "👎 Not useful", "callback_data": f"fb:{alert['id']}:0"},
        ]
        await self._call(
            "sendMessage",
            chat_id=self.chat_id,
            text=format_alert(alert),
            parse_mode="HTML",
            reply_markup={"inline_keyboard": [buttons]},
        )

    async def poll_feedback(
        self, store: Store, on_feedback: Callable[[sqlite3.Row], None], wait: int = 50
    ) -> None:
        """Handle one batch of button presses, waiting up to `wait` seconds for one."""
        updates = await self._call(
            "getUpdates",
            offset=int(store.get("telegram_offset") or 0),
            timeout=wait,
            allowed_updates=["callback_query"],
        )
        for update in updates:
            store.set("telegram_offset", str(update["update_id"] + 1))
            query = update.get("callback_query") or {}
            chat = ((query.get("message") or {}).get("chat") or {}).get("id")
            parts = (query.get("data") or "").split(":")
            if chat != self.chat_id or len(parts) != 3 or parts[0] != "fb":
                continue  # not from the owner's chat, or not one of our buttons
            alert = store.set_feedback(int(parts[1]), useful=parts[2] == "1")
            if alert:
                on_feedback(alert)
            await self._call(
                "answerCallbackQuery", callback_query_id=query["id"], text="Thanks, noted."
            )

    async def listen(self, store: Store, on_feedback: Callable[[sqlite3.Row], None]) -> None:
        while True:
            try:
                await self.poll_feedback(store, on_feedback)
            except Exception as error:
                log.warning("feedback polling failed, retrying in 15s: %s", error)
                await asyncio.sleep(15)
