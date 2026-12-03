"""Site do editor: API + página única (static/). Roda no Modal ou localmente com uvicorn."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
import unicodedata
from pathlib import Path
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import storage
from .engine import brands as brand_kit
from .engine.render import FORMATS
from .worker import brand_assets, set_status

STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "made_session"
VIDEO_TYPES = ("video/", "application/octet-stream")
BRAND_SLOTS = {"logo": ("image/png", "image/jpeg", "image/webp"), "vinheta": ("video/",), "musica": ("audio/",)}

# Quem executa a edição. No Modal: process_job.spawn; localmente: uma thread.
dispatch: Callable[[str], None] = lambda job_id: None


def _sign(value: str) -> str:
    secret = os.environ.get("APP_SECRET") or os.environ.get("APP_PASSWORD", "")
    return hmac.new(secret.encode(), value.encode(), hashlib.sha256).hexdigest()


def require_login(request: Request) -> None:
    token = request.cookies.get(COOKIE, "")
    value, _, sig = token.partition(".")
    if not value or not hmac.compare_digest(sig, _sign(value)):
        raise HTTPException(401, "Faça login")


def _safe_name(name: str) -> str:
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem, dot, ext = name.rpartition(".")
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", stem or ext).strip("-")[:60] or "arquivo"
    return f"{stem}.{ext.lower()}" if dot else stem


def _new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


app = FastAPI(title="Editor MADE")

STORAGE_HINTS = {
    "InvalidAccessKeyId": "o R2_ACCESS_KEY_ID não existe na Cloudflare",
    "SignatureDoesNotMatch": "o R2_SECRET_ACCESS_KEY não confere com o R2_ACCESS_KEY_ID",
    "NoSuchBucket": "o bucket em R2_BUCKET não existe (deve ser editor-made)",
    "AccessDenied": "o token da Cloudflare não tem permissão Object Read & Write nesse bucket",
    "Unauthorized": "o token da Cloudflare foi recusado",
    "InvalidArgument": "o R2_ACCESS_KEY_ID ou o R2_SECRET_ACCESS_KEY estão no formato errado "
                       "(o Access Key ID tem 32 caracteres e o Secret Access Key tem 64)",
}


@app.exception_handler(Exception)
async def storage_errors(request: Request, exc: Exception):
    """Transforma erros do armazenamento em mensagens que dá para resolver."""
    from botocore.exceptions import BotoCoreError, ClientError
    from fastapi.responses import JSONResponse

    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        hint = STORAGE_HINTS.get(code, "confira as chaves R2_ no segredo editor-made do Modal")
        return JSONResponse({"detail": f"Cloudflare R2 recusou o acesso ({code}): {hint}."}, status_code=502)
    if isinstance(exc, KeyError) and str(exc).strip("'").startswith(("R2_", "APP_")):
        return JSONResponse({"detail": f"Falta {exc} no segredo editor-made do Modal."}, status_code=502)
    if isinstance(exc, BotoCoreError):
        return JSONResponse({"detail": f"Não consegui falar com a Cloudflare R2: {exc}. "
                                       "Confira o R2_ACCOUNT_ID."}, status_code=502)
    return JSONResponse({"detail": f"Erro inesperado: {type(exc).__name__}: {exc}"[:400]}, status_code=500)


# ---------------- login ----------------
class Login(BaseModel):
    password: str


@app.post("/api/login")
def login(body: Login, response: Response):
    # Ignora espaços sobrando antes/depois (comum ao colar a senha no Modal).
    expected = os.environ.get("APP_PASSWORD", "").strip().encode()
    typed = body.password.strip().encode()
    if not expected:
        raise HTTPException(401, "O site não recebeu a senha: confira APP_PASSWORD no segredo editor-made do Modal")
    if not hmac.compare_digest(typed, expected):
        raise HTTPException(401, "Senha incorreta")
    value = secrets.token_hex(8)
    response.set_cookie(COOKIE, f"{value}.{_sign(value)}", max_age=60 * 60 * 24 * 60, httponly=True,
                        secure=os.environ.get("COOKIE_SECURE", "1") == "1", samesite="lax")
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


# ---------------- marcas ----------------
@app.get("/api/brands", dependencies=[Depends(require_login)])
def brands():
    out = []
    for b in brand_kit.list_brands():
        keys = brand_assets(b["id"])
        out.append({
            "id": b["id"], "name": b["name"], "default_duration": b.get("default_duration", 30),
            "logo": storage.url_for(keys["logo"]) if keys["logo"] else None,
            "outro": storage.url_for(keys["outro"]) if keys["outro"] else None,
            "music": [{"key": k, "name": Path(k).name, "url": storage.url_for(k)} for k in keys["music"]],
        })
    return {"brands": out, "formats": list(FORMATS)}


class DeleteAsset(BaseModel):
    key: str


@app.post("/api/brands/delete", dependencies=[Depends(require_login)])
def delete_brand_asset(body: DeleteAsset):
    if not body.key.startswith("brands/"):
        raise HTTPException(400, "Arquivo inválido")
    storage.delete(body.key)
    return {"ok": True}


# ---------------- upload ----------------
class UploadStart(BaseModel):
    filename: str
    size: int = Field(gt=0, le=200 * 1024 ** 3)
    content_type: str = "application/octet-stream"
    kind: str = "take"          # take | brand
    brand: str | None = None
    slot: str | None = None     # logo | vinheta | musica


@app.post("/api/uploads/start", dependencies=[Depends(require_login)])
def upload_start(body: UploadStart):
    name = _safe_name(body.filename)
    ext = name.rsplit(".", 1)[-1] if "." in name else "bin"
    if body.kind == "take":
        if not body.content_type.startswith(VIDEO_TYPES):
            raise HTTPException(400, "Envie arquivos de vídeo")
        key = f"uploads/{_new_id()}/{name}"
    elif body.kind == "brand":
        brand_kit.load_brand(body.brand or "")
        allowed = BRAND_SLOTS.get(body.slot or "")
        if not allowed or not body.content_type.startswith(allowed):
            raise HTTPException(400, "Tipo de arquivo não aceito para esse item da marca")
        if body.slot in ("logo", "vinheta"):
            for old in storage.list_keys(f"brands/{body.brand}/{body.slot}."):
                storage.delete(old["key"])
            key = f"brands/{body.brand}/{body.slot}.{ext}"
        else:
            key = f"brands/{body.brand}/musicas/{name}"
    else:
        raise HTTPException(400, "Tipo de envio inválido")
    return storage.start_multipart(key, body.size, body.content_type)


class UploadComplete(BaseModel):
    key: str
    upload_id: str
    parts: list[dict]


@app.post("/api/uploads/complete", dependencies=[Depends(require_login)])
def upload_complete(body: UploadComplete):
    storage.complete_multipart(body.key, body.upload_id, body.parts)
    return {"key": body.key}


# ---------------- edições ----------------
class NewJob(BaseModel):
    brand: str
    instruction: str = Field("", max_length=4000)
    title: str = Field("", max_length=120)
    inputs: list[str] = Field(min_length=1, max_length=40)
    formats: list[str] = ["9:16"]
    duration: float | None = Field(None, gt=3, le=600)
    count: int = Field(1, ge=1, le=10)
    fill: str = "crop"
    music: str = "auto"         # auto | none | chave da música
    outro: bool = True


def _create_job(job: dict) -> str:
    job_id = _new_id()
    job["id"] = job_id
    job["created"] = time.time()
    storage.put_json(f"jobs/{job_id}/job.json", job)
    set_status(job_id, "queued", "Na fila", 0.0)
    dispatch(job_id)
    return job_id


@app.post("/api/jobs", dependencies=[Depends(require_login)])
def create_job(body: NewJob):
    brand_kit.load_brand(body.brand)
    if any(not k.startswith("uploads/") for k in body.inputs):
        raise HTTPException(400, "Takes inválidos")
    formats = [f for f in body.formats if f in FORMATS] or ["9:16"]
    job = body.model_dump() | {"formats": formats, "fill": body.fill if body.fill in ("crop", "blur") else "crop"}
    return {"id": _create_job(job)}


class Revise(BaseModel):
    feedback: str = Field(min_length=2, max_length=4000)


@app.post("/api/jobs/{job_id}/revise", dependencies=[Depends(require_login)])
def revise_job(job_id: str, body: Revise):
    parent = storage.get_json(f"jobs/{job_id}/job.json")
    if not parent:
        raise HTTPException(404, "Edição não encontrada")
    status = storage.get_json(f"jobs/{job_id}/status.json", {})
    if status.get("state") != "done":
        raise HTTPException(409, "Espere a versão atual terminar")
    job = {k: v for k, v in parent.items() if k not in ("id", "created")}
    job |= {"parent": job_id, "feedback": body.feedback, "version": parent.get("version", 1) + 1}
    return {"id": _create_job(job)}


@app.get("/api/jobs", dependencies=[Depends(require_login)])
def list_jobs(limit: int = 30):
    ids = sorted((p.split("/")[1] for p in storage.list_prefixes("jobs/")), reverse=True)[:limit]
    out = []
    for job_id in ids:
        job = storage.get_json(f"jobs/{job_id}/job.json", {}) or {}
        status = storage.get_json(f"jobs/{job_id}/status.json", {}) or {}
        posters = [k["key"] for k in storage.list_keys(f"jobs/{job_id}/outputs/") if k["key"].endswith(".jpg")]
        out.append({"id": job_id, "title": job.get("title") or job.get("instruction", "")[:60] or "Edição",
                    "brand": job.get("brand"), "version": job.get("version", 1), "created": job.get("created"),
                    "state": status.get("state"), "message": status.get("message"),
                    "poster": storage.url_for(posters[0]) if posters else None})
    return {"jobs": out}


@app.get("/api/jobs/{job_id}", dependencies=[Depends(require_login)])
def get_job(job_id: str):
    job = storage.get_json(f"jobs/{job_id}/job.json")
    if not job:
        raise HTTPException(404, "Edição não encontrada")
    status = storage.get_json(f"jobs/{job_id}/status.json", {})
    result = {"job": job, "status": status, "plan": None, "outputs": []}
    if status.get("state") == "done":
        result["plan"] = storage.get_json(f"jobs/{job_id}/plan.json")
        for out in storage.get_json(f"jobs/{job_id}/outputs.json", []) or []:
            base = f"jobs/{job_id}/outputs/"
            result["outputs"].append(out | {"url": storage.url_for(base + out["file"]),
                                            "download": storage.url_for(base + out["file"], download_name=out["file"]),
                                            "poster_url": storage.url_for(base + out["poster"])})
    return result


# ---------------- página ----------------
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
