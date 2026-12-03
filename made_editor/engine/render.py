"""Renderiza o plano de montagem em arquivos MP4 finais (um por vídeo e formato)."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from . import captions, media
from .media import FFMPEG, run

FORMATS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}
FPS = 30
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
AAC = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:50] or "video"


def _frame_filter(w: int, h: int, fill: str, zoom: bool) -> str:
    """Encaixa qualquer take no formato de saída: corte central ou fundo desfocado."""
    z = 1.12 if zoom else 1.0
    zw, zh = int(w * z) // 2 * 2, int(h * z) // 2 * 2
    if fill == "blur":
        return (f"split=2[bg][fg];"
                f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=24:2[bgb];"
                f"[fg]scale={zw}:{zh}:force_original_aspect_ratio=decrease,"
                f"crop='min(iw,{w})':'min(ih,{h})'[fgs];"
                f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2")
    return f"scale={zw}:{zh}:force_original_aspect_ratio=increase,crop={w}:{h}"


def _atempo(speed: float) -> str:
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def render_clip(src: media.MediaInfo, clip: dict, size: tuple[int, int], fill: str, out: Path) -> float:
    w, h = size
    speed = float(clip.get("speed", 1.0))
    length = (clip["end"] - clip["start"]) / speed
    vf = (f"[0:v]setpts=(PTS-STARTPTS)/{speed},{_frame_filter(w, h, fill, clip.get('zoom', False))},"
          f"fps={FPS},setsar=1,format=yuv420p[v]")
    keep_audio = src.has_audio and abs(speed - 1.0) < 1e-3
    cmd = [FFMPEG, "-v", "error", "-y", "-ss", f"{clip['start']:.3f}", "-t", f"{clip['end'] - clip['start']:.3f}",
           "-i", src.path]
    if keep_audio:
        af = "[0:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a]"
    else:
        cmd += ["-f", "lavfi", "-t", f"{length:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        af = "[1:a]anull[a]"
        if src.has_audio and speed >= 0.5:
            af = f"[0:a]asetpts=PTS-STARTPTS,{_atempo(speed)},aresample=48000,aformat=channel_layouts=stereo[a]"
    cmd += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]", "-t", f"{length:.3f}",
            *X264, "-crf", "18", *AAC, str(out)]
    run(cmd)
    return length


def _concat(parts: list[Path], out: Path) -> None:
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy",
         "-movflags", "+faststart", str(out)])


def _logo_xy(position: str, margin: int) -> str:
    return {
        "top-left": f"{margin}:{margin}",
        "top-right": f"W-w-{margin}:{margin}",
        "bottom-left": f"{margin}:H-h-{margin}",
        "bottom-right": f"W-w-{margin}:H-h-{margin}",
    }.get(position, f"W-w-{margin}:{margin}")


def prepare_outro(outro: Path, size: tuple[int, int], out: Path) -> Path:
    info = media.probe(outro)
    w, h = size
    cmd = [FFMPEG, "-v", "error", "-y", "-i", str(outro)]
    if info.has_audio:
        af = "[0:a]aresample=48000,aformat=channel_layouts=stereo[a]"
    else:
        cmd += ["-f", "lavfi", "-t", f"{info.duration:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        af = "[1:a]anull[a]"
    vf = f"[0:v]{_frame_filter(w, h, 'blur', False)},fps={FPS},setsar=1,format=yuv420p[v]"
    run([*cmd, "-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]", "-t", f"{info.duration:.3f}",
         *X264, "-crf", "18", *AAC, str(out)])
    return out


def render_video(video: dict, fmt: str, *, sources: dict[int, media.MediaInfo],
                 transcripts: dict[int, list[dict]], brand: dict, assets: dict, fill: str,
                 workdir: Path, out_dir: Path, tag: str) -> Path:
    size = FORMATS[fmt]
    w, h = size
    work = workdir / f"{tag}_{fmt.replace(':', 'x')}"
    work.mkdir(parents=True, exist_ok=True)

    parts, timeline, offset = [], [], 0.0
    for i, clip in enumerate(video["clips"]):
        part = work / f"clip_{i:03d}.mp4"
        length = render_clip(sources[clip["source"]], clip, size, fill, part)
        parts.append(part)
        timeline.append((offset, offset + length, clip.get("text", "")))
        offset += length
    body = work / "body.mp4"
    _concat(parts, body)
    total = offset

    words = captions.map_words(video["clips"], transcripts) if video.get("captions") else []
    hook_end = min(2.8, total)
    ass_path = work / "text.ass"
    ass_path.write_text(captions.build_ass(w, h, brand, words=words, hook_text=video.get("hook_text", ""),
                                           hook_end=hook_end, clip_texts=timeline), encoding="utf-8")

    inputs = ["-i", str(body)]
    vchain = f"[0:v]ass='{_ff_escape(ass_path)}'[vt]"
    vlast = "vt"
    idx = 1
    logo = assets.get("logo")
    if logo:
        inputs += ["-i", str(logo)]
        lw = int(min(w, h) * 0.16)
        margin = int(min(w, h) * 0.04)
        vchain += (f";[{idx}:v]scale={lw}:-1,format=rgba,colorchannelmixer=aa=0.92[lg];"
                   f"[{vlast}][lg]overlay={_logo_xy(brand.get('logo_position', 'top-right'), margin)}[vl]")
        vlast = "vl"
        idx += 1

    achain = "[0:a]anull[a0]"
    alast = "a0"
    music = assets.get("music") if video.get("music") else None
    if music:
        inputs += ["-stream_loop", "-1", "-i", str(music)]
        vol = float(video.get("music_volume", 0.5))
        fade_start = max(0.0, total - 1.5)
        achain += (f";[{idx}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                   f"aformat=channel_layouts=stereo,volume={vol:.2f},afade=t=in:d=0.3,"
                   f"afade=t=out:st={fade_start:.3f}:d=1.5[mus]")
        if words:
            # Abaixa a trilha automaticamente quando alguém fala.
            achain += (";[a0]asplit=2[voice][key];"
                       "[mus][key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
                       "[voice][duck]amix=inputs=2:duration=first:normalize=0[am]")
        else:
            achain += ";[a0][mus]amix=inputs=2:duration=first:normalize=0[am]"
        alast = "am"
        idx += 1
    achain += f";[{alast}]alimiter=limit=0.95[aout]"

    titled = work / "titled.mp4"
    run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", f"{vchain};{achain}",
         "-map", f"[{vlast}]", "-map", "[aout]", "-t", f"{total:.3f}", *X264, "-crf", "19", *AAC,
         "-r", str(FPS), str(titled)])

    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / f"{slugify(video.get('title', tag))}_{fmt.replace(':', 'x')}.mp4"
    outro = assets.get("outro") if video.get("outro") else None
    if outro:
        prepared = work / "outro.mp4"
        prepare_outro(Path(outro), size, prepared)
        _concat([titled, prepared], final)
    else:
        run([FFMPEG, "-v", "error", "-y", "-i", str(titled), "-c", "copy", "-movflags", "+faststart", str(final)])
    return final


def _ff_escape(path: Path) -> str:
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def poster(video: Path, out: Path) -> Path:
    return media.snapshot(video, 0.6, out, width=540)
