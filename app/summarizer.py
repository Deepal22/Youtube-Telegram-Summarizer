from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Literal, Tuple

from .config import LANG_CONFIG
from .llm_client import LLMClient
from .transcript_service import TranscriptResult, TranscriptChunk, format_timestamp


WORD_RE = re.compile(r"\w+", re.UNICODE)
SummaryMode = Literal["standard", "deepdive", "actionpoints"]


@dataclass
class QAContext:
    chunks: List[TranscriptChunk]
    question: str
    target_language_name: str


def _tokenize(text: str) -> List[str]:
    return [w.lower() for w in WORD_RE.findall(text)]


def rank_chunks_for_question(
    chunks: List[TranscriptChunk], question: str, top_k: int = 6
) -> List[TranscriptChunk]:
    """
    Very lightweight lexical relevance ranking:
    - tokenizes question and chunks
    - scores by overlap size normalized by question length
    """
    q_tokens = set(_tokenize(question))
    if not q_tokens:
        return chunks[:top_k]

    scored: List[Tuple[float, TranscriptChunk]] = []
    for ch in chunks:
        t_tokens = set(_tokenize(ch.text))
        overlap = q_tokens & t_tokens
        score = len(overlap) / (len(q_tokens) + 1)
        # Small boost for earlier chunks
        score *= 1.0 / (1.0 + 0.05 * ch.index)
        scored.append((score, ch))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_chunks = [ch for score, ch in scored if score > 0][:top_k]

    # If everything scored zero (no lexical overlap), just fall back to earliest chunks
    if not top_chunks:
        return chunks[: min(top_k, len(chunks))]
    return top_chunks


def build_summary(
    llm: LLMClient,
    transcript: TranscriptResult,
    target_language_code: str,
    target_language_name: str,
    max_chunks: int = 10,
    mode: SummaryMode = "standard",
) -> str:
    """
    Generate a structured summary:
    - title
    - 5 key points
    - important timestamps
    - core takeaway
    """
    title = transcript.title or f"YouTube Video ({transcript.video_id})"
    selected_chunks = transcript.chunks[: max_chunks or len(transcript.chunks)]

    combined_snippets = []
    for ch in selected_chunks:
        ts = format_timestamp(ch.start)
        combined_snippets.append(f"[{ts}] {ch.text}")

    language_note = (
        f"The user wants the summary in {target_language_name}. "
        f"If the transcript language differs, translate as needed."
    )

    system_msg = (
        "You are a YouTube research assistant. "
        "You will receive transcript snippets of a single YouTube video, each with a timestamp. "
        "Your task is to create a structured, business-friendly summary. "
        "Always be concise but meaningful. Do not invent content that is not present in the transcript."
    )

    if mode == "deepdive":
        structure = f"""
Produce a deeper, section-by-section breakdown in {target_language_name} with this structure:

1. First line: "🎥 <Video Title>" translated if appropriate.
2. Section "🧩 Sections" — 4 to 8 bullet points. Each bullet MUST start with a timestamp like "03:15 — ...".
3. Section "📌 Key Points" — 5 bullets (exactly 5).
4. Section "🧠 Core Takeaway" — 1–3 sentences.
"""
    elif mode == "actionpoints":
        structure = f"""
Produce an action-oriented output in {target_language_name} with this structure:

1. First line: "🎥 <Video Title>" translated if appropriate.
2. Section "✅ Action Points" — 5 to 10 bullets. Each bullet should be a concrete, doable action.
3. Section "⏱ Where it appears" — 3 to 6 bullets with timestamps like "12:40 — ...".
4. Section "🧠 Core Takeaway" — 1–3 sentences.
"""
    else:
        structure = f"""
Using ONLY the transcript snippets below, produce a summary in {target_language_name} with the following structure:

1. First line: "🎥 <Video Title>" translated if appropriate.
2. Section "📌 5 Key Points" — bullet list of exactly 5 bullets.
3. Section "⏱ Important Timestamps" — bullet list referencing key timestamps like 00:00, 03:15 etc. Use the timestamps from the snippets when relevant.
4. Section "🧠 Core Takeaway" — 1–3 sentences summarizing the main insight.
"""

    user_prompt = f"""
Video title: {title}
Transcript language code: {transcript.language}
Transcript may be translated: {transcript.is_translated}

{language_note}

{structure}

Guidelines:
- Use clear, simple language suitable for busy professionals.
- Keep bullets focused and non-redundant.
- Never hallucinate details that are not supported by the transcript.
- Keep timestamps numeric (MM:SS or H:MM:SS) so they work across languages.

Transcript snippets:
{chr(10).join(combined_snippets)}
"""

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_prompt},
    ]
    return llm.chat(messages, temperature=0.25)


def answer_question(
    llm: LLMClient,
    transcript: TranscriptResult,
    question: str,
    target_language_code: str,
    target_language_name: str,
    max_context_chunks: int = 6,
) -> str:
    """
    Answer a follow-up question grounded in the transcript.
    If the answer cannot be found, the model must respond:
    "This topic is not covered in the video."
    """
    if not transcript.chunks:
        return "Transcript is not available for this video, so I cannot answer questions about it."

    ranked = rank_chunks_for_question(transcript.chunks, question, top_k=max_context_chunks)

    context_lines = []
    for ch in ranked:
        ts = format_timestamp(ch.start)
        context_lines.append(f"[{ts}] {ch.text}")

    system_msg = (
        "You are a strict, grounded Q&A assistant for a single YouTube video transcript. "
        "You must answer ONLY using the supplied transcript excerpts. "
        "If the transcript does not contain enough information to answer, you MUST reply exactly with:\n"
        "This topic is not covered in the video.\n"
        "Do NOT guess or hallucinate. Be concise and business-friendly."
    )

    user_prompt = f"""
The user asked a question about the video. Answer in {target_language_name}.

Question:
{question}

Transcript excerpts (with timestamps):
{chr(10).join(context_lines)}

Rules:
- If you can answer from these excerpts, respond directly in {target_language_name}.
- If you cannot confidently answer from these excerpts, respond EXACTLY with:
  This topic is not covered in the video.
"""

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_prompt},
    ]
    # Low temperature to keep answers deterministic and grounded
    answer = llm.chat(messages, temperature=0.0)

    # Normalize accidental variations if the model drifts
    normalized = answer.strip().lower()
    canonical = "this topic is not covered in the video."
    if canonical in normalized:
        return "This topic is not covered in the video."
    return answer


def detect_language_request(text: str) -> str | None:
    """
    Naive detection of explicit language requests like:
    - 'summarize in hindi'
    - 'explain in kannada'
    Returns a normalized language name if recognized, else None.
    """
    lowered = text.lower()
    if "summarize in" in lowered or "explain in" in lowered or "summary in" in lowered:
        for name in LANG_CONFIG.supported_names.keys():
            if name in lowered:
                return name
    return None


def normalize_language_name(name: str | None) -> Tuple[str, str]:
    """
    Map a possibly-alias language name to `(code, display_name)`.
    Falls back to default language if not recognized.
    """
    if not name:
        return LANG_CONFIG.default_code, LANG_CONFIG.default_name

    normalized = name.strip().lower()
    mapping = LANG_CONFIG.supported_names
    if normalized in mapping:
        return mapping[normalized]
    return LANG_CONFIG.default_code, LANG_CONFIG.default_name


