import os
import sys
import logging
from concurrent.futures import ThreadPoolExecutor
import subprocess
import asyncio
from pathlib import Path
from typing import List, Dict, Any, Optional
from backend.config import FFMPEG_PATH
from backend.pipeline.transcriber import get_audio_duration

logger = logging.getLogger(__name__)

# Ensure audioop compatibility for Python 3.13 / 3.14 (PEP 594)
try:
    import audioop_lts as audioop
    sys.modules['audioop'] = audioop
except ImportError:
    pass

try:
    from pydub import AudioSegment
    AudioSegment.converter = FFMPEG_PATH
    AudioSegment.ffmpeg = FFMPEG_PATH
    PYDUB_AVAILABLE = True
except Exception as pydub_err:
    logger.warning(f"Pydub import warning: {pydub_err}")
    PYDUB_AVAILABLE = False


def assemble_full_uzbek_audio(
    video_path: str,
    segments: List[Dict[str, Any]],
    output_audio_path: str,
    speech_gain: float = 2.0
) -> str:
    """
    Rapid In-Memory / Python Track Assembly:
    Creates a silent base track of exact video length and overlays
    all synthesized speech segments at their millisecond offsets.
    Avoids Windows CLI 8191-character limits ([WinError 206]).
    """
    total_duration_s = get_audio_duration(video_path)
    total_duration_ms = int((total_duration_s + 2.0) * 1000)

    logger.info(f"Assembling full Uzbek audio track (duration: {total_duration_s:.2f}s, segments: {len(segments)})...")

    # Bitta tayyor bufer (24 kHz, mono, 16 bit): gaplar o'z joyiga yoziladi. Ular bir-birining ustiga tushmaydi,
    # shuning uchun har gapda butun trekni qayta nusxalash (overlay) shart emas edi.
    rate = 24000
    buf = bytearray(int(total_duration_ms * rate / 1000) * 2)

    def _decode(seg):
        path = seg.get("speech_path")
        if not path or not os.path.exists(path):
            return None
        try:
            return AudioSegment.from_file(path).set_frame_rate(rate).set_channels(1).set_sample_width(2)
        except Exception as seg_err:
            logger.warning(f"Failed to decode segment: {seg_err}")
            return None

    cursor_ms = 0
    GAP_MS = 120
    ordered = sorted(segments, key=lambda x: float(x.get("start", 0.0)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for seg, seg_audio in zip(ordered, pool.map(_decode, ordered)):
            if seg_audio is None:
                continue
            wanted_ms = int(max(0, float(seg.get("start", 0.0))) * 1000)
            # Never overlap the previous voice: wait until it has finished
            start_ms = max(wanted_ms, cursor_ms)
            pos = int(start_ms * rate / 1000) * 2
            data = seg_audio.raw_data[:max(0, len(buf) - pos)]
            buf[pos:pos + len(data)] = data
            cursor_ms = start_ms + len(seg_audio) + GAP_MS
            seg["dub_start"] = round(start_ms / 1000.0, 2)
            seg["dub_lag"] = round((start_ms - wanted_ms) / 1000.0, 2)

    full_track = AudioSegment(data=bytes(buf), sample_width=2, frame_rate=rate, channels=1)
    full_track.export(output_audio_path, format="wav")
    logger.info(f"Uzbek vocal track exported: {output_audio_path} ({os.path.getsize(output_audio_path)} bytes)")
    return output_audio_path


def cleanup_temp_files(
    segments: List[Dict[str, Any]], 
    full_audio_path: str = None, 
    job_dir: Path = None
):
    """Prunes individual segment audio files and intermediate buffers after rendering."""
    for seg in segments:
        sp = seg.get("speech_path")
        if sp and os.path.exists(sp):
            try:
                os.remove(sp)
            except Exception:
                pass

    if full_audio_path and os.path.exists(full_audio_path):
        try:
            os.remove(full_audio_path)
        except Exception:
            pass

    if job_dir and os.path.exists(job_dir):
        for extra in ["filter_script.txt", "audio.compressed.mp3"]:
            extra_path = job_dir / extra
            if extra_path.exists():
                try:
                    os.remove(extra_path)
                except Exception:
                    pass



# ---------- O'zbekcha subtitr (videoga "kuydirilgan", har doim bir joyda, bir xil shriftda) ----------
SUB_FONT = os.getenv("SUB_FONT", "DejaVu Sans")
SUB_MAX_CHARS = 84  # bir ekranda ko'pi bilan ~2 qator


def subtitles_enabled() -> bool:
    return os.getenv("SUBTITLES", "on").lower() not in ("off", "0", "no")


def _probe_size(video_path: str):
    try:
        d, base = os.path.split(FFMPEG_PATH)
        probe = os.path.join(d, base.lower().replace("ffmpeg", "ffprobe")) if d else "ffprobe"
        out = subprocess.run([probe,
                              "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                              "-of", "csv=p=0:s=x", video_path], capture_output=True, text=True, timeout=30).stdout.strip()
        w, h = out.split("x")[:2]
        return int(w), int(h)
    except Exception:
        return 1280, 720


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{sec:05.2f}"


def _chunks(text: str, limit: int = SUB_MAX_CHARS):
    words, out, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > limit:
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out


def build_ass(segments: List[Dict[str, Any]], width: int, height: int, path: str) -> int:
    """Tarjima matnidan .ass subtitr fayli. Uzun gap ekranlarga bo'linadi (vaqt belgilar soniga qarab)."""
    short = min(width, height)
    fs = max(18, int(short * 0.048))
    margin_v = int(height * (0.06 if height > width else 0.05))
    margin_h = int(width * 0.08)
    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Uz,{SUB_FONT},{fs},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,"
        f"{max(2, fs // 12)},0,2,{margin_h},{margin_h},{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines, n = [], 0
    for seg in segments:
        text = (seg.get("translated_text") or "").replace("\n", " ").strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0))
        dur = float(seg.get("speech_duration") or 0) or (float(seg.get("end", start + 2)) - start)
        dur = max(0.8, dur)
        parts = _chunks(text)
        total = sum(len(p) for p in parts) or 1
        t = start
        for p in parts:
            d = dur * len(p) / total
            safe = p.replace("{", "(").replace("}", ")")
            lines.append(f"Dialogue: 0,{_ass_time(t)},{_ass_time(t + d)},Uz,,0,0,0,,{safe}")
            t += d
            n += 1
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")
    return n


def process_dubbed_video(
    video_path: str,
    segments: List[Dict[str, Any]],
    output_path: str,
    bg_volume: float = 0.08,
    speech_gain: float = 2.2,
    job_dir: Path = None
) -> str:
    """
    Zero-Reencoding Instant Video Muxing:
    1. Pre-assembles Uzbek speech track into full_uzbek_audio.wav.
    2. Runs 2-input FFmpeg with stream copy (-c:v copy -c:a aac) for < 2s muxing.
    3. Mixes background (0.08) and Uzbek voice (2.2) via amix filter.
    """
    # Guard against positional argument mismatch where job_dir is passed as speech_gain
    if isinstance(speech_gain, (Path, str)):
        try:
            speech_gain = float(speech_gain)
        except (ValueError, TypeError):
            job_dir = Path(speech_gain)
            speech_gain = 2.2

    try:
        bg_volume = float(bg_volume)
    except Exception:
        bg_volume = 0.08

    try:
        speech_gain = float(speech_gain)
    except Exception:
        speech_gain = 2.2

    logger.info(f"Instant muxing dubbed video (bg: {bg_volume*100:.0f}%, speech: {speech_gain}x gain)...")
    
    if not job_dir:
        job_dir = Path(output_path).parent

    valid_speech_segments = [
        s for s in segments 
        if s.get("speech_path") and os.path.exists(s["speech_path"])
    ]

    if not valid_speech_segments:
        logger.warning("No speech segments available. Copying original video.")
        cmd = [FFMPEG_PATH, "-y", "-i", video_path, "-c", "copy", output_path]
        subprocess.run(cmd, check=True)
        return output_path

    # Step 1: Pre-assemble audio in Python
    full_uzbek_audio_path = str(job_dir / "full_uzbek_audio.wav")
    assemble_full_uzbek_audio(video_path, valid_speech_segments, full_uzbek_audio_path, speech_gain=speech_gain)

    # Step 2: 2-Input FFmpeg Stream Copy Muxing
    # Original track: faint ambience in pauses, pushed almost to silence whenever the Uzbek voice speaks
    # Ikkala oqim bir xil format va chastotaga keltiriladi (aks holda sidechaincompress ba'zi ffmpeg'larda ishlamay,
    # ducking jimgina o'chib qolardi). Ovoz -16 LUFS ga tekislanadi, asl audio ovoz gapirganda pasayadi.
    fmt = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    filter_complex = (
        f"[1:a]highpass=f=70,loudnorm=I=-16:TP=-1.5:LRA=9,{fmt},asplit=2[voice][vsc];"
        f"[0:a]{fmt},volume=0.15[bg0];"
        f"[bg0][vsc]sidechaincompress=threshold=0.01:ratio=20:attack=5:release=400:makeup=1[bg];"
        f"[bg][voice]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
    )
    simple_filter = (
        f"[0:a]volume={min(bg_volume, 0.04)}[bg];[1:a]volume={speech_gain}[voice];"
        f"[bg][voice]amix=inputs=2:duration=first:dropout_transition=2[aout]"
    )

    # Subtitr: videoni qayta kodlash kerak (biroz sekinroq). Yiqilsa, subtitrsiz eski tez yo'lga o'tiladi.
    sub_ok = False
    if subtitles_enabled():
        try:
            w, h = _probe_size(video_path)
            sub_ok = build_ass(valid_speech_segments, w, h, str(Path(job_dir) / "subs.ass")) > 0
        except Exception as e:
            logger.warning(f"Subtitr tayyorlanmadi: {e}")
    sub_vcodec = ["libx264", "-preset", os.getenv("SUB_PRESET", "veryfast"), "-crf", "23", "-pix_fmt", "yuv420p"]

    def _cmd(flt, vcodec, subs=False):
        vmap = "0:v?"
        if subs:
            flt = flt + ";[0:v]ass=subs.ass[vout]"   # nisbiy yo'l: cwd=job_dir (Windows "C:" muammosidan qochish)
            vmap = "[vout]"
        out = os.path.abspath(output_path)
        c = [FFMPEG_PATH, "-y", "-i", os.path.abspath(video_path), "-i", os.path.abspath(full_uzbek_audio_path),
             "-filter_complex", flt, "-map", vmap, "-map", "[aout]", "-c:v"] + vcodec + \
            ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
        return c

    attempts = ([(filter_complex, sub_vcodec, True)] if sub_ok else []) + [
        (filter_complex, ["copy"], False),
        (simple_filter, ["copy"], False),
        (simple_filter, ["libx264", "-preset", "ultrafast"], False),
    ]
    last_err = ""
    for flt, vcodec, subs in attempts:
        res = subprocess.run(_cmd(flt, vcodec, subs), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             cwd=str(job_dir))
        if res.returncode == 0:
            break
        last_err = res.stderr[-400:]
        logger.warning(f"Mux attempt failed ({vcodec[0]}): {last_err}")
    else:
        raise RuntimeError(f"ffmpeg mux failed: {last_err}")

    logger.info(f"Dubbed video successfully generated in record time: {output_path} ({os.path.getsize(output_path)} bytes)")

    # Step 3: Cleanup segment temp files
    try:
        cleanup_temp_files(valid_speech_segments, full_uzbek_audio_path, job_dir)
    except Exception as cleanup_err:
        logger.warning(f"Cleanup non-critical: {cleanup_err}")

    return output_path

class AwaitableStr(str):
    def __await__(self):
        async def _async_self():
            return self
        return _async_self().__await__()

async def mux_dubbed_video(
    video_path: str,
    dubbed_audio: Any,
    output_path: Optional[str] = None,
    job_dir: Optional[Path] = None
) -> str:
    """
    Asynchronously muxes the dubbed speech track or segments with the original video.
    """
    import uuid
    from backend.config import OUTPUT_DIR, TEMP_DIR

    if output_path is None:
        output_path = str(OUTPUT_DIR / f"dubbed_{uuid.uuid4().hex[:8]}.mp4")

    if job_dir is None:
        job_dir = TEMP_DIR / f"mux_{uuid.uuid4().hex[:8]}"
        job_dir.mkdir(parents=True, exist_ok=True)
    job_dir = Path(job_dir)

    if isinstance(dubbed_audio, list):
        segments = dubbed_audio
    else:
        segments = []

    res_path = await asyncio.to_thread(
        process_dubbed_video,
        video_path,
        segments,
        output_path,
        0.08,
        2.2,
        job_dir
    )
    return AwaitableStr(res_path)

