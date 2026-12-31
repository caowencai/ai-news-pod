import subprocess
from pathlib import Path

from pipeline.config import load_config
from pipeline.models import Segment
from pipeline.tts import (TTSError, build_audio, probe_duration, probe_stream,
                          split_for_tts)


def _fake_syncer(duration=0.5, fail_first=False, state=None):
    state = state if state is not None else {"n": 0}

    def synth(text, voice, rate, out_path):
        state["n"] += 1
        if fail_first and state["n"] == 1:
            raise TTSError("boom")
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=24000",
                        "-t", str(duration), "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k",
                        str(out_path)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return synth


def test_split_for_tts_respects_max_chars_and_punctuation():
    text = "第一句。第二句！第三句？" + "很长的句子" * 30 + "。"
    chunks = split_for_tts(text, max_chars=50)
    assert all(len(c) <= 50 for c in chunks)
    assert "".join(chunks) == text


def test_build_audio_concatenates_and_reports_duration(tmp_path):
    cfg = load_config("pipeline/config/sources.yaml")
    segs = [Segment("A", "第一句。", "intro"), Segment("B", "第二句。", "ai_tech")]
    out = tmp_path / "ep.mp3"
    dur = build_audio(segs, out, cfg, tmp_path / "work", synth=_fake_syncer())
    assert out.exists()
    assert 1.5 <= dur <= 5.0
    st = probe_stream(out)
    assert st["sample_rate"] == "24000" and st["channels"] == 1
    assert abs(probe_duration(out) - dur) < 0.1


def test_build_audio_placeholder_on_segment_failure(tmp_path):
    cfg = load_config("pipeline/config/sources.yaml")
    segs = [Segment("A", "第一句。", "intro"), Segment("B", "第二句。", "intro")]
    out = tmp_path / "ep.mp3"
    dur = build_audio(segs, out, cfg, tmp_path / "work", synth=_fake_syncer(fail_first=True))
    assert out.exists() and dur > 0.5


def test_build_audio_downgrades_bitrate_over_limit(tmp_path):
    cfg = load_config("pipeline/config/sources.yaml")
    cfg.tts["max_bytes"] = 3000
    cfg.tts["fallback_bitrate"] = "16k"
    segs = [Segment("A", "第一句。", "intro")]
    out = tmp_path / "ep.mp3"
    build_audio(segs, out, cfg, tmp_path / "work", synth=_fake_syncer(duration=1.5))
    # 16kbps mono for ~1.5s ≈ 3KB; 40kbps would be ~7.5KB
    assert out.stat().st_size < 5000
