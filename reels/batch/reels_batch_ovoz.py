#!/usr/bin/env python3
"""2-10 reelslarga ElevenLabs ovozini qo'shadi. Ishlatish: python reels_batch_ovoz.py --out <papka> [raqamlar...]
Kerak: batch/reelNN_video.mp4 (ovozsiz animatsiya), .env da ELEVENLABS_API_KEY."""
import sys, os, argparse, tempfile, shutil
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent))
import reels_yasash as ry, ovoz_qosh as ov
from reels_data import R
START = dict(hook=.3, promise=5.2, i1=10.8, i2=16.8, i3=22.8, re=28.8, p2=34.9, cta=44.9)
END = dict(hook=4.9, promise=10.4, i1=16.4, i2=22.4, i3=28.4, re=34.4, p2=44.1, cta=53.3)
def lines_for(s):
    sc = [("hook", s["hook"]["say"]), ("promise", s["promise"]["say"])] + [(f"i{k+1}", it["say"]) for k, it in enumerate(s["items"])] + [("re", s["rehook"]["say"]), ("p2", s["p2"]["say"]), ("cta", s["cta"]["say"])]
    return [(START[k], t, END[k]) for k, t in sc]
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("nums", nargs="*", type=int); ap.add_argument("--out", required=True); a = ap.parse_args()
    ov.load_env(); key = os.environ.get("ELEVENLABS_API_KEY") or sys.exit("ELEVENLABS_API_KEY yo'q")
    ffmpeg, ffprobe = ry.find_tool("ffmpeg"), ry.find_tool("ffprobe")
    voice = ov.pick_voice(key); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    for n in (a.nums or sorted(R)):
        src = HERE / f"reel{n:02d}_video.mp4"
        if not src.exists(): print("yo'q:", src); continue
        tmp = Path(tempfile.mkdtemp(prefix="rb_"))
        try: ov.build(ffmpeg, ffprobe, key, voice, src, lines_for(R[n]), out / f"Reel_{n:02d}.mp4", tmp)
        finally: shutil.rmtree(tmp, ignore_errors=True)
if __name__ == "__main__": main()
