# YouTube Telegram Summarizer & Q&A Bot (OpenClaw)

## Overview

This project implements a **Telegram bot powered by OpenClaw** that:

- **Accepts a YouTube URL**
- **Fetches the video transcript** (via `youtube-transcript-api`)
- **Generates a structured summary** with:
  - 5 key points
  - Important timestamps
  - Core takeaway
- **Supports follow-up Q&A** grounded strictly in the transcript
- **Responds in multiple languages**:
  - English (default)
  - One additional Indian language (default: Hindi, configurable)

The bot is designed as a **personal AI research assistant for YouTube** videos and is intended to run **against an OpenClaw Gateway** via its OpenAI-compatible HTTP endpoint.

---

## High-Level Architecture

- **Telegram**:
  - User interacts with a Telegram bot (created via BotFather).
  - For production, you are expected to connect Telegram to OpenClaw's Gateway channel; for local testing you can also run `bot.py` directly.

- **OpenClaw Gateway**:
  - Runs locally (`openclaw gateway`) and exposes:
    - **Telegram channel integration** (via `channels.telegram` config), and/or
    - **OpenAI Chat Completions–compatible endpoint** used by this repo.
  - Executes the main agent configured with this project's **YouTube summarizer skill**.

- **This repository** (Python service + skill folder):
  - `app/transcript_service.py`:
    - Fetches YouTube transcripts via `youtube-transcript-api`.
    - Handles invalid URLs, missing transcripts, non-English transcripts, and long videos.
  - `app/llm_client.py`:
    - Wraps calls to the **OpenClaw Chat Completions endpoint** (OpenAI-compatible).
    - Encodes the target agent via the `model` or header as recommended by OpenClaw.
  - `app/summarizer.py`:
    - Builds structured summaries (5 key points, timestamps, core insight).
    - Implements Q&A on top of chunked transcript context.
    - Adds simple retrieval to minimize hallucinations.
  - `app/bot.py`:
    - Implements a Telegram bot using `python-telegram-bot`.
    - Manages per-chat session state:
      - Last video transcript + chunks
      - Last language preference
    - Routes:
      - "YouTube URL" → summary
      - "Question" → transcript-grounded Q&A
      - "Summarize in \<language\>" → language change + re-summary.
  - `skills/youtube-telegram-summarizer/SKILL.md`:
    - OpenClaw **skill definition** that teaches the main agent how to:
      - Interpret YouTube links and questions.
      - Use this repo’s Python tools (via Exec) to fetch transcripts and answer questions.
    - Designed to be dropped into `~/.openclaw/skills` or a workspace `./skills` directory.

---

## Setup

### 1. Prerequisites

- **Python** 3.10+ (tested with 3.10/3.11)
- **Node.js 22+** (required by OpenClaw)
- A **Telegram account**
- An **LLM provider key** configured in OpenClaw (e.g., OpenAI, Anthropic, or via OpenRouter)

### 2. Install OpenClaw Locally

Follow the official docs (`https://docs.openclaw.ai/install/node.md`) or the summarized steps:

```bash
npm install -g openclaw@latest

# Run the onboarding wizard to configure models and basic settings
openclaw onboard --install-daemon
```

This will walk you through:

- Selecting a model provider
- Supplying API keys
- Creating a default agent

### 3. Create Telegram Bot via BotFather

In the Telegram app:

1. Search for `@BotFather`.
2. Run `/newbot` and follow the prompts.
3. Copy the **bot token** (format: `123456789:ABC-DEF...`).

You will need this token in your OpenClaw config.

### 4. Connect Telegram to OpenClaw

Update your `~/.openclaw/openclaw.json` (or use the onboarding wizard options) to enable the Telegram channel. A minimal example:

```json5
{
  "channels": {
    "telegram": {
      "enabled": true,
      "botToken": "YOUR_TELEGRAM_BOT_TOKEN",
      "dmPolicy": "pairing",
      "groups": {
        "*": { "requireMention": true }
      }
    }
  }
}
```

Then start the gateway and approve the first DM pairing:

```bash
openclaw gateway
openclaw pairing list telegram
openclaw pairing approve telegram <CODE_FROM_LOGS>
```

Now, DMs to your Telegram bot are routed into your OpenClaw agent.

### 5. Wire This Skill into OpenClaw

1. Copy the `skills/youtube-telegram-summarizer` folder from this repo into one of:
   - `./skills` of your OpenClaw workspace, or
   - `~/.openclaw/skills`
2. Ensure the skill is enabled in config if needed (see `skills.entries` docs).

The `SKILL.md` is written so the agent:

- Recognizes YouTube links.
- Knows to use this repository’s Python tools via the Exec/system tools (`system.run`) when available.
- Produces Telegram-friendly formatted answers.

> **Note**: You can run the Python Telegram bot (`app/bot.py`) directly as an alternative integration path; it also uses OpenClaw’s OpenAI-compatible HTTP endpoint for all LLM calls. This is useful for local testing before wiring the skill.

---

## Running the Python Bot (Local Testing)

### 1. Create and activate a virtual environment

```bash
cd youtube-telegram-summarizer
python -m venv .venv
.venv\Scripts\activate  # Windows
# or
source .venv/bin/activate  # macOS/Linux
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Environment variables

Create a `.env` file in the project root:

```bash
TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here

# OpenClaw gateway (OpenAI-compatible endpoint)
OPENAI_API_KEY=your_openclaw_gateway_token
OPENAI_BASE_URL=http://127.0.0.1:18789/v1
OPENCLAW_AGENT_ID=main  # or your agent id, used in headers or model field

