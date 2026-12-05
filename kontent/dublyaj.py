# -*- coding: utf-8 -*-
"""Videoni KOMPYUTERINGIZDA o'zbekchaga dublyaj qiladi, doimiy omborga yuklaydi va botga «Tavsiya» sifatida qo'shadi.

Natija: tasodifiy ID (masalan k3x9a2mq) va havola  https://t.me/<bot>?start=t_<ID>
Kanaldagi «Butun darsni o'zbekcha eshit» tugmasi shu havolaga ulanadi: odam botga kirsa, video sahifasiga tugma oladi.

Ishlatish (odatda kontent_paketi.bat va kanalga_yubor.bat o'zi chaqiradi):
    python kontent/dublyaj.py <YouTube havola> [--ovoz male|female] [--qayta]

Kerak (.env): ADMIN_KEY (Railway'dagi bilan bir xil), GROQ_API_KEY, GEMINI_API_KEY.
Omborni (Railway Bucket / R2) faqat Railway'ga ulaysiz: kompyuterda ombor kaliti KERAK EMAS.
"""
import os
import sys
import json
import time
import shutil
import asyncio
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from backend import config  # noqa: E402  (.env ni yuklaydi)
import requests  # noqa: E402

VIDEO_FORMAT = "bestvideo[ext=mp4][height<=720]+bestaudio[ext=m4a]/bestvideo[ext=mp4]/best[height<=720]/best[ext=mp4]/best"


def log(msg: str):
    print(msg, flush=True)


DEFAULT_SERVER = "https://tilmochbek-production.up.railway.app"


def _base() -> str:
    """Tavsiya serveri (Railway). .env dagi PUBLIC_BASE_URL ko'pincha vaqtinchalik cloudflare tunnel bo'ladi,
    shuning uchun alohida TAVSIYA_SERVER ishlatiladi (bo'sh bo'lsa Railway manzili)."""
    return (os.getenv("TAVSIYA_SERVER") or DEFAULT_SERVER).strip().rstrip("/")


def _headers() -> dict:
    return {"X-Admin-Key": os.getenv("ADMIN_KEY", "").strip()}


def configured() -> bool:
    return _base().startswith("https://") and bool(os.getenv("ADMIN_KEY", "").strip())


def api(method: str, path: str, **kw):
    return requests.request(method, f"{_base()}{path}", headers=_headers(), timeout=kw.pop("timeout", 60), **kw)


def find_existing(video_key: str):
    """Serverda shu video allaqachon Tavsiya qilinganmi? -> {'id',...} yoki None (bilib bo'lmasa None)."""
    if not configured():
        return None
    try:
        r = api("GET", "/api/admin/recommend", params={"video_key": video_key}, timeout=20)
        if r.status_code == 200:
            for it in r.json().get("items", []):
                if it.get("active"):
                    return it
    except Exception:
        pass
    return None


