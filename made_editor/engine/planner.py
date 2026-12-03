"""Transforma o pedido em texto + a análise dos takes num plano de montagem (lista de cortes)."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

MODEL = "claude-opus-5-5"

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "suggestions": {"type": "array", "items": {"type": "string"}},
        "videos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "hook_text": {"type": "string"},
                    "clips": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source": {"type": "integer"},
                                "start": {"type": "number"},
                                "end": {"type": "number"},
                                "speed": {"type": "number"},
                                "zoom": {"type": "boolean"},
                                "text": {"type": "string"},
                            },
                            "required": ["source", "start", "end", "speed", "zoom", "text"],
                            "additionalProperties": False,
                        },
                    },
                    "captions": {"type": "boolean"},
                    "music": {"type": "boolean"},
                    "music_volume": {"type": "number"},
                    "outro": {"type": "boolean"},
                },
                "required": ["title", "hook_text", "clips", "captions", "music", "music_volume", "outro"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "suggestions", "videos"],
    "additionalProperties": False,
}

SYSTEM = """Você é o editor de vídeo das marcas MADE (MADE Sports, MADE Studio, MADE Cast) do Marcio.
Você recebe a análise de takes brutos (trechos com tempo, nota de movimento/volume, fala transcrita e
alguns quadros) e o pedido do Marcio em português. Sua tarefa é devolver o plano de montagem em JSON.

Regras de montagem para reter a atenção em Reels/Shorts/TikTok:
- Os 2 primeiros segundos decidem tudo: abra com o momento de maior impacto (ação, chegada, fala forte),
  não com o começo cronológico. Se fizer sentido, use hook_text curto (até 6 palavras) na tela.
- Cortes curtos no início (0,8 a 2 s), podendo alongar depois. Nada parado, nada de silêncio morto.
- Varie ângulos/takes; evite dois cortes seguidos do mesmo plano quase igual.
- Use speed < 1 (ex.: 0.5) só em momentos de pico para câmera lenta; speed 1 no resto. zoom=true dá um
  "punch-in" leve para enfatizar.
- Em falas, corte no fim das frases, nunca no meio de uma palavra; remova hesitações e pausas.
- Termine com um momento forte ou uma frase que convide a assistir de novo/seguir; outro=true coloca a
  vinheta da marca no final.
- Respeite a duração pedida. Se não houver, use a duração padrão da marca.
- Se o pedido pedir vários cortes (ex.: "5 cortes"), devolva um item em videos para cada um, sem repetir
  os mesmos trechos entre eles.
- start/end são segundos dentro do take indicado em source; pode usar só parte de um trecho.
- text (por corte) é um texto opcional na tela; deixe "" na maioria dos cortes.
- captions=true quando houver fala relevante; para takes só de ação sem fala, false.
- music=true quando houver trilha disponível e o vídeo não depender da fala; music_volume entre 0.1 e 1.
- summary: explique em 2 a 4 frases, em português simples, o que você montou e por quê.
- suggestions: 2 a 4 ideias práticas para as próximas gravações ou versões (ganchos, takes que faltaram,
  roteiro), específicas para este material.
