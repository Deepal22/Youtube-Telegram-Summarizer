from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import httpx
from youtube_transcript_api import (
    YouTubeTranscriptApi,
    TranscriptsDisabled,
    NoTranscriptFound,
    VideoUnavailable,
)


YOUTUBE_ID_REGEX = re.compile(r"^[0-9A-Za-z_-]{11}$")

# very small in-memory cache: video_id -> (preferred_langs_key, max_chars, TranscriptResult)
_TRANSCRIPT_CACHE: Dict[Tuple[str, str, int], "TranscriptResult"] = {}


@dataclass
class TranscriptSegment:
    start: float
    duration: float
    text: str


@dataclass
class TranscriptChunk:
    start: float
    end: float
    text: str
    index: int


@dataclass
class TranscriptResult:
    video_id: str
    title: Optional[str]
    language: str
    is_translated: bool
    segments: List[TranscriptSegment]
    chunks: List[TranscriptChunk]


class TranscriptError(Exception):
    """Domain error for transcript-related failures."""


def extract_video_id(url_or_id: str) -> str:
    """
    Extract a YouTube video ID from a URL or raw ID.
    Raises TranscriptError on failure.
    """
    candidate = (url_or_id or "").strip()
    if not candidate:
        raise TranscriptError("Invalid YouTube URL. Please send a valid YouTube video link.")

    # Raw 11-character ID
    if YOUTUBE_ID_REGEX.fullmatch(candidate):
        return candidate

    # URL parsing (watch?v=, youtu.be/<id>, shorts/<id>, embed/<id>)
    try:
        u = urlparse(candidate)
    except Exception:
        raise TranscriptError("Invalid YouTube URL. Please send a valid YouTube video link.")

    host = (u.netloc or "").lower()
    path = (u.path or "").strip("/")

    # Some users paste without scheme; try again assuming https://
    if not host and ("youtube.com" in candidate.lower() or "youtu.be" in candidate.lower()):
        u = urlparse("https://" + candidate)
        host = (u.netloc or "").lower()
        path = (u.path or "").strip("/")

    if "youtu.be" in host:
        vid = path.split("/")[0] if path else ""
        if YOUTUBE_ID_REGEX.fullmatch(vid):
            return vid

    if "youtube.com" in host or "m.youtube.com" in host:
        qs = parse_qs(u.query or "")
        vid = (qs.get("v") or [""])[0]
        if YOUTUBE_ID_REGEX.fullmatch(vid):
            return vid

        # shorts/<id>, embed/<id>, live/<id>
        for prefix in ("shorts/", "embed/", "live/"):
            if path.startswith(prefix):
                maybe = path[len(prefix) :].split("/")[0]
                if YOUTUBE_ID_REGEX.fullmatch(maybe):
                    return maybe

    # Fallback: regex scan anywhere in string
    m = re.search(r"([0-9A-Za-z_-]{11})", candidate)
    if m and YOUTUBE_ID_REGEX.fullmatch(m.group(1)):
        return m.group(1)

    raise TranscriptError("Invalid YouTube URL. Please send a valid YouTube video link.")


def fetch_video_title(video_url_or_id: str) -> Optional[str]:
    """
    Try to fetch video title via YouTube oEmbed (no API key required).
    Returns None on any error.
    """
    try:
        if "http" not in video_url_or_id:
            url = f"https://www.youtube.com/watch?v={video_url_or_id}"
        else:
            url = video_url_or_id

        oembed_url = "https://www.youtube.com/oembed"
        params = {"url": url, "format": "json"}
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(oembed_url, params=params)
            resp.raise_for_status()
            data = resp.json()
            return data.get("title")
    except Exception:
        return None


def fetch_transcript(
    video_url_or_id: str,
    preferred_languages: Optional[List[str]] = None,
    max_chars_per_chunk: int = 1200,
) -> TranscriptResult:
    """
    Fetch transcript for a YouTube video and chunk it.

    preferred_languages:
        Ordered list of language codes to try first (e.g., ["en", "hi"]).
        If None, defaults to ["en"] and then falls back to any available transcript.
    """
    video_id = extract_video_id(video_url_or_id)

    langs = preferred_languages or ["en"]
    is_translated = False
    language = "unknown"

    cache_key = (video_id, ",".join(langs), int(max_chars_per_chunk))
    cached = _TRANSCRIPT_CACHE.get(cache_key)
    if cached:
        return cached

    try:
        # Use TranscriptList so we can correctly identify language + translation state.
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)

        selected = None
        # Prefer explicit language codes in order
        for lang in langs:
            try:
                selected = transcript_list.find_transcript([lang])
                break
            except NoTranscriptFound:
                continue

        # If not found, fall back to any transcript
        if selected is None:
            selected = next(iter(transcript_list))

        transcript = selected.fetch()
        language = getattr(selected, "language_code", "unknown") or "unknown"
        is_translated = bool(getattr(selected, "is_translated", False))

        segments = [
            TranscriptSegment(
                start=entry["start"],
                duration=entry["duration"],
                text=entry["text"].replace("\n", " ").strip(),
            )
            for entry in transcript
            if entry.get("text", "").strip()
        ]

        chunks = chunk_transcript(segments, max_chars=max_chars_per_chunk)
        title = fetch_video_title(video_url_or_id)

        result = TranscriptResult(
            video_id=video_id,
            title=title,
            language=language,
            is_translated=bool(is_translated),
            segments=segments,
            chunks=chunks,
        )
        _TRANSCRIPT_CACHE[cache_key] = result
        return result
    except VideoUnavailable:
        raise TranscriptError("The video is unavailable. Please check the link.")
    except TranscriptsDisabled:
        raise TranscriptError("This video has transcripts disabled.")
    except NoTranscriptFound:
        raise TranscriptError("No transcript is available for this video.")
    except Exception as exc:  # Broad catch to surface a user-friendly message
        raise TranscriptError(f"Could not fetch transcript: {exc}") from exc


def chunk_transcript(
    segments: List[TranscriptSegment],
    max_chars: int = 1200,
) -> List[TranscriptChunk]:
    """
    Group transcript segments into chunks bounded by max_chars.
    Each chunk tracks its start/end timestamps and an index.
    """
    chunks: List[TranscriptChunk] = []
    if not segments:
        return chunks

    buffer: List[TranscriptSegment] = []
    buffer_chars = 0
    start_time = segments[0].start
    idx = 0

    def flush_buffer(nonlocal_idx: int, start: float, segs: List[TranscriptSegment]) -> TranscriptChunk:
        end_time = segs[-1].start + segs[-1].duration
        text = " ".join(s.text for s in segs).strip()
        return TranscriptChunk(start=start, end=end_time, text=text, index=nonlocal_idx)

    for seg in segments:
        seg_len = len(seg.text)
        if buffer and buffer_chars + seg_len > max_chars:
            chunks.append(flush_buffer(idx, start_time, buffer))
            idx += 1
            buffer = []
            buffer_chars = 0
            start_time = seg.start

        buffer.append(seg)
        buffer_chars += seg_len + 1

    if buffer:
        chunks.append(flush_buffer(idx, start_time, buffer))

    return chunks


def format_timestamp(seconds: float) -> str:
    """
    Convert seconds to H:MM:SS format for display.
    """
    total = int(seconds)
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


