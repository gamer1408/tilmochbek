#!/usr/bin/env python3
"""1-Reels uchun ElevenLabs o'zbekcha ovoz: reel01_A.mp4 va reel01_C.mp4 ga ovoz qo'shadi.

Kalit loyiha ildizidagi .env faylida bo'lishi kerak:  ELEVENLABS_API_KEY=sk_...
Ixtiyoriy: ELEVENLABS_VOICE_ID=...   ELEVENLABS_MODEL=eleven_v3
Ishga tushirish:  python ovoz_qosh.py      (yoki ovoz_qosh.bat)
Natija: reel01/reel01_A_ovoz.mp4, reel01/reel01_C_ovoz.mp4 (reel01_yigish.py ularni o'zi ishlatadi)
"""
import os, sys, json, subprocess, shutil, tempfile, urllib.request, urllib.error
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reels_yasash as ry

# (boshlanish soniyasi, matn, oynaning oxiri)
A_LINES = [
    (0.3, "Tasavvur qiling. Dunyoning eng yaxshi darsi telefoningizda. Lekin siz uni tushunmaysiz.", 4.9),
    (5.2, "Oxirigacha ko'ring. Uchta bepul dars manbasi, va ularni o'zbekcha tinglashning eng oson yo'li.", 10.4),
    (10.8, "Birinchi. MIT OpenCourseWare. Darslar ochiq va bepul.", 16.4),
    (16.8, "Ikkinchi. Khan Academy. Matematika, fizika, iqtisod bo'yicha bepul darslar.", 22.4),
    (22.8, "Uchinchi. Harvard CS50. Dasturlashni noldan o'rgatadi.", 28.4),
    (28.8, "Lekin bularning hammasida bitta muammo bor. Ular inglizcha. Yechimi, ikki daqiqa. Hozir ko'rsataman.", 34.4),
]
C_LINES = [
    (0.4, "Qaysi darsni o'zbekcha tinglamoqchisiz? Izohga DARS deb yozing. Birinchi video bepul.", 8.8),
]


def load_env():
    for p in (HERE.parent / ".env", HERE / ".env"):
        if p.exists():
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if ln and not ln.startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def api(path, key, body=None):
    req = urllib.request.Request("https://api.elevenlabs.io" + path, headers={"xi-api-key": key, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def pick_voice(key):
    vid = os.environ.get("ELEVENLABS_VOICE_ID") or "PeOPTWWFZPTZROSwEKoV"
    if vid:
        return vid
    for q in ("/v1/shared-voices?language=uz&gender=male&page_size=10", "/v1/shared-voices?language=uz&page_size=10"):
        try:
            data = json.loads(api(q, key))
            vs = data.get("voices") or []
            if vs:
                v = vs[0]
                print("Ovoz tanlandi:", v.get("name"), "(boshqasi uchun .env ga ELEVENLABS_VOICE_ID yozing)")
                return v["voice_id"]
        except Exception as e:
            print("ovoz qidirish:", e)
    sys.exit("O'zbekcha ovoz topilmadi. elevenlabs.io saytida o'zbek ovozini tanlab, uning ID sini .env ga ELEVENLABS_VOICE_ID= qilib yozing.")


def tts(key, voice, text, out, prev="", nxt=""):
    import re
    text = re.sub(r"(?<=[oOgG])['’ʼ]", "\u02bb", text).replace("'", "\u02bc")
    models = [os.environ["ELEVENLABS_MODEL"]] if os.environ.get("ELEVENLABS_MODEL") else ["eleven_v4", "eleven_v3"]
    err = None
    for m in models:
        try:
            audio = api(f"/v1/text-to-speech/{voice}?output_format=mp3_44100_128", key,
                        {"text": text, "model_id": m, **({"previous_text": prev} if prev and m not in ("eleven_v3", "eleven_v4") else {}), **({"next_text": nxt} if nxt and m not in ("eleven_v3", "eleven_v4") else {}), "language_code": "uz", "voice_settings": {"stability": 0.5, "similarity_boost": 0.85, "style": 0.2, "speed": 1.05}})
            out.write_bytes(audio)
            return
        except urllib.error.HTTPError as e:
            err = f"{m}: HTTP {e.code} {e.read()[:200]!r}"
            print("  urinish bo'lmadi:", err)
    sys.exit("ElevenLabs ovoz bermadi. " + str(err))


def dur(ffprobe, p):
    return float(subprocess.check_output([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)], text=True).strip())


def build(ffmpeg, ffprobe, key, voice, video, lines, out, tmp):
    inputs, filt, labels = [], [], []
    for i, (start, text, end) in enumerate(lines):
        mp3 = tmp / f"{video.stem}_{i}.mp3"
        tts(key, voice, text, mp3, lines[i-1][1] if i else "", lines[i+1][1] if i+1 < len(lines) else "")
        d, slot = dur(ffprobe, mp3), end - start
        tempo = max(1.0, min(d / slot, 1.35))
        if d / tempo > slot + 0.3:
            print(f"  ! {i+1}-qator oynadan {d/tempo-slot:.1f}s uzun: matnni qisqartiring")
        inputs += ["-i", str(mp3)]
        filt.append(f"[{i+1}:a]atempo={tempo:.3f},adelay={int(start*1000)}|{int(start*1000)},aformat=channel_layouts=stereo,aresample=44100[n{i}]")
        labels.append(f"[n{i}]")
    filt.append("".join(labels) + f"amix=inputs={len(lines)}:normalize=0:duration=longest,volume=1.5,apad[aud]")
    cmd = [ffmpeg, "-y", "-i", str(video)] + inputs + ["-filter_complex", ";".join(filt), "-map", "0:v", "-map", "[aud]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.exit("ffmpeg xatosi:\n" + r.stderr[-700:])
    print("TAYYOR:", out)


def main():
    load_env()
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        sys.exit("ELEVENLABS_API_KEY topilmadi. Loyiha ildizidagi .env fayliga yozing:\nELEVENLABS_API_KEY=sizning_kalitingiz")
    ffmpeg, ffprobe = ry.find_tool("ffmpeg"), ry.find_tool("ffprobe")
    voice = pick_voice(key)
    tmp = Path(tempfile.mkdtemp(prefix="ovoz_"))
    try:
        for name, lines in (("A", A_LINES), ("C", C_LINES)):
            src = HERE / "reel01" / f"reel01_{name}.mp4"
            build(ffmpeg, ffprobe, key, voice, src, lines, HERE / "reel01" / f"reel01_{name}_ovoz.mp4", tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
