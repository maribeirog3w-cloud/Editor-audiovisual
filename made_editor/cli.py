"""Uso local: python -m made_editor.cli --brand made-sports --instruction "..." take1.mp4 take2.mp4"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .engine.pipeline import run_job


def main() -> None:
    ap = argparse.ArgumentParser(description="Editor MADE (linha de comando)")
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--brand", default="made-sports")
    ap.add_argument("--instruction", default="")
    ap.add_argument("--formats", default="9:16")
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--fill", choices=["crop", "blur"], default="crop")
    ap.add_argument("--logo", type=Path)
    ap.add_argument("--outro", type=Path)
    ap.add_argument("--music", type=Path)
    ap.add_argument("--out", type=Path, default=Path("saida"))
    args = ap.parse_args()
    request = {"brand": args.brand, "instruction": args.instruction, "formats": args.formats.split(","),
               "duration": args.duration, "count": args.count, "fill": args.fill}
    result = run_job(request, args.inputs, args.out / "_work", args.out,
                     assets={"logo": args.logo, "outro": args.outro, "music": args.music},
                     progress=lambda m, p: print(f"[{p:4.0%}] {m}"))
    print(json.dumps({"plan": result["plan"], "outputs": result["outputs"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
