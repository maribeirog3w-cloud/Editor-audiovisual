"""Executa uma edição: baixa os takes do R2, roda o motor e envia os vídeos prontos de volta."""
from __future__ import annotations

import shutil
import tempfile
import time
import traceback
from pathlib import Path

from . import storage
from .engine import brands as brand_kit
from .engine.pipeline import run_job


def brand_assets(brand_id: str) -> dict:
    """Chaves no R2 dos arquivos da marca: logo, vinheta e trilhas."""
    keys = [k["key"] for k in storage.list_keys(f"brands/{brand_id}/")]
    logo = next((k for k in keys if k.split("/")[2].startswith("logo.")), None)
    outro = next((k for k in keys if k.split("/")[2].startswith("vinheta.")), None)
    music = sorted(k for k in keys if k.startswith(f"brands/{brand_id}/musicas/"))
    return {"logo": logo, "outro": outro, "music": music}


def set_status(job_id: str, state: str, message: str, progress: float, **extra) -> None:
    status = storage.get_json(f"jobs/{job_id}/status.json", {}) or {}
    status.update({"state": state, "message": message, "progress": round(progress, 3),
                   "updated": time.time(), **extra})
    storage.put_json(f"jobs/{job_id}/status.json", status)


def process_job(job_id: str) -> None:
    job = storage.get_json(f"jobs/{job_id}/job.json")
    if not job:
        raise ValueError(f"Edição {job_id} não encontrada")
    tmp = Path(tempfile.mkdtemp(prefix=f"made_{job_id}_"))
    try:
        set_status(job_id, "running", "Baixando os takes", 0.02, started=time.time())
        inputs = []
        for i, key in enumerate(job["inputs"]):
            dest = tmp / "in" / f"{i:02d}_{Path(key).name}"
            inputs.append(storage.download(key, dest))

        brand_kit.load_brand(job["brand"])
        keys = brand_assets(job["brand"])
        assets: dict = {}
        if keys["logo"]:
            assets["logo"] = storage.download(keys["logo"], tmp / "brand" / Path(keys["logo"]).name)
        if keys["outro"] and job.get("outro", True):
            assets["outro"] = storage.download(keys["outro"], tmp / "brand" / Path(keys["outro"]).name)
        music_key = job.get("music")
        if music_key == "auto":
            music_key = keys["music"][0] if keys["music"] else None
        if music_key and music_key != "none" and music_key in keys["music"]:
            assets["music"] = storage.download(music_key, tmp / "brand" / Path(music_key).name)

        analysis = previous_plan = None
        if job.get("parent"):
            analysis = storage.get_json(f"jobs/{job['parent']}/analysis.json")
            previous_plan = storage.get_json(f"jobs/{job['parent']}/plan.json")

        def progress(msg: str, pct: float) -> None:
            set_status(job_id, "running", msg, pct)

        result = run_job(job, inputs, tmp / "work", tmp / "out", assets=assets, analysis=analysis,
                         previous_plan=previous_plan, progress=progress)

        set_status(job_id, "running", "Enviando os vídeos prontos", 0.97)
        for out in result["outputs"]:
            storage.upload(tmp / "out" / out["file"], f"jobs/{job_id}/outputs/{out['file']}", "video/mp4")
            storage.upload(tmp / "out" / out["poster"], f"jobs/{job_id}/outputs/{out['poster']}", "image/jpeg")
        analysis_light = result["analysis"]
        for src in analysis_light["sources"]:
            src.pop("frames", None)
        storage.put_json(f"jobs/{job_id}/analysis.json", analysis_light)
        storage.put_json(f"jobs/{job_id}/plan.json", result["plan"])
        storage.put_json(f"jobs/{job_id}/outputs.json", result["outputs"])
        set_status(job_id, "done", "Pronto", 1.0, finished=time.time())
    except Exception as exc:  # noqa: BLE001 - qualquer erro vira mensagem para o usuário
        traceback.print_exc()
        set_status(job_id, "error", f"Deu erro: {exc}"[:500], 1.0, finished=time.time())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
