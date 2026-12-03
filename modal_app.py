"""Publicação no Modal: `modal deploy modal_app.py` cria o site e o motor de edição.

- web:     o site (página + API). Liga sob demanda e desliga sozinho quando ninguém está usando.
- process: o motor que edita. Cada edição liga uma máquina de 8 núcleos só durante o trabalho.
Segredos (chaves) ficam no Secret "editor-made" do Modal; veja o README.
"""
import modal

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "fonts-inter", "fontconfig")
    .pip_install("fastapi[standard]==0.115.12", "boto3>=1.38", "anthropic>=2.16,<3", "httpx>=0.28",
                 "numpy>=2.0", "faster-whisper>=1.1")
    # Baixa o modelo de transcrição uma vez, na montagem da imagem, para não baixar a cada edição.
    .run_commands("python -c \"from faster_whisper import WhisperModel; "
                  "WhisperModel('large-v3-turbo', device='cpu', compute_type='int8')\"")
    .add_local_dir("made_editor", "/root/made_editor")
)

app = modal.App("editor-made")
secrets = [modal.Secret.from_name("editor-made")]


@app.function(image=image, secrets=secrets, cpu=8.0, memory=16384, timeout=3 * 60 * 60)
def process(job_id: str) -> None:
    from made_editor.worker import process_job

    process_job(job_id)


@app.function(image=image, secrets=secrets, scaledown_window=300)
@modal.concurrent(max_inputs=50)
@modal.asgi_app()
def web():
    from made_editor import web as site

    site.dispatch = lambda job_id: process.spawn(job_id)
    return site.app
