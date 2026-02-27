from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Dict, Optional

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .config import get_telegram_token, LANG_CONFIG
from .llm_client import LLMClient
from .summarizer import (
    build_summary,
    answer_question,
    detect_language_request,
    normalize_language_name,
)
from .transcript_service import fetch_transcript, TranscriptResult, TranscriptError


@dataclass
class ChatSession:
    video_id: str
    transcript: TranscriptResult
    language_code: str
    language_name: str


SESSIONS: Dict[int, ChatSession] = {}
LLM = LLMClient()


def _has_youtube_url(text: str) -> bool:
    lowered = text.lower()
    return "youtube.com/" in lowered or "youtu.be/" in lowered


async def _reply_long(update: Update, text: str) -> None:
    """
    Telegram hard-limits message length (4096 chars). Split safely on boundaries.
    """
    if not update.message:
        return
    chunk_size = 3800
    remaining = (text or "").strip()
    if not remaining:
        return

    while remaining:
        if len(remaining) <= chunk_size:
            await update.message.reply_text(remaining)
            return

        cut = remaining.rfind("\n", 0, chunk_size)
        if cut < 500:  # fallback: no good newline boundary
            cut = chunk_size
        part = remaining[:cut].rstrip()
        await update.message.reply_text(part)
        remaining = remaining[cut:].lstrip()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _reply_long(
        update,
        "Send me a YouTube video link, and I will summarize it with key points, timestamps, and a core takeaway.\n\n"
        "After the summary, you can ask follow-up questions like:\n"
        "- What did they say about pricing?\n"
        "- Summarize in Hindi\n\n"
        "Commands:\n"
        "- /summary — regenerate summary for last video\n"
        "- /deepdive — section-by-section breakdown\n"
        "- /actionpoints — actionable insights only",
    )


async def summary_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is None or chat_id not in SESSIONS:
        await _reply_long(update, "Please send me a YouTube video link first.")
        return
    session = SESSIONS[chat_id]
    text = await asyncio.to_thread(
        build_summary, LLM, session.transcript, session.language_code, session.language_name
    )
    await _reply_long(update, text)


async def deepdive_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is None or chat_id not in SESSIONS:
        await _reply_long(update, "Please send me a YouTube video link first.")
        return
    session = SESSIONS[chat_id]
    text = await asyncio.to_thread(
        build_summary,
        LLM,
        session.transcript,
        session.language_code,
        session.language_name,
        14,
        "deepdive",
    )
    await _reply_long(update, text)


async def actionpoints_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id is None or chat_id not in SESSIONS:
        await _reply_long(update, "Please send me a YouTube video link first.")
        return
    session = SESSIONS[chat_id]
    text = await asyncio.to_thread(
        build_summary,
        LLM,
        session.transcript,
        session.language_code,
        session.language_name,
        14,
        "actionpoints",
    )
    await _reply_long(update, text)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    chat_id = update.message.chat_id
    text = update.message.text.strip()

    # 1. New YouTube link → fetch transcript + summary
    if _has_youtube_url(text):
        await handle_new_video(update, context, text)
        return

    # 2. Language change request (e.g., "Summarize in Hindi")
    lang_name = detect_language_request(text)
    if lang_name:
        code, display_name = normalize_language_name(lang_name)
        session = SESSIONS.get(chat_id)
        if not session:
            await _reply_long(
                update,
                "Please send me a YouTube video link first, then I can summarize it in your preferred language."
            )
            return

        session.language_code = code
        session.language_name = display_name

        await _reply_long(update, f"Language set to {display_name}. Regenerating summary for the last video...")

        summary_text = await asyncio.to_thread(
            build_summary,
            LLM,
            session.transcript,
            session.language_code,
            session.language_name,
        )
        await _reply_long(update, summary_text)
        return

    # 3. Follow-up question → Q&A
    session = SESSIONS.get(chat_id)
    if not session:
        await _reply_long(update, "I don't have a video context yet. Please send me a YouTube video link to start.")
        return

    await _reply_long(update, "Let me check the video and answer your question...")

    answer = await asyncio.to_thread(
        answer_question,
        LLM,
        session.transcript,
        text,
        session.language_code,
        session.language_name,
    )
    await _reply_long(update, answer)


async def handle_new_video(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str) -> None:
    chat_id = update.message.chat_id
    await _reply_long(update, "Fetching transcript and generating summary. This may take a few moments...")

    try:
        transcript = await asyncio.to_thread(
            fetch_transcript,
            url,
            [LANG_CONFIG.default_code, LANG_CONFIG.secondary_code],
        )
    except TranscriptError as te:
        await _reply_long(update, str(te))
        return
    except Exception as exc:
        await _reply_long(update, f"Unexpected error while fetching transcript: {exc}")
        return

    # Initialize session with default language (English)
    code = LANG_CONFIG.default_code
    name = LANG_CONFIG.default_name
    SESSIONS[chat_id] = ChatSession(
        video_id=transcript.video_id,
        transcript=transcript,
        language_code=code,
        language_name=name,
    )

    summary = await asyncio.to_thread(
        build_summary,
        LLM,
        transcript,
        code,
        name,
    )
    await _reply_long(update, summary)


def main() -> None:
    token = get_telegram_token()
    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("summary", summary_cmd))
    app.add_handler(CommandHandler("deepdive", deepdive_cmd))
    app.add_handler(CommandHandler("actionpoints", actionpoints_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    app.run_polling()


if __name__ == "__main__":
    main()

