"""Transcrição com marcação de tempo por palavra.

Usa a Groq se houver GROQ_API_KEY; senão roda o Whisper na própria máquina (faster-whisper),
que é o caminho padrão no Modal.
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx

from .media import extract_audio

GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"
# Arquivos acima disso são cortados em partes antes de enviar.
CHUNK_SECONDS = 20 * 60


LOCAL_MODEL = os.environ.get("WHISPER_MODEL", "large-v3-turbo")
_local_model = None


def _has_local() -> bool:
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return os.environ.get("DISABLE_LOCAL_WHISPER") != "1"


def available() -> bool:
    return bool(os.environ.get("GROQ_API_KEY")) or _has_local()


def _transcribe_local(video: str | Path, workdir: Path, language: str) -> dict:
    global _local_model
    from faster_whisper import WhisperModel

    if _local_model is None:
        _local_model = WhisperModel(LOCAL_MODEL, device="cpu", compute_type="int8",
                                    cpu_threads=os.cpu_count() or 4)
    audio = extract_audio(video, workdir / f"audio_{Path(video).stem}.mp3")
    segments, _ = _local_model.transcribe(str(audio), language=language, word_timestamps=True,
                                          vad_filter=True, beam_size=1)
    words, texts = [], []
    for seg in segments:
        texts.append(seg.text.strip())
        for w in seg.words or []:
            words.append({"w": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)})
    return {"text": " ".join(t for t in texts if t), "words": words}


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
    if not os.environ.get("GROQ_API_KEY"):
        return _transcribe_local(video, workdir, language)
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
