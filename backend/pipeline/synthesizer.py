import os
import asyncio
import logging
import subprocess
from pathlib import Path
from typing import List, Dict, Any, Optional
import edge_tts
from backend.config import FFMPEG_PATH
from backend.pipeline.transcriber import get_audio_duration

logger = logging.getLogger(__name__)

VOICES = {
    "male": "uz-UZ-SardorNeural",
    "female": "uz-UZ-MadinaNeural"
}

# High-throughput semaphore for Edge-TTS synthesis (6 concurrent streams)
TTS_SEMAPHORE = asyncio.Semaphore(6)
MAX_SPEEDUP = 1.3
SLOT_GAP = 0.15  # breathing room kept before the next sentence

TRIM_FILTER = ("silenceremove=start_periods=1:start_duration=0:start_threshold=-45dB,areverse,"
               "silenceremove=start_periods=1:start_duration=0:start_threshold=-45dB,areverse")


def _ffmpeg_replace(input_audio: str, filter_str: str) -> bool:
    """ffmpeg filtri bilan faylni joyida almashtiradi. Muvaffaqiyatsiz bo'lsa asl fayl tegmaydi."""
    temp_output = input_audio + ".tmp.mp3"
    try:
        subprocess.run([FFMPEG_PATH, "-y", "-i", input_audio, "-filter:a", filter_str, "-vn", temp_output],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if os.path.exists(temp_output) and os.path.getsize(temp_output) > 800:
            os.replace(temp_output, input_audio)
            return True
    except Exception as e:
        logger.warning(f"ffmpeg filter '{filter_str[:30]}' non-critical warning: {e}")
    if os.path.exists(temp_output):
        try:
            os.remove(temp_output)
        except Exception:
            pass
    return False


def speed_adjust_audio(input_audio: str, target_max_duration: float) -> float:
    """
    1) Edge-TTS har gap boshi/oxiriga qo'shgan sukutni kesadi (gaplar orasidagi "bo'sh joy" kamayadi, tezlashtirish kamroq kerak bo'ladi).
    2) Hali ham ajratilgan vaqtdan uzun bo'lsa, atempo bilan MAX_SPEEDUP gacha tezlashtiradi.
    """
    current_duration = get_audio_duration(input_audio)
    if current_duration <= 0:
        return current_duration
    if _ffmpeg_replace(input_audio, TRIM_FILTER):
        trimmed = get_audio_duration(input_audio)
        if trimmed > 0.2:
            current_duration = trimmed
    if target_max_duration <= 0:
        return current_duration

    if current_duration > (target_max_duration * 1.05):
        speedup_factor = min(MAX_SPEEDUP, max(1.05, current_duration / target_max_duration))
        if _ffmpeg_replace(input_audio, f"atempo={speedup_factor:.2f}"):
            new_duration = get_audio_duration(input_audio)
            logger.info(f"Speed aligned: {current_duration:.2f}s -> {new_duration:.2f}s (target: {target_max_duration:.2f}s, {speedup_factor:.2f}x)")
            return new_duration
    return current_duration


def _azure_tts_sync(text: str, voice: str, out_file: str) -> bool:
    """Edge-TTS 403 bersa zaxira: Azure Speech (bepul reja, o'sha uz-UZ ovozlari). AZURE_SPEECH_KEY/REGION kerak."""
    key, region = os.getenv("AZURE_SPEECH_KEY", "").strip(), os.getenv("AZURE_SPEECH_REGION", "").strip()
    if not key or not region:
        return False
    import requests
    from xml.sax.saxutils import escape
    ssml = f"<speak version='1.0' xml:lang='uz-UZ'><voice name='{voice}'>{escape(text)}</voice></speak>"
    r = requests.post(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1", data=ssml.encode("utf-8"), timeout=60,
                      headers={"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
                               "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3", "User-Agent": "tilmochbek"})
    if r.status_code == 200 and r.content:
        with open(out_file, "wb") as f:
            f.write(r.content)
        return True
    logger.warning(f"Azure TTS HTTP {r.status_code}")
    return False


async def synthesize_segment_worker(idx: int, seg: Dict[str, Any], voice: str, job_dir: Path) -> Dict[str, Any]:
    """Concurrent worker for synthesizing a single segment with retry and speed sync."""
    text_to_speak = (seg.get("tts_text") or seg.get("translated_text") or "").strip()
    if not text_to_speak:
        return {
            **seg,
            "speech_path": None,
            "speech_duration": 0.0
        }

    out_file = str(job_dir / f"speech_{idx}.mp3")
    target_duration = max(0.8, float(seg.get("slot", float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))))

    async with TTS_SEMAPHORE:
        for attempt in range(3):
            try:
                communicate = edge_tts.Communicate(text_to_speak, voice)
                await communicate.save(out_file)
                if os.path.exists(out_file) and os.path.getsize(out_file) > 0:
                    # Run speed alignment asynchronously in thread pool to not block event loop
                    final_duration = await asyncio.to_thread(speed_adjust_audio, out_file, target_duration)
                    return {
                        **seg,
                        "speech_path": out_file,
                        "speech_duration": round(final_duration, 2)
                    }
            except Exception as e:
                backoff = 0.5 * (attempt + 1)
                logger.warning(f"Edge-TTS attempt {attempt + 1} for segment {idx} failed: {e}. Retrying in {backoff}s...")
                await asyncio.sleep(backoff)

    try:
        if await asyncio.to_thread(_azure_tts_sync, text_to_speak, voice, out_file) and os.path.getsize(out_file) > 0:
            final_duration = await asyncio.to_thread(speed_adjust_audio, out_file, target_duration)
            return {**seg, "speech_path": out_file, "speech_duration": round(final_duration, 2)}
    except Exception as e:
        logger.warning(f"Azure TTS fallback failed for segment {idx}: {e}")
    logger.error(f"Edge-TTS failed for segment {idx} after 3 attempts.")
    return {
        **seg,
        "speech_path": None,
        "speech_duration": 0.0
    }