# Optional: default target language for second language support
SECONDARY_LANG_CODE=hi        # ISO 639‑1 code, e.g. hi, kn, ta, te, mr
SECONDARY_LANG_NAME=Hindi     # Human-readable name
```

> **Important**: Make sure your OpenClaw gateway has `gateway.http.endpoints.chatCompletions.enabled` set to `true` (see `docs.openclaw.ai/gateway/openai-http-api.md`).

### 4. Run the bot

```bash
python -m app.bot
```

Send a YouTube link to your bot in Telegram. You should see:

- Title
- 5 key points
- Important timestamps
- Core takeaway

You can then ask follow-up questions like:

- `What did he say about pricing?`
- `Summarize in Hindi`

---

## Core Behaviors

### 1. Transcript Retrieval

- Uses `youtube-transcript-api` to fetch transcripts.
- Handles:
  - **Invalid YouTube URLs**: returns a friendly error.
  - **No transcript available**: explicit message to user.
  - **Non-English transcripts**:
    - Tries English if available (translated transcript).
    - Falls back to original language if no English transcript is present.
  - **Very long videos**:
    - Splits transcript into manageable chunks (by character count and timestamps).

### 2. Summary Generation

- Builds a structured response:
  - **🎥 Video Title**
  - **📌 5 Key Points** (bullet list)
  - **⏱ Important Timestamps** (start times for each key segment)
  - **🧠 Core Takeaway** (1–3 sentences)
- Ensures the summary is:
  - Concise but meaningful
  - Telegram-friendly (no giant walls of text)
  - Optionally localized into the requested language (e.g., Hindi).

### 3. Q&A Flow

- After a summary is generated, the bot stores:
  - Transcript chunks
  - Lightweight metadata (timestamps, indices)
  - Last used language
- For each user question:
  - Scores transcript chunks for relevance to the query (simple lexical similarity).
  - Sends only the top chunks + the question to the LLM.
  - Asks the LLM to:
    - Answer **only** if supported by the transcript.
    - Otherwise respond with:  
      `This topic is not covered in the video.`
- This keeps answers grounded and minimizes hallucinations.

### 4. Multi-Language Support

- **Default**: English
- **Secondary language** (configurable, default: Hindi):
  - Users can say:
    - `Summarize in Hindi`
    - `Explain in Hindi`
  - The bot:
    - Switches language preference for that chat.
    - Regenerates the summary and Q&A answers in the requested language.
- The LLM prompt enforces:
  - Summary + Q&A content in the chosen language.
  - Timestamps kept in numeric form (shared across languages).

---

## Design & Architecture Decisions

### Transcript Storage & Context Management

- **Per-chat in-memory store**:
  - `chat_id` → latest:
    - `video_id`
    - transcript chunks
    - language preference
  - Simple and efficient for a single-process bot.
- **Chunking**:
  - Breaks transcript into chunks by:
    - maximum characters per chunk
    - aligned with YouTube transcript timestamps
  - Chunk metadata includes:
    - start time (seconds)
    - running index
  - This makes both summarization and Q&A **token-efficient**.

### Q&A Accuracy vs. Complexity

- Chosen approach:
  - **Lightweight lexical similarity** (shared words between question and chunk).
  - Top-K (e.g., 4–6) chunks passed to LLM as context.
- Trade-offs:
  - **Pros**:
    - No external vector DB.
    - No embedding model dependencies.
    - Simple and transparent.
  - **Cons**:
    - Less precise than full embedding-based RAG.
    - Can miss subtle semantic matches.

For a production system, you can easily swap in:

- A proper embedding model (OpenAI, local, etc.).
- Persistent vector storage (e.g., Chroma, Qdrant, PGVector).

### Language Handling

- Approach:
  - system/user prompts always specify the **target language** explicitly.
  - Bot keeps a per-chat language preference in memory.
- Trade-offs:
  - Avoids external translation API.
  - Leverages the LLM’s multilingual capabilities directly.

---

## Error Handling & Edge Cases

- **Invalid YouTube URL**:
  - URL is validated; if it is not a recognized YouTube pattern, the user gets a clear error message.
- **No Transcript Available**:
  - The bot informs the user that no transcript is available and cannot proceed.
- **Non-English Transcript**:
  - Tries to fetch an English version (translated) when possible.
  - Otherwise uses the original language as context but still answers in the requested output language.
- **Very Long Video**:
  - Transcript is chunked to avoid context window overflow.
  - Summaries are built from chunks; Q&A uses only the most relevant subset.
- **Rate Limiting / LLM Errors**:
  - LLM client catches HTTP errors and responds with a friendly “temporarily unavailable” style message.

---

## Commands & Suggested Extensions

The bot can be easily extended with Telegram commands such as:

- `/summary` – regenerate the summary for the last video.
- `/deepdive` – produce a more detailed, section-by-section breakdown.
- `/actionpoints` – output only actionable insights or next steps.

These can be wired to call additional summarization modes in `app/summarizer.py`.

---

## Development Notes

- **Code organization**:
  - `app/` module split by responsibilities: config, transcripts, LLM client, summarization, Telegram bot.
  - `skills/` holds the OpenClaw skill definition in a standard AgentSkills-compatible format.
- **Testing**:
  - You can unit-test:
    - Transcript parsing and chunking
    - Scoring of chunks for Q&A
    - Prompt building (without calling the LLM)
- **Screenshots & Demo Video**:
  - Add screenshots of:
    - A summary response for a long video
    - A Q&A follow-up in English
    - A summary or Q&A in Hindi (or your chosen Indian language)
  - Record a 3–5 minute demo showing:
    - Telegram link → summary flow
    - Follow-up Q&A
    - Switching language (“Summarize in Hindi”)

---

## License

MIT (or your preferred license) – feel free to adapt this project to your own use case.

