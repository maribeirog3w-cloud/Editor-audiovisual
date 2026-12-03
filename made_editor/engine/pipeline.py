"""Fluxo completo: analisar takes -> planejar a montagem -> renderizar cada vídeo/formato."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from . import analyze, media, planner, render
from .brands import load_brand


def run_job(request: dict, inputs: list[Path], workdir: Path, out_dir: Path, *, assets: dict | None = None,
            analysis: dict | None = None, previous_plan: dict | None = None,
            progress: Callable[[str, float], None] = lambda msg, pct: None) -> dict:
    """
    request: {brand, instruction, formats, duration, count, fill}
    assets:  {logo: Path|None, outro: Path|None, music: Path|None}
    """
    assets = {k: v for k, v in (assets or {}).items() if v}
    brand = load_brand(request.get("brand", "made-sports"))
    workdir.mkdir(parents=True, exist_ok=True)
    formats = [f for f in request.get("formats", ["9:16"]) if f in render.FORMATS] or ["9:16"]

    if analysis is None:
        progress("Analisando os takes", 0.05)
        analysis = analyze.analyze(inputs, workdir, progress=lambda m: progress(m, 0.15))
        # Caminhos podem mudar entre execuções; guardamos só o nome.
    for src, path in zip(analysis["sources"], inputs):
        src["path"] = str(path)
    (workdir / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False))

    progress("Montando o roteiro dos cortes", 0.35)
    plan = planner.make_plan(analysis, request, brand, assets, previous_plan, request.get("feedback", ""))

    sources = {s["index"]: media.probe(s["path"]) for s in analysis["sources"]}
    transcripts = {s["index"]: s["transcript"]["words"] for s in analysis["sources"]}
    outputs = []
    jobs = [(vi, v, f) for vi, v in enumerate(plan["videos"]) for f in formats]
    for n, (vi, video, fmt) in enumerate(jobs):
        progress(f"Renderizando \"{video['title']}\" em {fmt} ({n + 1}/{len(jobs)})", 0.45 + 0.5 * n / len(jobs))
        path = render.render_video(video, fmt, sources=sources, transcripts=transcripts, brand=brand,
                                   assets=assets, fill=request.get("fill", "crop"), workdir=workdir,
                                   out_dir=out_dir, tag=f"v{vi}")
        thumb = render.poster(path, path.with_suffix(".jpg"))
        info = media.probe(path)
        outputs.append({"video": vi, "title": video["title"], "format": fmt, "file": path.name,
                        "poster": thumb.name, "duration": round(info.duration, 2)})
    progress("Pronto", 1.0)
    return {"plan": plan, "outputs": outputs, "analysis": analysis}
