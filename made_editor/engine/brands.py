"""Kit de cada marca (cores, fontes, tom) + arquivos enviados pelo usuário (logo, vinheta, trilhas)."""
from __future__ import annotations

import json
from pathlib import Path

BRANDS_DIR = Path(__file__).resolve().parent.parent / "brands"


def list_brands() -> list[dict]:
    return sorted((json.loads(p.read_text()) for p in BRANDS_DIR.glob("*.json")), key=lambda b: b.get("order", 99))


def load_brand(brand_id: str) -> dict:
    path = BRANDS_DIR / f"{brand_id}.json"
    if not path.exists():
        raise ValueError(f"Marca desconhecida: {brand_id}")
    return json.loads(path.read_text())
