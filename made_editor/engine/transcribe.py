"""Transcrição com marcação de tempo por palavra (Whisper via Groq)."""
from __future__ import annotations

import os
from pathlib import Path

import httpx

from .media import extract_audio

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"
# Arquivos acima disso são cortados em partes antes de enviar.
CHUNK_SECONDS = 20 * 60


def available() -> bool:
    return bool(os.environ.get("GROQ_API_KEY"))


def _post(audio: Path, language: str) -> dict:
    with audio.open("rb") as fh:
        resp = httpx.post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
            data={"model": GROQ_MODEL, "response_format": "verbose_json", "language": language,
                  "timestamp_granularities[]": "word", "temperature": "0"},
            files={"file": (audio.name, fh, "audio/mpeg")},
            timeout=600,
        )
    resp.raise_for_status()
    return resp.json()


def transcribe(video: str | Path, workdir: str | Path, duration: float, language: str = "pt") -> dict:
    """Retorna {"text": str, "words": [{"w", "start", "end"}]} com tempos no vídeo original."""
    from .media import FFMPEG, run

    workdir = Path(workdir)
    words: list[dict] = []
    texts: list[str] = []
    offset = 0.0
    idx = 0
    while offset < max(duration, 0.01):
        chunk = workdir / f"audio_{Path(video).stem}_{idx}.mp3"
        if duration <= CHUNK_SECONDS:
            extract_audio(video, chunk)
        else:
            run([FFMPEG, "-v", "error", "-y", "-ss", str(offset), "-t", str(CHUNK_SECONDS), "-i", str(video),
                 "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(chunk)])
        data = _post(chunk, language)
        texts.append(data.get("text", "").strip())
        for w in data.get("words", []) or []:
            words.append({"w": w["word"].strip(), "start": round(w["start"] + offset, 3),
                          "end": round(w["end"] + offset, 3)})
        offset += CHUNK_SECONDS
        idx += 1
        if duration <= CHUNK_SECONDS:
            break
    return {"text": " ".join(t for t in texts if t), "words": words}
