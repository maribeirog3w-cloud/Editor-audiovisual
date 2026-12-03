"""Servidor local para testes: `python dev.py` (usa as mesmas variáveis de ambiente do README)."""
import threading

import uvicorn

from made_editor import web
from made_editor.worker import process_job

web.dispatch = lambda job_id: threading.Thread(target=process_job, args=(job_id,), daemon=True).start()

if __name__ == "__main__":
    uvicorn.run(web.app, host="0.0.0.0", port=8000)
