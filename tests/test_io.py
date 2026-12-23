import httpx
import pytest
import respx

from radar.sources import collect
from radar.telegram import Telegram, TelegramError, format_alert
from radar.web import BlockedURL, check_public, read_page

ARXIV = """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
<id>http://arxiv.org/abs/2612.00001v2</id><title>Agents\n that work</title>
<published>2099-01-01T00:00:00Z</published><summary>Text</summary></entry></feed>"""


@respx.mock
async def test_collect_survives_a_broken_source(settings, interests):
    interests.arxiv_query = "cat:cs.AI"
    respx.get(host="hn.algolia.com").respond(500)
    respx.get(host="export.arxiv.org").respond(text=ARXIV)
    respx.get(host="api.github.com").respond(
        json=[
            {
                "id": 7,
                "tag_name": "v1",
                "html_url": "https://github.com/a/b/releases/v1",
                "published_at": date,
                "body": None,
                "draft": False,
            }
            for date in ("2099-01-01T00:00:00Z", "2001-01-01T00:00:00Z")
        ]
    )
    items, failed = await collect(settings, interests)
    assert failed == ["hackernews"]
    assert {(i.id, i.title) for i in items} == {
        ("arxiv:2612.00001", "Agents that work"),
        ("gh:a/b:7", "a/b v1"),
    }
    assert len(items) == 2  # the 2001 release is too old


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/",
        "http://[::1]/",
        "file:///etc/passwd",
    ],
)
async def test_private_addresses_are_blocked(url):
    with pytest.raises(BlockedURL):
        await check_public(httpx.URL(url))


@respx.mock
async def test_redirect_to_private_address_is_blocked():
    respx.get("http://93.184.215.14/").respond(302, headers={"location": "http://127.0.0.1/admin"})
    inside = respx.get("http://127.0.0.1/admin").respond(text="secret")
    assert "not public" in await read_page.ainvoke({"url": "http://93.184.215.14/"})
    assert not inside.called


@pytest.fixture
def saved_alert(store, make_item, make_alert):
    store.commit_cycle([make_item()], [(make_alert(headline="A <b> & c"), make_item())], "t" * 32)
    return store.recent_alerts()[0]


def test_alert_text_is_escaped(saved_alert):
    assert "<b>A &lt;b&gt; &amp; c</b>" in format_alert(saved_alert)


@respx.mock
async def test_feedback_only_counts_from_the_owner(store, saved_alert):
    def press(update_id, chat_id, value):
        return {
            "update_id": update_id,
            "callback_query": {
                "id": "q",
                "data": f"fb:{saved_alert['id']}:{value}",
                "message": {"chat": {"id": chat_id}},
            },
        }

    respx.post(url__regex=r".*/getUpdates").respond(
        json={"ok": True, "result": [press(1, 42, 1), press(2, 666, 0)]}
    )
    respx.post(url__regex=r".*/answerCallbackQuery").respond(json={"ok": True, "result": True})
    seen = []
    telegram = Telegram("token", 42)
    await telegram.poll_feedback(store, seen.append)
    await telegram.aclose()
    assert [row["feedback"] for row in seen] == [1]
    assert store.get("telegram_offset") == "3"
    assert store.stats()["useful"] == 1


@respx.mock
async def test_telegram_errors_never_show_the_token(saved_alert):
    respx.post(url__regex=r".*/sendMessage").mock(side_effect=httpx.ConnectError("bot-secret"))
    telegram = Telegram("bot-secret", 42)
    with pytest.raises(TelegramError) as error:
        await telegram.send_alert(saved_alert)
    await telegram.aclose()
    assert "bot-secret" not in str(error.value)