async def synthesize_uzbek_speech(
    segments: List[Dict[str, Any]], 
    job_dir: Path, 
    voice_gender: str = "male"
) -> List[Dict[str, Any]]:
    """
    High-Throughput Concurrent Edge-TTS Voice Generation:
    Synthesizes multiple segments in parallel (Semaphore=6) with instant dynamic duration sync.
    """
    voice = VOICES.get(voice_gender.lower(), VOICES["male"])
    logger.info(f"Synthesizing Uzbek speech concurrently (Semaphore=6) using '{voice}' for {len(segments)} segments...")

    # Each sentence may use the time up to the start of the next one (not only its own window)
    segments = [dict(seg) for seg in segments]
    for i, seg in enumerate(segments):
        own = float(seg.get("end", 0.0)) - float(seg.get("start", 0.0))
        nxt = float(segments[i + 1]["start"]) if i + 1 < len(segments) else float(seg.get("end", 0.0)) + 3.0
        seg["slot"] = round(max(own, nxt - float(seg.get("start", 0.0)) - SLOT_GAP), 2)

    tasks = [
        synthesize_segment_worker(idx, seg, voice, job_dir)
        for idx, seg in enumerate(segments)
    ]

    synthesized_segments = await asyncio.gather(*tasks)
    success_count = len([s for s in synthesized_segments if s.get("speech_path")])
    logger.info(f"Rapid synthesis completed: {success_count}/{len(segments)} speech files aligned.")
    return list(synthesized_segments)

async def synthesize_voice_track(
    segments: List[Dict[str, Any]], 
    voice_gender: str = "male", 
    job_dir: Optional[Path] = None
) -> List[Dict[str, Any]]:
    """
    High-Throughput voice track synthesizer for benchmark and pipeline execution.
    """
    import uuid
    from backend.config import TEMP_DIR

    if job_dir is None:
        job_dir = TEMP_DIR / f"tts_{uuid.uuid4().hex[:8]}"
    job_dir = Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)

    return await synthesize_uzbek_speech(segments, job_dir, voice_gender)