"""


def _segments_table(analysis: dict) -> str:
    lines = []
    for src in analysis["sources"]:
        info = src["info"]
        lines.append(f"\n## Take {src['index']} ({src['name']}): {info['duration']:.1f}s, "
                     f"{info['width']}x{info['height']}, áudio={'sim' if info['has_audio'] else 'não'}")
        lines.append("id | início | fim | movimento | volume | silêncio | fala")
        for s in src["segments"]:
            speech = s["speech"][:160]
            lines.append(f"{s['id']} | {s['start']:.2f} | {s['end']:.2f} | {s['motion']:.2f} | "
                         f"{s['loudness']:.2f} | {s['silent']:.2f} | {speech}")
    return "\n".join(lines)


def build_prompt(analysis: dict, request: dict, brand: dict, assets: dict,
                 previous_plan: dict | None = None, feedback: str = "") -> list[dict]:
    content: list[dict] = []
    for src in analysis["sources"]:
        for fr in src.get("frames", []):
            path = Path(fr["path"])
            if not path.exists():
                continue
            content.append({"type": "text", "text": f"Quadro do trecho {fr['segment']} (take {src['index']}, {fr['t']}s):"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": base64.b64encode(path.read_bytes()).decode()}})
    duration = request.get("duration") or brand.get("default_duration", 30)
    text = [
        f"Marca: {brand['name']}. Tom da marca: {brand.get('tone', '')}",
        f"Formatos de saída: {', '.join(request.get('formats', ['9:16']))}.",
        f"Duração alvo por vídeo: cerca de {duration} segundos.",
        f"Trilha disponível: {'sim' if assets.get('music') else 'não'}. "
        f"Vinheta disponível: {'sim' if assets.get('outro') else 'não'}.",
        "",
        "Pedido do Marcio:",
        request.get("instruction", "").strip() or "(sem instruções; faça o melhor vídeo curto possível)",
        "",
        "# Análise dos takes",
        _segments_table(analysis),
    ]
    if previous_plan:
        text += ["", "# Plano da versão anterior", json.dumps(previous_plan, ensure_ascii=False),
                 "", "# Ajustes pedidos pelo Marcio nesta versão", feedback.strip()]
    content.append({"type": "text", "text": "\n".join(text)})
    return [{"role": "user", "content": content}]


def plan_with_claude(analysis: dict, request: dict, brand: dict, assets: dict,
                     previous_plan: dict | None = None, feedback: str = "") -> dict:
    import anthropic

    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=32000,
        system=SYSTEM,
        thinking={"type": "adaptive"},
        output_config={"effort": "high",
                       "format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=build_prompt(analysis, request, brand, assets, previous_plan, feedback),
    ) as stream:
        message = stream.get_final_message()
    if message.stop_reason == "refusal":
        raise RuntimeError("A IA recusou montar este vídeo. Tente reformular o pedido.")
    if message.stop_reason == "max_tokens":
        raise RuntimeError("O plano ficou grande demais. Peça menos cortes por vez.")
    text = next(b.text for b in message.content if b.type == "text")
    return json.loads(text)


def plan_heuristic(analysis: dict, request: dict, brand: dict, assets: dict, **_) -> dict:
    """Plano sem IA: pega os trechos de maior energia, abre com o melhor e mantém a ordem no resto."""
    duration = float(request.get("duration") or brand.get("default_duration", 30))
    count = max(1, int(request.get("count") or 1))
    pool = sorted((dict(s, source=src["index"]) for src in analysis["sources"] for s in src["segments"]),
                  key=lambda s: -s["score"])
    used: set[str] = set()
    videos = []
    has_speech = any(src["transcript"]["words"] for src in analysis["sources"])
    for n in range(count):
        picked, total = [], 0.0
        for seg in pool:
            if seg["id"] in used:
                continue
            length = min(seg["end"] - seg["start"], 2.5 if not picked else 3.5, duration - total)
            if length < 0.8:
                continue
            picked.append((seg, length))
            used.add(seg["id"])
            total += length
            if total >= duration * 0.95:
                break
        if not picked:
            break
        hook, rest = picked[0], sorted(picked[1:], key=lambda p: (p[0]["source"], p[0]["start"]))
        clips = []
        for seg, length in [hook, *rest]:
            mid = (seg["start"] + seg["end"]) / 2
            start = max(seg["start"], mid - length / 2)
            clips.append({"source": seg["source"], "start": round(start, 2), "end": round(start + length, 2),
                          "speed": 1.0, "zoom": False, "text": ""})
        videos.append({"title": f"Corte {n + 1}", "hook_text": "", "clips": clips, "captions": has_speech,
                       "music": bool(assets.get("music")), "music_volume": 0.6 if not has_speech else 0.2,
                       "outro": bool(assets.get("outro"))})
    return {"summary": "Montagem automática sem IA: escolhi os trechos com mais movimento e som, abrindo "
                       "com o mais forte.",
            "suggestions": ["Configure a chave da Anthropic para a montagem seguir o seu pedido em texto."],
            "videos": videos}


def sanitize(plan: dict, analysis: dict) -> dict:
    durations = {s["index"]: s["info"]["duration"] for s in analysis["sources"]}
    for video in plan.get("videos", []):
        clean = []
        for c in video.get("clips", []):
            src = int(c.get("source", -1))
            if src not in durations:
                continue
            start = max(0.0, float(c["start"]))
            end = min(durations[src], float(c["end"]))
            if end - start < 0.3:
                continue
            speed = float(c.get("speed") or 1.0)
            clean.append({**c, "source": src, "start": round(start, 3), "end": round(end, 3),
                          "speed": min(4.0, max(0.25, speed))})
        video["clips"] = clean
        video["music_volume"] = min(1.0, max(0.0, float(video.get("music_volume", 0.5))))
    plan["videos"] = [v for v in plan.get("videos", []) if v["clips"]]
    if not plan["videos"]:
        raise RuntimeError("Não consegui montar nenhum vídeo com esses takes.")
    return plan


def make_plan(analysis: dict, request: dict, brand: dict, assets: dict,
              previous_plan: dict | None = None, feedback: str = "") -> dict:
    plan = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            plan = plan_with_claude(analysis, request, brand, assets, previous_plan, feedback)
        except Exception as exc:  # noqa: BLE001 - sem IA ainda entregamos um vídeo
            import anthropic

            reason = ("a chave ANTHROPIC_API_KEY foi recusada; confira o segredo editor-made no Modal"
                      if isinstance(exc, anthropic.AuthenticationError) else f"{type(exc).__name__}: {exc}")
            print(f"Planejamento com IA falhou: {exc}")
            plan = plan_heuristic(analysis, request, brand, assets)
            plan["summary"] = (f"Atenção: a IA não pôde montar este vídeo ({reason}). "
                               "Fiz uma montagem automática pelos trechos com mais movimento e som.")[:600]
    if plan is None:
        plan = plan_heuristic(analysis, request, brand, assets)
    return sanitize(plan, analysis)
