"""Análise dos takes: divide em trechos candidatos e dá uma nota de "energia" para cada um."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import media, transcribe

SEG_MAX = 4.0   # trecho candidato mais longo (s)
SEG_MIN = 0.8


def _normalize(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return x
    lo, hi = np.percentile(x, 5), np.percentile(x, 95)
    if hi - lo < 1e-6:
        return np.full_like(x, 0.5)
    return np.clip((x - lo) / (hi - lo), 0, 1)


def _window_mean(curve: np.ndarray, rate: float, start: float, end: float) -> float:
    if curve.size == 0:
        return 0.0
    a, b = int(start * rate), max(int(end * rate), int(start * rate) + 1)
    part = curve[a:b]
    return float(part.mean()) if part.size else 0.0


def _split(start: float, end: float) -> list[tuple[float, float]]:
    length = end - start
    if length <= SEG_MAX:
        return [(start, end)]
    n = int(np.ceil(length / SEG_MAX))
    step = length / n
    return [(start + i * step, start + (i + 1) * step) for i in range(n)]


def analyze_source(index: int, path: str | Path, workdir: str | Path, *, want_transcript: bool = True,
                   frames_budget: int = 8) -> dict:
    workdir = Path(workdir)
    info = media.probe(path)
    dur = info.duration
    cuts = [c for c in media.scene_cuts(path) if 0.3 < c < dur - 0.3]
    sil = media.silences(path) if info.has_audio else []
    motion = _normalize(media.motion_curve(path, fps=4.0))
    loud_db = media.audio_envelope(path, hop=0.25) if info.has_audio else np.zeros(0)
    loud = _normalize(loud_db)

    transcript = {"text": "", "words": []}
    if want_transcript and info.has_audio and transcribe.available():
        try:
            transcript = transcribe.transcribe(path, workdir, dur)
        except Exception as exc:  # noqa: BLE001 - sem legenda é melhor que sem vídeo
            print(f"Transcrição falhou em {Path(path).name}: {exc}")

    bounds = [0.0, *cuts, dur]
    segments = []
    for a, b in zip(bounds, bounds[1:]):
        for s, e in _split(a, b):
            if e - s < SEG_MIN:
                continue
            m = _window_mean(motion, 4.0, s, e)
            l = _window_mean(loud, 4.0, s, e)
            silent = sum(max(0.0, min(e, se) - max(s, ss)) for ss, se in sil) / (e - s)
            words = [w["w"] for w in transcript["words"] if s <= w["start"] < e]
            score = 0.6 * m + 0.4 * l - (0.15 if silent > 0.8 and not words else 0.0)
            segments.append({"id": f"S{index}-{len(segments)}", "start": round(s, 2), "end": round(e, 2),
                             "motion": round(m, 2), "loudness": round(l, 2), "silent": round(silent, 2),
                             "speech": " ".join(words), "score": round(float(score), 3)})

    # Quadros para a IA "ver" os takes: os trechos de maior nota + espalhados no tempo.
    frames = []
    if segments:
        ranked = sorted(segments, key=lambda s: -s["score"])[: max(1, frames_budget // 2)]
        spread_idx = np.linspace(0, len(segments) - 1, num=min(len(segments), frames_budget)).astype(int)
        chosen = {s["id"]: s for s in ranked}
        for i in spread_idx:
            chosen.setdefault(segments[i]["id"], segments[i])
        for seg in sorted(chosen.values(), key=lambda s: s["start"])[:frames_budget]:
            t = (seg["start"] + seg["end"]) / 2
            out = workdir / f"frame_{seg['id']}.jpg"
            try:
                media.snapshot(path, t, out)
                frames.append({"segment": seg["id"], "t": round(t, 2), "path": str(out)})
            except media.MediaError:
                pass

    return {"index": index, "name": Path(path).name, "path": str(path), "info": info.to_dict(),
            "scene_cuts": [round(c, 2) for c in cuts], "silences": [(round(a, 2), round(b, 2)) for a, b in sil],
            "segments": segments, "transcript": transcript, "frames": frames}


def analyze(paths: list[str | Path], workdir: str | Path, *, want_transcript: bool = True,
            progress=lambda msg: None) -> dict:
    total_frames = 24
    per = max(3, total_frames // max(1, len(paths)))
    sources = []
    for i, p in enumerate(paths):
        progress(f"Analisando take {i + 1} de {len(paths)}")
        sources.append(analyze_source(i, p, workdir, want_transcript=want_transcript, frames_budget=per))
    return {"sources": sources}
