from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import re
import httpx

from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    TranscriptsDisabled,
    NoTranscriptFound,
    VideoUnavailable,
)

app = FastAPI(title="YouTube QA API")


# ----------- Models -----------

class VideoRequest(BaseModel):
    video_id: str  # can be URL or 11-char id


class QARequest(BaseModel):
    video_id: str  # can be URL or 11-char id
    question: str


# ----------- Helper Functions -----------

def extract_video_id(url_or_id: str) -> str:
    s = (url_or_id or "").strip()

    # already a raw video id
    if re.fullmatch(r"[0-9A-Za-z_-]{11}", s):
        return s

    # supports youtube.com/watch?v=XXXX and youtu.be/XXXX
    m = re.search(r"(?:v=|youtu\.be/)([0-9A-Za-z_-]{11})", s)
    if m:
        return m.group(1)

    raise HTTPException(status_code=400, detail="Invalid YouTube URL or video id.")


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def fetch_title(video_id: str) -> str | None:
    # optional: title without API key via oEmbed
    try:
        url = f"https://www.youtube.com/watch?v={video_id}"
        with httpx.Client(timeout=10.0) as client:
            r = client.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"})
            r.raise_for_status()
            return r.json().get("title")
    except Exception:
        return None


def get_transcript_text(video_or_url: str) -> str:
    video_id = extract_video_id(video_or_url)

    try:
        # try English first
        try:
            fetched = YouTubeTranscriptApi.get_transcript(video_id, languages=["en"])
        except NoTranscriptFound:
            # fallback to first available transcript in any language
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
            first = next(iter(transcript_list))
            fetched = first.fetch()

        # fetched is list of dicts: {"text":..., "start":..., "duration":...}
        full_text = " ".join(clean_text(item.get("text", "")) for item in fetched if item.get("text"))
        full_text = clean_text(full_text)

        if not full_text:
            raise HTTPException(status_code=400, detail="Transcript is empty or unavailable.")

        return full_text

    except TranscriptsDisabled:
        raise HTTPException(status_code=400, detail="Transcripts are disabled for this video.")
    except NoTranscriptFound:
        raise HTTPException(status_code=400, detail="No transcript found for this video.")
    except VideoUnavailable:
        raise HTTPException(status_code=400, detail="Video unavailable.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def split_into_sentences(text: str):
    return re.split(r"(?<=[.!?])\s+", (text or "").strip())


def simple_summary(text: str, max_sentences=5):
    sentences = [s.strip() for s in split_into_sentences(text) if s.strip()]
    return " ".join(sentences[:max_sentences])


def simple_qa(transcript: str, question: str):
    sentences = [s.strip() for s in split_into_sentences(transcript) if s.strip()]
    question_words = set((question or "").lower().split())

    best_sentence = ""
    max_overlap = 0

    for sentence in sentences:
        sentence_words = set(sentence.lower().split())
        overlap = len(question_words & sentence_words)
        if overlap > max_overlap:
            max_overlap = overlap
            best_sentence = sentence

    if max_overlap == 0:
        return "This topic is not covered in the video."
    return best_sentence


# ----------- Routes -----------

@app.get("/")
def home():
    return {"message": "YouTube Transcript QA API Running"}


@app.post("/transcript")
def get_transcript(request: VideoRequest):
    vid = extract_video_id(request.video_id)
    title = fetch_title(vid)
    text = get_transcript_text(vid)
    return {"video_id": vid, "title": title, "transcript": text}


@app.post("/summary")
def get_summary(request: VideoRequest):
    text = get_transcript_text(request.video_id)
    summary = simple_summary(text)
    return {"summary": summary}


@app.post("/qa")
def question_answer(request: QARequest):
    transcript = get_transcript_text(request.video_id)
    answer = simple_qa(transcript, request.question)
    return {"question": request.question, "answer": answer}