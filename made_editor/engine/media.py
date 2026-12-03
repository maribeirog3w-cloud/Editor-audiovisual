"""Utilitários de FFmpeg/FFprobe: leitura de metadados e de sinais (áudio, movimento)."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


class MediaError(RuntimeError):
    pass


def run(cmd: list[str], *, capture: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.PIPE)
    if proc.returncode != 0:
        tail = proc.stderr.decode(errors="replace")[-2000:]
        raise MediaError(f"Comando falhou: {' '.join(cmd[:6])}...\n{tail}")
    return proc


@dataclass
class MediaInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    rotation: int = 0

    @property
    def display_size(self) -> tuple[int, int]:
        if self.rotation in (90, 270, -90):
            return self.height, self.width
        return self.width, self.height

    def to_dict(self) -> dict:
        w, h = self.display_size
        return {"duration": round(self.duration, 3), "width": w, "height": h,
                "fps": round(self.fps, 3), "has_audio": self.has_audio}


def probe(path: str | Path) -> MediaInfo:
    out = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
               str(path)], capture=True).stdout
    data = json.loads(out)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise MediaError(f"Arquivo sem vídeo: {path}")
    has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])
    duration = float(data.get("format", {}).get("duration") or video.get("duration") or 0)
    num, _, den = (video.get("avg_frame_rate") or "30/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"]) % 360
    tags = video.get("tags", {}) or {}
    if "rotate" in tags:
        rotation = int(tags["rotate"]) % 360
    return MediaInfo(str(path), duration, int(video["width"]), int(video["height"]),
                     fps or 30.0, has_audio, rotation)


def audio_envelope(path: str | Path, hop: float = 0.25) -> np.ndarray:
    """Volume (RMS em dB) a cada `hop` segundos. Vazio se não houver áudio."""
    sr = 8000
    proc = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr),
                           "-f", "s16le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    n = int(sr * hop)
    if len(pcm) < n:
        return np.zeros(0)
    frames = pcm[: len(pcm) // n * n].reshape(-1, n)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(rms)


def motion_curve(path: str | Path, fps: float = 4.0) -> np.ndarray:
    """Quantidade de movimento por amostra (diferença média entre quadros pequenos)."""
    w, h = 64, 36
    proc = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-an",
                           "-vf", f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    frames = np.frombuffer(proc.stdout, dtype=np.uint8)
    count = len(frames) // (w * h)
    if count < 2:
        return np.zeros(max(count, 0))
    frames = frames[: count * w * h].reshape(count, h, w).astype(np.float32)
    diff = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    return np.concatenate([[diff[0]], diff])


def scene_cuts(path: str | Path, threshold: float = 0.35) -> list[float]:
    proc = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path), "-an",
                           "-vf", f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
                           "-f", "null", "-"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    cuts = []
    for line in proc.stderr.decode(errors="replace").splitlines():
        if "showinfo" in line and "pts_time:" in line:
            try:
                cuts.append(float(line.split("pts_time:")[1].split()[0]))
            except (IndexError, ValueError):
                pass
    return cuts


def silences(path: str | Path, noise_db: float = -35.0, min_dur: float = 0.6) -> list[tuple[float, float]]:
    proc = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path), "-vn",
                           "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    out, start = [], None
    for line in proc.stderr.decode(errors="replace").splitlines():
        if "silence_start:" in line:
            start = float(line.split("silence_start:")[1].split()[0])
        elif "silence_end:" in line and start is not None:
            end = float(line.split("silence_end:")[1].split("|")[0].strip())
            out.append((max(0.0, start), end))
            start = None
    if start is not None:
        out.append((start, float("inf")))
    return out


def snapshot(path: str | Path, t: float, out: str | Path, width: int = 384) -> Path:
    run([FFMPEG, "-v", "error", "-y", "-ss", f"{max(t, 0):.3f}", "-i", str(path), "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-q:v", "5", str(out)])
    return Path(out)


def extract_audio(path: str | Path, out: str | Path) -> Path:
    """Áudio mono 16 kHz em MP3 leve, bom para transcrição."""
    run([FFMPEG, "-v", "error", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
         "-b:a", "48k", str(out)])
    return Path(out)