# ----------------------------------------------------------------------------- yuklash (video)
def download_video(url: str, work: Path) -> str:
    """Video oqimini yuklaydi (720p gacha). YouTube 403 bersa keyingi usulga o'tadi."""
    import yt_dlp
    from backend.config import YTDLP_COOKIES_FILE, FFMPEG_PATH
    from backend.pipeline.downloader import _get_ffmpeg_dir
    work.mkdir(parents=True, exist_ok=True)
    attempts = [("odatiy", {}),
                ("android_vr", {"extractor_args": {"youtube": {"player_client": ["android_vr"]}}}),
                ("tv", {"extractor_args": {"youtube": {"player_client": ["tv"]}}})]
    br = os.getenv("CONTENT_COOKIES_BROWSER", "").strip()
    if br:
        attempts.append((f"{br} cookies", {"cookiesfrombrowser": (br,)}))
    last = None
    for name, extra in attempts:
        for f in work.glob("video_raw.*"):
            f.unlink(missing_ok=True)
        opts = {"format": VIDEO_FORMAT, "outtmpl": str(work / "video_raw.%(ext)s"), "overwrites": True, "quiet": True,
                "no_warnings": True, "nocheckcertificate": True, "noplaylist": True,
                "js_runtimes": {"deno": {}, "node": {}}, "remote_components": ["ejs:github"], **extra}
        fd = _get_ffmpeg_dir()
        if fd:
            opts["ffmpeg_location"] = fd
        if "cookiesfrombrowser" not in extra and YTDLP_COOKIES_FILE and os.path.exists(YTDLP_COOKIES_FILE):
            opts["cookiefile"] = YTDLP_COOKIES_FILE
        if os.getenv("YTDLP_PROXY"):
            opts["proxy"] = os.getenv("YTDLP_PROXY")
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            raw = next(work.glob("video_raw.*"))
            out = work / "video.mp4"
            res = subprocess.run([FFMPEG_PATH, "-y", "-i", str(raw), "-c:v", "copy", "-c:a", "aac", str(out)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if res.returncode != 0 or not out.exists():
                subprocess.run([FFMPEG_PATH, "-y", "-i", str(raw), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            raw.unlink(missing_ok=True)
            return str(out)
        except Exception as e:
            last = e
            log(f"    ({name} usuli o'xshamadi: {str(e)[:90]})")
    raise RuntimeError(f"YouTube video yuklanmadi: {last}")


# ----------------------------------------------------------------------------- dublyaj
_PRE = {}


def prefetch(url: str, work: Path):
    """Videoni fonda yuklab qo'yadi (tarjima/ovoz sintezi paytida kutib o'tirmaslik uchun)."""
    import threading
    box = {"path": None, "err": None}
    work = Path(work)

    def run():
        try:
            box["path"] = download_video(url, work)
        except Exception as e:  # keyin dub_video o'zi qayta urinadi
            box["err"] = str(e)[:150]
    t = threading.Thread(target=run, daemon=True)
    box["thread"] = t
    _PRE[url] = box
    t.start()


def _take_prefetched(url: str):
    box = _PRE.pop(url, None)
    if not box:
        return None
    box["thread"].join()
    p = box.get("path")
    return p if p and Path(p).exists() else None


def dub_video(url: str, segments: list, work: Path, gender: str) -> str:
    from backend.pipeline.translator import translate_segments
    from backend.pipeline.synthesizer import synthesize_uzbek_speech
    from backend.pipeline.video_processor import process_dubbed_video
    work.mkdir(parents=True, exist_ok=True)
    log("  [dublyaj 1/4] O'zbekchaga tarjima qilinmoqda...")
    translated = translate_segments(segments, "uz")
    wanted = sum(1 for t in translated if (t.get("text") or "").strip())
    spoken = sum(1 for t in translated if (t.get("tts_text") or "").strip())
    free_n = sum(1 for t in translated if t.get("mt_free"))
    if wanted and (spoken / wanted < 0.8 or free_n / wanted > float(os.getenv("FREE_TRANSLATOR_MAX_SHARE", "0.25"))):
        raise RuntimeError("Tarjima sifati past (Gemini/Groq kalitlari ishlamayapti yoki limit tugagan). Birozdan keyin qayta urining.")
    log("  [dublyaj 2/4] O'zbekcha ovoz sintezlanmoqda...")
    synthesized = asyncio.run(synthesize_uzbek_speech(translated, work, gender))
    video = _take_prefetched(url)
    if video:
        log("  [dublyaj 3/4] Video oldindan yuklangan.")
    else:
        log("  [dublyaj 3/4] Video yuklanmoqda...")
        video = download_video(url, work)
    log("  [dublyaj 4/4] Ovoz va video birlashtirilmoqda...")
    out = work / "dublyaj.mp4"
    process_dubbed_video(video, synthesized, str(out), 0.08, 2.2, work)
    if not out.exists() or out.stat().st_size < 10_000:
        raise RuntimeError("Dublyaj fayli yasalmadi.")
    clean = [{"start": float(t.get("start", 0)), "end": float(t.get("end", 0)), "text": (t.get("text") or "").strip(),
              "translated_text": (t.get("translated_text") or "").strip()} for t in synthesized]
    return str(out), clean


def local_dub(url: str, vid: str, segments, pack_dir, gender: str = "male"):
    """Dublyaj qilingan video va gaplar paket papkasida SAQLANADI (dublyaj.mp4 + dublyaj_segments.json):
    yuklash xato bersa qayta dublyaj qilinmaydi, reels shu fayldan kesiladi. -> (mp4_yo'li, gaplar)"""
    pack_dir = Path(pack_dir)
    mp4, js = pack_dir / "dublyaj.mp4", pack_dir / "dublyaj_segments.json"
    if mp4.exists() and mp4.stat().st_size > 10_000 and js.exists():
        log("  Dublyaj papkada tayyor turibdi: qayta qilinmaydi.")
        return str(mp4), json.loads(js.read_text(encoding="utf-8"))
    work = pack_dir / "_dub"
    try:
        if not segments:
            from kontent_paketi import transcribe_url
            log("  Nutq matnga aylantirilmoqda (Whisper)...")
            segments = transcribe_url(url, work / "audio")
        out, clean = dub_video(url, segments, work / "dub", gender)
        shutil.move(out, str(mp4))
        js.write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
        return str(mp4), clean
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ----------------------------------------------------------------------------- ombor
class _Prog:
    """requests uchun fayl o'rovchi: Content-Length ni to'g'ri beradi va foizni ko'rsatadi."""
    def __init__(self, path: str):
        self.f = open(path, "rb")
        self.total = os.path.getsize(path)
        self.done = 0
        self._last = -1

    def __len__(self):
        return self.total

    def read(self, n=-1):
        chunk = self.f.read(n)
        self.done += len(chunk)
        pct = int(self.done * 100 / max(1, self.total))
        if pct != self._last and pct % 10 == 0:
            self._last = pct
            print(f"    yuklanmoqda: {pct}%", flush=True)
        return chunk

    def close(self):
        self.f.close()


def _put(url: str, path: str, headers: dict) -> str:
    """Muvaffaqiyatli bo'lsa '' , aks holda xato matni. (connect timeout yuborish paytida ham amal qiladi: 120 s)"""
    body = _Prog(path)
    try:
        r = requests.put(url, data=body, headers=headers, timeout=(120, 3600))
        if r.status_code in (200, 201, 204):
            return ""
        return f"HTTP {r.status_code} {r.text[:200]}"
    except Exception as e:
        return str(e)[:200]
    finally:
        body.close()


def upload(path: str, upload_url: str, rid: str = ""):
    """1) omborga to'g'ridan-to'g'ri (tez), 2) bo'lmasa Railway serveri orqali (zaxira)."""
    last = ""
    for attempt in range(1, 3):
        last = _put(upload_url, path, {"Content-Type": "video/mp4"})
        if not last:
            return
        log(f"    to'g'ridan-to'g'ri yuklash {attempt}-urinish bajarilmadi: {last[:120]}")
        time.sleep(4 * attempt)
    if rid:
        log("    Zaxira yo'l: video Railway serveri orqali yuklanmoqda...")
        for attempt in range(1, 3):
            last = _put(f"{_base()}/api/admin/recommend/{rid}/upload", path,
                        {**_headers(), "Content-Type": "application/octet-stream"})
            if not last:
                return
            log(f"    server orqali {attempt}-urinish bajarilmadi: {last[:120]}")
            time.sleep(5 * attempt)
    raise RuntimeError(f"Omborga yuklab bo'lmadi: {last}")


# ----------------------------------------------------------------------------- asosiy
def ensure(url: str, vid: str, meta: dict, segments=None, work: Path = None, gender: str = "", force: bool = False,
           pack_dir=None) -> str:
    """Tavsiya ID sini qaytaradi (yo'q bo'lsa: dublyaj + yuklash + ro'yxatga olish). Xato bo'lsa '' va sababini yozadi."""
    if not configured():
        log("  DIQQAT: .env da ADMIN_KEY yo'q yoki TAVSIYA_SERVER noto'g'ri: dublyaj qilib bo'lmaydi.")
        return ""
    if not force:
        ex = find_existing(vid)
        if ex:
            log(f"  Bu video avval tayyorlangan: {ex['id']}")
            return ex["id"]
    gender = gender or os.getenv("TAVSIYA_OVOZ", "male")
    work = Path(work) if work else (ROOT / "storage" / "temp" / f"tavsiya_{vid}")
    work.mkdir(parents=True, exist_ok=True)
    try:
        r = api("POST", "/api/admin/recommend/presign")
        if r.status_code == 404:
            log("  XATO: Railway serverida yangi kod yo'q. Avval github_yuklash.bat ni ishlating va deploy tugashini kuting.")
            return ""
        if r.status_code == 403:
            log("  XATO: ADMIN_KEY Railway'dagi bilan bir xil emas (.env ni tekshiring).")
            return ""
        if r.status_code == 503:
            log("  XATO: Railway'da ombor (S3) hali sozlanmagan. S3_* o'zgaruvchilarini qo'shing (README ga qarang).")
            return ""
        r.raise_for_status()
        pre = r.json()
        if pack_dir:
            out, _ = local_dub(url, vid, segments, pack_dir, gender)
        else:
            if not segments:
                from kontent_paketi import transcribe_url
                log("  Nutq matnga aylantirilmoqda (Whisper)...")
                segments = transcribe_url(url, work / "audio")
            out, _ = dub_video(url, segments, work / "dub", gender)
        log(f"  Omborga yuklanmoqda ({os.path.getsize(out) / 1e6:.0f} MB)...")
        upload(out, pre["upload_url"], pre["id"])
        duration = float(meta.get("duration") or (segments[-1].get("end") if segments else 0) or 0)
        reg = api("POST", "/api/admin/recommend", json={
            "id": pre["id"], "video_key": vid, "title": meta.get("title") or "Video", "duration": duration,
            "voice_gender": gender, "source_url": url})
        if reg.status_code != 200:
            raise RuntimeError(f"Ro'yxatga olinmadi: {reg.status_code} {reg.text[:200]}")
        log(f"  TAYYOR: Tavsiya ID = {pre['id']}")
        return pre["id"]
    except Exception as e:
        log(f"  Dublyaj/yuklash bajarilmadi: {str(e)[:300]}")
        return ""
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    import argparse
    from kontent_paketi import video_id_of, fetch_info, bot_link, BOT_USERNAME
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--ovoz", default="", choices=["", "male", "female"])
    ap.add_argument("--qayta", action="store_true", help="avval tayyor bo'lsa ham qaytadan dublyaj qiladi")
    a = ap.parse_args()
    vid = video_id_of(a.url)
    info = fetch_info(a.url)
    rid = ensure(f"https://youtu.be/{vid}", vid, info, gender=a.ovoz, force=a.qayta)
    if rid:
        print("\nHavola:", bot_link(vid, "kanal", rid))
    else:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
