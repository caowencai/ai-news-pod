from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import subprocess
from pathlib import Path

from pipeline.models import AppConfig, Segment

log = logging.getLogger(__name__)

_SENT_RE = re.compile(r"(?<=[。！？；!?;])")


class TTSError(Exception):
    pass


def split_for_tts(text: str, max_chars: int = 180) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    sentences = [s.strip() for s in _SENT_RE.split(text) if s.strip()]
    chunks: list[str] = []
    cur = ""
    for s in sentences:
        while len(s) > max_chars:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(s[:max_chars])
            s = s[max_chars:]
        if len(cur) + len(s) <= max_chars:
            cur += s
        else:
            if cur:
                chunks.append(cur)
            cur = s
    if cur:
        chunks.append(cur)
    return chunks


async def _edge_save(text: str, voice: str, rate: str, out_path: Path,
                     communicate_cls=None) -> None:
    if communicate_cls is None:
        import edge_tts
        communicate_cls = edge_tts.Communicate
    comm = communicate_cls(text, voice, rate=rate)
    await comm.save(str(out_path))


async def synth_text(text: str, voice: str, rate: str, out_path: Path, *,
                     communicate_cls=None, retries: int = 4) -> None:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for attempt in range(retries):
        try:
            await _edge_save(text, voice, rate, out_path, communicate_cls)
            if out_path.exists() and out_path.stat().st_size > 0:
                return
            raise TTSError("empty audio file")
        except Exception as exc:  # noqa: BLE001
            last = exc
            log.warning("TTS failed for %s (attempt %d/%d): %s",
                        out_path.name, attempt + 1, retries, exc)
            await asyncio.sleep(2 * (attempt + 1))
    raise TTSError(f"TTS failed after {retries} attempts: {last}") from last


def _run(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd[:6])}...\n"
                           f"{proc.stderr[-500:]}")
    return proc


def make_silence(path: Path, seconds: float) -> None:
    _run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
          "-t", f"{seconds:.3f}", "-c:a", "libmp3lame", "-b:a", "48k", str(path)])


def probe_duration(path: Path) -> float:
    proc = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(path)], timeout=60)
    try:
        return float(proc.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"cannot parse duration: {proc.stdout!r}") from exc


def probe_stream(path: Path) -> dict:
    proc = _run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=sample_rate,channels",
                 "-of", "json", str(path)], timeout=60)
    streams = json.loads(proc.stdout).get("streams") or [{}]
    return streams[0]


def build_audio(segments: list[Segment], out_mp3: Path, cfg: AppConfig,
                work_dir: Path, *, synth=synth_text, log=log) -> float:
    """Synthesize all segments and concatenate into one MP3. Returns duration (s)."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_mp3 = Path(out_mp3)
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    tts_cfg = cfg.tts
    voices = {"A": tts_cfg["voice_a"], "B": tts_cfg["voice_b"]}
    rate = tts_cfg.get("rate", "+5%")

    sil_gap = work_dir / "sil_gap.mp3"
    sil_section = work_dir / "sil_section.mp3"
    make_silence(sil_gap, 0.35)
    make_silence(sil_section, 1.2)

    concat_entries: list[Path] = []
    idx = 0
    prev_section = None
    for seg in segments:
        if prev_section is not None and seg.section != prev_section:
            concat_entries.append(sil_section)
        elif concat_entries:
            concat_entries.append(sil_gap)
        prev_section = seg.section
        voice = voices.get(seg.speaker, voices["A"])
        for chunk in split_for_tts(seg.text):
            idx += 1
            part = work_dir / f"part_{idx:04d}.mp3"
            try:
                res = synth(chunk, voice, rate, part)
                if inspect.isawaitable(res):
                    asyncio.run(res)
                if not part.exists() or part.stat().st_size == 0:
                    raise TTSError("synth produced no file")
            except Exception as exc:  # noqa: BLE001
                log.warning("segment %d failed, inserting silence: %s", idx, exc)
                est = max(0.8, len(chunk) / 4.5)
                make_silence(part, est)
            concat_entries.append(part)

    if not concat_entries:
        raise TTSError("no audio segments to build")

    list_file = work_dir / "concat.txt"
    list_file.write_text("".join(f"file '{p.resolve()}'\n" for p in concat_entries),
                         encoding="utf-8")

    def encode(bitrate: str, target: Path) -> None:
        base = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file)]
        tail = ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", bitrate,
                "-id3v2_version", "3", str(target)]
        try:
            _run(base + ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"] + tail)
        except RuntimeError:
            # loudnorm can assert on all-silence input; fall back to plain encode
            _run(base + tail)

    encode(tts_cfg.get("bitrate", "40k"), out_mp3)
    max_bytes = int(tts_cfg.get("max_bytes", 20_000_000))
    if out_mp3.stat().st_size > max_bytes:
        log.warning("audio %d bytes exceeds max %d, re-encoding at %s",
                    out_mp3.stat().st_size, max_bytes, tts_cfg.get("fallback_bitrate", "32k"))
        encode(tts_cfg.get("fallback_bitrate", "32k"), out_mp3)
    return probe_duration(out_mp3)
