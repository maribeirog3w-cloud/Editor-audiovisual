"""Gera legendas e textos na tela no formato ASS (queimados no vídeo pelo FFmpeg/libass)."""
from __future__ import annotations

import re


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def map_words(clips: list[dict], transcripts: dict[int, list[dict]]) -> list[dict]:
    """Converte palavras do take original para o tempo do vídeo montado."""
    out, offset = [], 0.0
    for c in clips:
        speed = c.get("speed", 1.0)
        if abs(speed - 1.0) < 1e-3:
            for w in transcripts.get(c["source"], []):
                if w["start"] >= c["start"] - 0.05 and w["end"] <= c["end"] + 0.15:
                    out.append({"w": w["w"], "start": offset + max(0.0, w["start"] - c["start"]),
                                "end": offset + min(c["end"], w["end"]) - c["start"]})
        offset += (c["end"] - c["start"]) / speed
    return out


def _chunks(words: list[dict], max_words: int = 3, max_gap: float = 0.45) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    for w in words:
        if not re.sub(r"\W", "", w["w"]):
            continue
        if chunks and len(chunks[-1]) < max_words and w["start"] - chunks[-1][-1]["end"] < max_gap \
                and not re.search(r"[.!?]$", chunks[-1][-1]["w"]):
            chunks[-1].append(w)
        else:
            chunks.append([w])
    return chunks


def build_ass(width: int, height: int, brand: dict, *, words: list[dict], hook_text: str,
              hook_end: float, clip_texts: list[tuple[float, float, str]]) -> str:
    cap = brand.get("caption_style", {})
    hook = brand.get("hook_style", {})
    scale = min(width, height) / 1080
    vertical = height > width
    cap_size = int(cap.get("size", 62) * scale)
    hook_size = int(hook.get("size", 78) * scale)
    margin_v = int(height * (0.22 if vertical else 0.08))
    outline = max(2, int(5 * scale))
    styles = [
        f"Style: Caption,{cap.get('font', 'Inter')},{cap_size},{_ass_color(cap.get('primary', '#FFFFFF'))},"
        f"&H000000FF,{_ass_color(cap.get('outline', '#000000'))},&H80000000,-1,0,0,0,100,100,0,0,1,"
        f"{outline},2,2,60,60,{margin_v},1",
        f"Style: Hook,{hook.get('font', 'Inter')},{hook_size},{_ass_color(hook.get('primary', '#FFD400'))},"
        f"&H000000FF,{_ass_color(hook.get('outline', '#000000'))},&H80000000,-1,0,0,0,100,100,0,0,1,"
        f"{outline + 1},3,8,60,60,{int(height * 0.12)},1",
        f"Style: Text,{hook.get('font', 'Inter')},{int(hook_size * 0.8)},&H00FFFFFF,&H000000FF,"
        f"&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{outline},2,5,60,60,0,1",
    ]
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        *styles, "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    upper = cap.get("uppercase", False)
    highlight = _ass_color(cap.get("highlight", "#FFD400"))
    for chunk in _chunks(words):
        texts = [_escape(w["w"].upper() if upper else w["w"]) for w in chunk]
        for i, w in enumerate(chunk):
            start = w["start"]
            end = chunk[i + 1]["start"] if i + 1 < len(chunk) else max(w["end"], w["start"] + 0.25)
            parts = [f"{{\\c{highlight}}}{t}{{\\r}}" if j == i else t for j, t in enumerate(texts)]
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Caption,,0,0,0,,{' '.join(parts)}")
    if hook_text.strip():
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(hook_end)},Hook,,0,0,0,,"
                     f"{{\\fad(80,200)}}{_escape(hook_text.strip())}")
    for start, end, text in clip_texts:
        if text.strip():
            lines.append(f"Dialogue: 1,{_ts(start)},{_ts(end)},Text,,0,0,0,,{{\\fad(80,120)}}{_escape(text)}")
    return "\n".join(lines) + "\n"
