import subprocess
from pathlib import Path

import pytest

from made_editor.engine import captions, planner, render
from made_editor.engine.brands import list_brands, load_brand
from made_editor.engine.pipeline import run_job


@pytest.fixture(scope="module")
def take(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("in") / "take.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8",
                    "-f", "lavfi", "-i", "sine=f=440:d=8", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", str(path)], check=True)
    return path


def test_brands_load_in_order():
    assert [b["id"] for b in list_brands()][0] == "made-sports"
    assert load_brand("made-cast")["name"] == "MADE Cast"


def test_words_follow_the_edit():
    clips = [{"source": 0, "start": 5.0, "end": 7.0, "speed": 1.0}, {"source": 0, "start": 1.0, "end": 2.0, "speed": 1.0}]
    words = [{"w": "oi", "start": 5.5, "end": 5.8}, {"w": "fim", "start": 1.2, "end": 1.5}, {"w": "fora", "start": 3, "end": 3.3}]
    out = captions.map_words(clips, {0: words})
    assert [w["w"] for w in out] == ["oi", "fim"]
    assert out[0]["start"] == pytest.approx(0.5)
    assert out[1]["start"] == pytest.approx(2.2)


def test_sanitize_clamps_clips():
    analysis = {"sources": [{"index": 0, "info": {"duration": 10.0}}]}
    plan = {"summary": "", "suggestions": [], "videos": [{"title": "a", "hook_text": "", "captions": False,
            "music": False, "music_volume": 3, "outro": False,
            "clips": [{"source": 0, "start": 8, "end": 15, "speed": 9, "zoom": False, "text": ""},
                      {"source": 5, "start": 0, "end": 2, "speed": 1, "zoom": False, "text": ""}]}]}
    clean = planner.sanitize(plan, analysis)["videos"][0]
    assert clean["clips"] == [{"source": 0, "start": 8.0, "end": 10.0, "speed": 4.0, "zoom": False, "text": ""}]
    assert clean["music_volume"] == 1.0


def test_full_job_renders_every_format(take, tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("DISABLE_LOCAL_WHISPER", "1")
    request = {"brand": "made-sports", "formats": ["9:16", "1:1"], "duration": 5, "count": 1}
    result = run_job(request, [take], tmp_path / "w", tmp_path / "o")
    assert {o["format"] for o in result["outputs"]} == {"9:16", "1:1"}
    for o in result["outputs"]:
        info = render.media.probe(tmp_path / "o" / o["file"])
        assert (info.width, info.height) == render.FORMATS[o["format"]]
        assert 3 < info.duration < 7
