"""Usage:  python transkript.py "https://youtu.be/XXXX"
Saves transkript_<id>.txt (timestamps, English + Uzbek) next to this file. Send that txt to Claude."""
import sys, re, uuid, shutil, asyncio
from pathlib import Path
from backend.config import TEMP_DIR, GROQ_API_KEY
from backend.pipeline.downloader import download_youtube_audio
from backend.pipeline.transcriber import transcribe_audio
from backend.pipeline.translator import translate_segments

def fmt(s):
    s = int(s); return f"{s//60:02d}:{s%60:02d}"

def main(url):
    job = TEMP_DIR / f"tr_{uuid.uuid4().hex[:8]}"; job.mkdir(parents=True, exist_ok=True)
    try:
        info = download_youtube_audio(url, job)
        segs = transcribe_audio(info["audio_path"], GROQ_API_KEY)
        uz = list(translate_segments(segs, "uz"))
        vid = re.sub(r"[^A-Za-z0-9_-]", "", url.split("/")[-1].split("?")[0].split("v=")[-1])[:20] or "video"
        out = Path(__file__).parent / f"transkript_{vid}.txt"
        with open(out, "w", encoding="utf-8") as f:
            f.write(f"SARLAVHA: {info.get('title')}\nDAVOMIYLIGI: {info.get('duration')} s\n\n")
            f.write("=== INGLIZCHA (asl) ===\n")
            for s in segs: f.write(f"[{fmt(s['start'])}] {s['text'].strip()}\n")
            f.write("\n=== O'ZBEKCHA (tarjima) ===\n")
            for s in uz: f.write(f"[{fmt(s['start'])}] {(s.get('translated_text') or '').strip()}\n")
        print("TAYYOR:", out)
    finally:
        shutil.rmtree(job, ignore_errors=True)

if __name__ == "__main__":
    if len(sys.argv) < 2: sys.exit('python transkript.py "<YouTube havola>"')
    main(sys.argv[1])
