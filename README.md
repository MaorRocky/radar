# Radar

A proactive research agent. It watches Hacker News, arXiv and GitHub releases, investigates what
looks promising, and messages you on Telegram only when something is worth interrupting you for.
Your 👍/👎 on each alert shapes what it sends next.

Built with [Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview), GPT-6 Luna through
[OpenRouter](https://openrouter.ai) and [Langfuse](https://langfuse.com/docs).

## How a cycle works

```
every hour
  collect ──> drop already seen ──> deep agent ──> limits ──> Telegram
  (no LLM)    (nothing new? stop)    │              (code)       │ 👍/👎
                                     ├─ plans with write_todos   │
                                     └─ investigator sub-agents  │
                                        read the sources         │
        Langfuse: one trace per cycle, with scores <─────────────┘
```

The model proposes alerts, but code enforces the score threshold, the daily alert limit and the
daily token limit.

## Run it

Needs [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run radar fetch      # see what the sources return, no keys needed
cp .env.example .env    # then add your keys
uv run radar once       # one cycle
uv run radar serve      # run forever
uv run radar stats      # local totals and precision
```

Edit `interests.toml` first: it decides what Radar looks for.

**Models:** set `MODEL`, `INVESTIGATOR_MODEL` and `FALLBACK_MODEL` in `.env` to any
[OpenRouter model](https://openrouter.ai/models) that supports tools and structured outputs.

**Telegram:** create a bot with [@BotFather](https://t.me/BotFather) and send it any message. Then
open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `message.chat.id` into
`TELEGRAM_CHAT_ID`. Without Telegram, alerts print to the terminal.

## Metrics in Langfuse

Each cycle is one trace holding every model call, tool call and sub-agent, with tokens and
latency. These scores are attached to it, ready to chart on a dashboard:

| Score | Meaning |
|---|---|
| `user_feedback` | Your 👍/👎. Its average is the agent's precision, the number to improve |
| `interrupted` | Whether the cycle messaged you |
| `candidates`, `alerts` | Items reviewed and alerts accepted |
| `cost_usd` | What OpenRouter charged for the cycle |
| `tokens`, `duration_s` | Usage and run time |
| `cycle_ok`, `failed_sources` | Reliability |

Traces contain your interests and the pages the agent read. For spending, trust `cost_usd`:
Langfuse's own cost column may be empty for OpenRouter model names.

## Deploy

```bash
docker compose up -d --build
```

Any host that runs one container with a persistent volume at `/app/data` works. Run a **single
instance**: it uses SQLite, and Telegram allows only one listener per bot. Set the keys as secrets
on the host.

## Code map

| File | Role |
|---|---|
| `agent.py` | Prompts, sub-agent and call limits. Start here |
| `cycle.py` | The proactive loop: collect, decide, queue, deliver, measure |
| `sources/` | One small module per source |
| `web.py` | The `read_page` tool, which blocks private addresses |
| `observability.py` | Langfuse traces and scores |
| `telegram.py`, `store.py` | Delivery with feedback buttons, and SQLite storage |

```bash
uv run pytest && uv run ruff check .
```

## Security

The agent reads pages written by strangers, so its powers are small: it can read public pages and
use an in-memory scratch filesystem. It has no shell, no access to your disk, and can't choose the
link in an alert.
