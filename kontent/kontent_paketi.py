# -*- coding: utf-8 -*-
"""
Kontent paketi: bitta YouTube videodan (yoki matndan) quyidagilarni tayyorlaydi
  1) xulosa.pdf          - Telegram kanal uchun PDF xulosa (o'zbekcha, vaqt belgilari havola bilan)
  2) reel_ssenariy.md    - Instagram reel ssenariysi (hook, ovoz matni, sahnalar, kliffxenger, CTA, izoh)
  3) tg_post.md          - Telegram post + yumshoq sotuv posti
  4) meta.json           - hamma ma'lumot (keyin qayta ishlatish uchun)
  5) ../jadval.csv       - boshqaruv jadvali (Excel / Google Sheets'da ochiladi), har video = bitta qator

Ishlatish (loyiha papkasidan):
  python kontent\\kontent_paketi.py "https://www.youtube.com/watch?v=XXXX"
  python kontent\\kontent_paketi.py --list havolalar.txt        (har qatorda bitta havola)
  python kontent\\kontent_paketi.py --transcript matn.txt --url "https://youtu.be/XXXX"   (yuklab bo'lmasa)
"""
import os
import re
import sys
import json
import csv
import html
import time
import argparse
import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_ROOT = Path(os.getenv("KUTUBXONA_DIR") or (Path.home() / "Desktop" / "outputs" / "Tilmochbek" / "Kutubxona"))
BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "tilmoch_bek_bot").strip() or "tilmoch_bek_bot"
BRAND_DIRS = [Path(os.getenv("BREND_DIR", "")) if os.getenv("BREND_DIR") else None,
              Path.home() / "Desktop" / "sources" / "brend"]

CSV_COLUMNS = ["sana", "video_id", "sarlavha_uz", "asl_sarlavha", "kanal", "havola", "litsenziya_yt",
               "davomiylik_daq", "tavsiya", "holat", "reel_sana", "tg_post_sana", "bot_kutubxona_id",
               "izoh", "papka"]

_YT_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|live/)([\w\-]{6,})")


# ----------------------------------------------------------------------------- yordamchi
def video_id_of(url: str) -> str:
    m = _YT_ID.search(url or "")
    if m:
        return m.group(1)
    import hashlib
    return "u" + hashlib.sha1((url or "").encode()).hexdigest()[:10]


def safe_name(title: str, fallback: str) -> str:
    """Windows uchun yaroqli papka nomi: videoning o'z nomi (ID emas)."""
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title or "")
    n = re.sub(r"\s+", " ", n).strip(" .")
    return (n[:80].rstrip(" .") or fallback)


def find_pack_dir(vid: str):
    """Shu video uchun oldin yasalgan paket papkasi (nomi qanday bo'lmasin), bo'lmasa None."""
    if not OUT_ROOT.exists():
        return None
    for d in OUT_ROOT.iterdir():
        mj = d / "meta.json"
        if d.is_dir() and mj.exists():
            try:
                if json.loads(mj.read_text(encoding="utf-8")).get("meta", {}).get("video_id") == vid:
                    return d
            except Exception:
                pass
    old = OUT_ROOT / vid
    return old if old.is_dir() else None


def mmss_to_sec(t: str) -> int:
    parts = [int(p) for p in re.findall(r"\d+", t or "")][:3]
    sec = 0
    for p in parts:
        sec = sec * 60 + p
    return sec


def fmt_time(sec: float) -> str:
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def esc(t: str) -> str:
    return html.escape(t or "", quote=True)


def log(msg: str):
    print(msg, flush=True)


# ----------------------------------------------------------------------------- manba
def fetch_info(url: str) -> dict:
    """Sarlavha, kanal, litsenziya va h.k. (yuklamasdan)."""
    try:
        import yt_dlp
        from backend.config import YTDLP_COOKIES_FILE
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "nocheckcertificate": True,
                "js_runtimes": {"deno": {}}, "remote_components": ["ejs:github"]}
        if YTDLP_COOKIES_FILE and os.path.exists(YTDLP_COOKIES_FILE):
            opts["cookiefile"] = YTDLP_COOKIES_FILE
        if os.getenv("YTDLP_PROXY"):
            opts["proxy"] = os.getenv("YTDLP_PROXY")
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return {
            "title": info.get("title") or "",
            "channel": info.get("channel") or info.get("uploader") or "",
            "channel_url": info.get("channel_url") or info.get("uploader_url") or "",
            "license": info.get("license") or "",
            "duration": float(info.get("duration") or 0),
            "upload_date": info.get("upload_date") or "",
            "view_count": info.get("view_count") or 0,
        }
    except Exception as e:
        log(f"  (video ma'lumotini olib bo'lmadi: {str(e)[:120]})")
        return {}


def _download_audio(url: str, work: Path) -> dict:
    """Audio'ni ketma-ket bir necha usulda yuklaydi: YouTube 403 bersa keyingi usulga o'tadi.
    1) odatiy (deno+node), 2) android_vr mijozi, 3) tv mijozi, 4) brauzer cookies (CONTENT_COOKIES_BROWSER=chrome/edge/firefox)."""
    import yt_dlp
    from backend.config import YTDLP_COOKIES_FILE
    from backend.pipeline.downloader import _get_ffmpeg_dir
    import subprocess, shutil
    from backend.config import FFMPEG_PATH
    work.mkdir(parents=True, exist_ok=True)
    attempts = [
        ("odatiy", {}),
        ("android_vr", {"extractor_args": {"youtube": {"player_client": ["android_vr"]}}}),
        ("tv", {"extractor_args": {"youtube": {"player_client": ["tv"]}}}),
    ]
    br = os.getenv("CONTENT_COOKIES_BROWSER", "").strip()
    if br:
        attempts.append((f"{br} cookies", {"cookiesfrombrowser": (br,)}))
    last = None
    for name, extra in attempts:
        for f in work.glob("raw_audio.*"):
            f.unlink(missing_ok=True)
        opts = {"format": "bestaudio[ext=m4a]/bestaudio/best/worst", "outtmpl": str(work / "raw_audio.%(ext)s"),
                "overwrites": True, "quiet": True, "no_warnings": True, "nocheckcertificate": True, "noplaylist": True,
                "js_runtimes": {"deno": {}, "node": {}}, "remote_components": ["ejs:github"], **extra}
        fd = _get_ffmpeg_dir()
        if fd:
            opts["ffmpeg_location"] = fd
        if "cookiesfrombrowser" not in extra and YTDLP_COOKIES_FILE and os.path.exists(YTDLP_COOKIES_FILE):
            opts["cookiefile"] = YTDLP_COOKIES_FILE
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            raw = next(work.glob("raw_audio.*"))
            out = work / "audio.mp3"
            subprocess.run([FFMPEG_PATH, "-y", "-i", str(raw), "-ar", "16000", "-ac", "1", "-b:a", "64k", str(out)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            raw.unlink(missing_ok=True)
            return {"audio_path": str(out), "title": info.get("title", ""), "duration": float(info.get("duration") or 0)}
        except Exception as e:
            last = e
            log(f"  ({name} usuli o'xshamadi: {str(e)[:90]})")
    raise RuntimeError(f"YouTube audio yuklanmadi: {last}")


def transcribe_url(url: str, work: Path) -> list:
    from backend.config import GROQ_API_KEY
    from backend.pipeline.transcriber import transcribe_audio
    log("  1/4 Audio yuklanmoqda...")
    audio = _download_audio(url, work)
    log("  2/4 Matnga aylantirilmoqda (Whisper)...")
    segments = list(transcribe_audio(audio["audio_path"], GROQ_API_KEY))
    if not segments:
        raise RuntimeError("Videoda nutq topilmadi")
    return segments


def transcript_text(segments: list) -> str:
    return "\n".join(f"[{fmt_time(s['start'])}] {s['text'].strip()}" for s in segments if (s.get("text") or "").strip())


# ----------------------------------------------------------------------------- LLM
PROMPT = """Sen "Tilmochbek" (chet tilidagi videolarni o'zbekchaga tarjima qiluvchi xizmat) uchun kontent muallifisan.
Quyida bitta YouTube videoning vaqt belgili matni (transkript) berilgan. Undan ishlatishga tayyor o'zbekcha kontent paketi yasa.

USLUB QOIDALARI (juda muhim):
- Til: o'zbek lotin yozuvi. "Siz" shakli (hech qachon "sen" emas), qisqa aniq gaplar, jonli lekin hurmatli. Kitobiy va rasmiy so'zlardan qoch ("foydalaning" o'rniga "ishlating"; "taqdim etamiz" o'rniga "ko'rsatamiz").
- Faqat transkriptda bor narsani yoz. Hech narsa to'qima: raqam, ism, iqtibos hammasi transkriptdan.
- Muallifdan gapma-gap ko'chirma qilma (eng ko'pi 8 so'zli iqtibos). G'oyalarni O'Z so'zlaring bilan tushuntir.
- Kliffxenger halol bo'lsin: videoning ichida haqiqatan bor bitta qiziq joyni (vaqti bilan) ayt, lekin javobini ochma.
- Reel muallifning videosidan parcha QO'YMAYDI: faqat bizning ovoz va oddiy tasvir (matn, belgi, ikonka).
- Hech qanday "mashhur", "eng zo'r", "shok" kabi bo'rttirma so'z ishlatma.
- Apostrof uchun doim ' (to'g'ri belgi): o'zbek, g'oya.

FAQAT JSON qaytar (boshqa matn, izoh, ``` belgilarsiz). Sxema:
{
 "sarlavha": "o'zbekcha qisqa sarlavha (<=70 belgi)",
 "bir_jumla": "bu video nima uchun ko'rishga arziydi (<=140 belgi)",
 "kimga": "kimga foydali (<=100 belgi)",
 "goyalar": [ {"vaqt": "mm:ss", "sarlavha": "<=60 belgi", "matn": "2-3 gap (35-55 so'z), o'z so'zing bilan, aniq raqam/misol bilan"} ],   // 5 dan 7 gacha, vaqt bo'yicha tartiblangan
 "qadamlar": ["bugunoq qilsa bo'ladigan amaliy qadam"],                                              // 3 dan 5 gacha; videoda amaliy narsa bo'lmasa bo'sh ro'yxat
 "reel": {
   "hook": "birinchi 3 soniyadagi gap (savol, raqam yoki 'YouTube'da bor, o'zbekchada yo'q' uslubi)",
   "ovoz_matni": "to'liq ovoz matni, 140-190 so'z, 60-75 soniyaga mos, hook bilan boshlanadi",
   "sahnalar": [ {"soniya": "0-3", "korinish": "ekranda nima ko'rinadi (matn/ikonka/oddiy animatsiya)", "ovoz": "shu paytdagi gap"} ],   // 6 dan 9 gacha
   "ekran_matnlari": ["ekrandagi qisqa yozuv (<=6 so'z)"],                                            // 6 dan 10 gacha
   "kliffxenger": "videoning qaysi qiziq joyiga ishora qilinadi va vaqti",
   "cta": "izohga VIDEO deb yoz ... uslubidagi 1-2 gap",
   "izoh": "Instagram izohi (<=350 belgi), oxirida CTA",
   "heshteglar": ["#...", "#..."]                                                                      // 6 dan 8 gacha
 },
 "tg_post": "Telegram post, TOZA MATN, havolasiz, 450-650 belgi. Qoidalar pastda.",
 "pdf_reply": "PDF fayl ostiga qisqa matn, 1-2 gap + 1 emoji, PDF nima berishini aytadi",
 "epigraf": "PDF boshidagi bitta kuchli jumla: videoning bosh fikri (<=160 belgi), o'z so'zing bilan, qo'shtirnoqsiz yoz",
 "bugun": "PDFdagi 'Bugun qilinadigan ish': bitta aniq amal (<=140 belgi); videoda amaliy narsa bo'lmasa bo'sh",
 "amaliyot": ["PDF 2-sahifasi: 5-7 ta qisqa buyruq qadam ('7 kunlik amaliyot'); amaliy bo'lmasa bo'sh ro'yxat"],
 "yakun": "PDF oxiridagi yakuniy jumla (<=110 belgi)",
 "eslatma": "faqat moliya/sog'liq/huquq mavzusida 1 gap: bu ta'limiy xulosa, maslahat emas; aks holda bo'sh",
 "rasm_sahna": "ENGLISH, 1 sentence: bosh g'oyani ifodalovchi bitta metaforik qora-oq siyoh rasm sahnasi (faqat narsa va belgilar; yozuv, brend, real odam yo'q)",
 "cover": {"sarlavha": "cover rasmdagi katta yozuv: <=9 so'z, qiziqtiruvchi, savol yoki raqamli va'da (masalan: Zoom'siz 1,3 million dollar ishlash mumkinmi?)", "urgu": "sarlavhadagi qizil ajratiladigan 1-3 so'z (sarlavhada aynan shunday yozilgan bo'lsin)", "teg": "<=40 belgi, masalan: YouTube'da bor, o'zbekchada yo'q"},
 "sotuv_posti": "shu videoga bog'liq yumshoq sotuv posti, TOZA MATN, 350-500 belgi, oxirida {HAVOLA_BOT}"
}

TG POST QOIDALARI (tg_post maydoni):
- Toza matn: <b>, <a>, **, # belgilari BO'LMASIN. Hech qanday havola (URL) yozma: tugma va PDF alohida beriladi.
- Maqsad: o'quvchi postning o'zidan FOYDA olsin (videoning eng qimmatli fikri), keyin videoning butunini ko'rgisi kelsin. Gap cho'zilmasin.
- Tuzilma, bo'sh qator bilan ajratilgan 4 ta qisqa blok:
  1) Hook: 1 qator (savol yoki hayratlanarli raqam), oxirida bitta emoji.
  2) Qiymat: 1-2 gap. Videodagi eng foydali fikr yoki natija, o'z so'zing bilan, aniq raqam/misol bilan.
  3) Uch g'oya: har biri BITTA qator: raqam-emoji (1️⃣ 2️⃣ 3️⃣) + 12 so'zdan oshmagan gap.
  4) Kliffxenger: 1 gap, videoning qiziq joyi vaqti bilan (javobini ochma). Oxirgi qator aynan: "📄 Qisqa xulosa PDFda, pastda."
- Ritm: qisqa va uzun gaplar almashsin (3-6 so'z, keyin 12-18 so'z). Jami 450-650 belgi (1024 dan KAM bo'lishi shart).
- Emoji me'yorida: butun postda 5-7 tadan ko'p emas. Bo'rttirma va yolg'on va'da yo'q.

Video sarlavhasi: __TITLE__
Kanal: __CHANNEL__
Davomiyligi: __DURATION__

TRANSKRIPT:
__TRANSCRIPT__
"""


def _extract_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("JSON topilmadi")
    return json.loads(raw[start:end + 1])


def _validate(d: dict) -> dict:
    need = ["sarlavha", "bir_jumla", "goyalar", "reel", "tg_post", "sotuv_posti"]
    for k in need:
        if not d.get(k):
            raise ValueError(f"'{k}' yo'q")
    if len(d["goyalar"]) < 3:
        raise ValueError("g'oyalar kam")
    for k in ("hook", "ovoz_matni", "sahnalar", "cta", "izoh"):
        if not d["reel"].get(k):
            raise ValueError(f"reel.{k} yo'q")
    d.setdefault("pdf_reply", "📄 Videoning qisqa xulosasi: asosiy g'oyalar va bugunoq qiladigan qadamlar.")
    c = d.setdefault("cover", {})
    if not isinstance(c, dict):
        c = d["cover"] = {}
    c.setdefault("sarlavha", d.get("sarlavha", ""))
    c.setdefault("urgu", "")
    c.setdefault("teg", "YouTube'da bor, o'zbekchada yo'q")
    for k in ("epigraf", "bugun", "yakun", "eslatma", "rasm_sahna"):
        d.setdefault(k, "")
    d.setdefault("amaliyot", [])
    d.setdefault("kimga", "")
    d.setdefault("qadamlar", [])
    d["reel"].setdefault("ekran_matnlari", [])
    d["reel"].setdefault("kliffxenger", "")
    d["reel"].setdefault("heshteglar", [])
    return d


def call_llm(prompt: str, temp: float = 0.4) -> str:
    """Tartib: Gemini -> Groq (CONTENT_LLM_ORDER bilan o'zgartiriladi). Gemini modeli 404 bersa, kalitga ochiq model topiladi."""
    from backend.config import GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY
    from backend import gemini_models, usage
    order = [x.strip() for x in os.getenv("CONTENT_LLM_ORDER", "gemini,groq").split(",") if x.strip()]
    last = None
    for name in order:
        try:
            if name in ("gemma", "gemini") and GEMINI_API_KEY:
                from google import genai
                from google.genai import types
                from backend.pipeline.translator import _thinking_config
                client = genai.Client(api_key=GEMINI_API_KEY)
                if name == "gemma":
                    models = [os.getenv("GEMMA_MODEL", "")] if os.getenv("GEMMA_MODEL") else []
                else:
                    models = gemini_models.candidates(client, GEMINI_MODEL)
                    models += [m for m in gemini_models.discover(client) if m not in models and m not in gemini_models._dead][:2]
                for model in models:
                    try:
                        tc = _thinking_config(types, model, os.getenv("CONTENT_THINKING_LEVEL", "low")) if name == "gemini" else None
                        cfg = types.GenerateContentConfig(temperature=temp, response_mime_type="application/json",
                                                          **({"thinking_config": tc} if tc else {}))
                        resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
                        usage.log_usage(name, model, resp)
                        log(f"  (model: {model})")
                        if resp.text:
                            return resp.text
                    except Exception as e:
                        last = e
                        if gemini_models.is_missing(e):
                            gemini_models.mark_dead(model)
                        log(f"  ({model} ishlamadi: {str(e)[:100]})")
            elif name == "groq" and GROQ_API_KEY:
                import groq
                client = groq.Groq(api_key=GROQ_API_KEY, timeout=90.0)
                res = client.chat.completions.create(
                    model=os.getenv("CONTENT_GROQ_MODEL", "openai/gpt-oss-120b"),
                    messages=[{"role": "user", "content": prompt}], temperature=temp,
                    response_format={"type": "json_object"})
                if res.choices[0].message.content:
                    return res.choices[0].message.content
        except Exception as e:
            last = e
            log(f"  ({name} ishlamadi: {str(e)[:100]})")
    raise RuntimeError(f"Hech bir LLM javob bermadi: {last}")


def generate_content(title: str, channel: str, duration: float, transcript: str) -> dict:
    prompt = (PROMPT.replace("__TITLE__", title or "?").replace("__CHANNEL__", channel or "?")
              .replace("__DURATION__", fmt_time(duration) if duration else "?")
              .replace("__TRANSCRIPT__", transcript[:120000]))
    from backend.uz_fix import fix_deep
    last, best = None, None
    for attempt in range(3):
        try:
            data = _validate(_extract_json(call_llm(prompt, 0.4 if attempt == 0 else 0.2)))
            data, n = fix_deep(data)
            if n == 0:
                return data
            log(f"  (LLM matnida {n} ta begona so'z topildi va tuzatildi{'; qayta urinamiz' if attempt < 1 else ''})")
            best = best or data
            if attempt >= 1:
                return best
        except Exception as e:
            last = e
            log(f"  (javob yaroqsiz, qayta urinish: {str(e)[:100]})")
            time.sleep(2)
    if best:
        return best
    raise RuntimeError(f"Kontent yaratilmadi: {last}")


# ----------------------------------------------------------------------------- PDF
def _brand_font_css() -> str:
    for d in BRAND_DIRS:
        if d and (d / "static" / "Montserrat-Bold.ttf").exists():
            s = d / "static"
            faces = []
            for w, f in ((500, "Medium"), (700, "Bold"), (800, "ExtraBold")):
                p = (s / f"Montserrat-{f}.ttf")
                if p.exists():
                    faces.append(f"@font-face{{font-family:'MS';font-weight:{w};src:url('{p.as_uri()}');}}")
            return "\n".join(faces)
    return ""


def _logo_uri() -> str:
    """Tilmochbek logotipi (qorong'i fon uchun). Eski 'brend' papkasidagi logo1.png ishlatilmaydi (u boshqa brend)."""
    here = Path(__file__).resolve().parent.parent / "reels" / "logo"
    for name in ("tilmochbek_logo_toliq_qorongi.png", "tilmochbek_logo_qorongi.png"):
        if (here / name).exists():
            return (here / name).as_uri()
    return ""


def build_pdf_html(data: dict, meta: dict) -> str:
    url, vid = meta["url"], meta["video_id"]
    ideas = []
    for i, g in enumerate(data["goyalar"], 1):
        sec = mmss_to_sec(g.get("vaqt", ""))
        link = f"{url}{'&' if '?' in url else '?'}t={sec}s" if sec else url
        ideas.append(
            f"<div class='idea'><div class='n'>{i}</div><div><div class='t'>{esc(g.get('sarlavha',''))}</div>"
            f"<div class='b'>{esc(g.get('matn',''))}</div>"
            f"<a class='ts' href='{esc(link)}'>▶ {esc(g.get('vaqt',''))} da ko'rish</a></div></div>")
    steps = "".join(f"<li>{esc(s)}</li>" for s in data.get("qadamlar", []))
    steps_html = f"<h2>Bugunoq qil</h2><ol>{steps}</ol>" if steps else ""
    lic = meta.get("license") or "ko'rsatilmagan"
    logo = _logo_uri()
    logo_html = f"<img class='logo' src='{logo}'>" if logo else "<div class='logo-t'>Tilmochbek</div>"
    return f"""<!doctype html><html lang="uz"><head><meta charset="utf-8"><style>
{_brand_font_css()}
@page {{ size: A4; margin: 0 }}
*{{box-sizing:border-box}}
body{{margin:0;font-family:'MS','Montserrat','Segoe UI',Arial,sans-serif;color:#15151A;font-size:11.5pt;line-height:1.5}}
.head{{background:#121212;color:#fff;padding:30px 44px 28px}}
.logo{{height:46px;display:block;margin-left:-8px}} .logo-t{{font-weight:800;font-size:18pt;color:#EF4B38}}
.head h1{{margin:18px 0 8px;font-size:22pt;line-height:1.2;font-weight:800}}
.head p{{margin:0;color:#EF4B38;font-weight:500}}
.wrap{{padding:26px 44px 30px}}
.who{{color:#52525B;font-size:10pt;margin-bottom:16px}}
h2{{font-size:13pt;margin:22px 0 10px;font-weight:800}}
.idea{{display:flex;gap:14px;margin:0 0 14px;page-break-inside:avoid}}
.n{{flex:0 0 30px;height:30px;border-radius:50%;background:#EF4B38;color:#15151A;font-weight:800;text-align:center;line-height:30px}}
.t{{font-weight:700}} .b{{margin:2px 0 4px}}
.ts{{font-size:9.5pt;color:#3B3BFF;text-decoration:none}}
ol{{padding-left:20px}} li{{margin:0 0 6px}}
.src{{margin-top:22px;border:1px solid #E4E4E7;border-left:5px solid #EF4B38;padding:12px 16px;font-size:9.5pt;color:#3F3F46;page-break-inside:avoid}}
.cta{{margin-top:16px;background:#15151A;color:#fff;padding:14px 18px;border-radius:10px;font-weight:700}}
.cta span{{color:#EF4B38}}
</style></head><body>
<div class="head">{logo_html}<h1>{esc(data['sarlavha'])}</h1><p>{esc(data['bir_jumla'])}</p></div>
<div class="wrap">
<div class="who">Kimga foydali: {esc(data.get('kimga',''))}</div>
<h2>Asosiy g'oyalar</h2>
{''.join(ideas)}
{steps_html}
<div class="src"><b>Asl video:</b> {esc(meta.get('title',''))}<br><b>Muallif:</b> {esc(meta.get('channel',''))}<br>
<b>Havola:</b> <a href="{esc(url)}">{esc(url)}</a><br><b>Litsenziya (YouTube):</b> {esc(lic)}<br>
Bu mustaqil qisqa xulosa; asl video va uning huquqlari muallifga tegishli.</div>
<div class="cta">Butun videoni o'zbekcha ovozda eshit: <span>@{esc(BOT_USERNAME)}</span></div>
</div></body></html>"""


def render_pdf(html_text: str, pdf_path: Path) -> bool:
    html_path = pdf_path.with_suffix(".html")
    html_path.write_text(html_text, encoding="utf-8")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(html_path.as_uri())
            page.wait_for_timeout(400)
            page.pdf(path=str(pdf_path), format="A4", print_background=True, prefer_css_page_size=True)
            browser.close()
        html_path.unlink(missing_ok=True)
        return True
    except Exception as e:
        log(f"  (PDF yasab bo'lmadi: {str(e)[:120]}). HTML saqlandi: {html_path.name}. "
            "Brauzerda oching va 'PDF sifatida saqlash' ni bosing yoki: python -m playwright install chromium")
        return False


# ----------------------------------------------------------------------------- matnlar
def bot_link(vid: str, tag: str = "", rid: str = "") -> str:
    """rid (Tavsiya ID) bor bo'lsa t_<ID>: tugma tayyor dublyajni ochadi. Yo'q bo'lsa eski v_<YouTube ID> havola."""
    start = f"t_{rid}" if rid else f"v_{vid}"
    return f"https://t.me/{BOT_USERNAME}?start={start}" + (f"__{tag}" if tag else "")


def build_reel_md(data: dict, meta: dict) -> str:
    r = data["reel"]
    scenes = "\n".join(f"| {s.get('soniya','')} | {s.get('korinish','')} | {s.get('ovoz','')} |" for s in r["sahnalar"])
    on_screen = "\n".join(f"- {t}" for t in r.get("ekran_matnlari", []))
    tags = " ".join(r.get("heshteglar", []))
    return f"""# Reel ssenariysi: {data['sarlavha']}

Manba: {meta['title']} ({meta['channel']}) — {meta['url']}
Davomiylik: ~{r.get('davomiylik_s', 70)} soniya · Muqova kadri: 3,5–4 soniya (hook yozuvi)

## Hook (0–3 soniya)
{r['hook']}

## To'liq ovoz matni
{r['ovoz_matni']}

## Sahnalar
| Soniya | Ko'rinish | Ovoz |
| --- | --- | --- |
{scenes}

## Ekran matnlari
{on_screen}

## Kliffxenger
{r['kliffxenger']}

## CTA (oxirida)
{r['cta']}

## Instagram izohi
{r['izoh']}

{tags}

## Eslatma
- Asl videodan parcha qo'yilmaydi: faqat bizning ovoz va oddiy tasvir.
- Izohga "VIDEO" deb yozganlarga DM: Telegram kanal havolasi.
"""


def plain(t: str) -> str:
    """Model tasodifan HTML/markdown yozib yuborsa ham, Telegramga to'g'ridan-to'g'ri tashlanadigan toza matn qaytaradi."""
    t = t or ""
    t = re.sub(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', lambda m: f"{m.group(2)}: {m.group(1)}" if m.group(2).strip() and m.group(2).strip() not in m.group(1) else m.group(1), t, flags=re.S)
    t = re.sub(r"</?(b|i|u|s|strong|em|code|pre)>", "", t, flags=re.I)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = t.replace("**", "").replace("__", "")
    t = re.sub(r"^#{1,6}\s*", "", t, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def tg_caption(data: dict, meta: dict) -> str:
    """Kanalga qo'yiladigan toza post matni: havolalarsiz (havola tugmada), 1024 belgidan oshmaydi."""
    post = plain(data["tg_post"]).replace("{HAVOLA_ASL}", "").replace("{HAVOLA_BOT}", "")
    post = re.sub(r"https?://\S+", "", post)
    lines = [ln.rstrip() for ln in post.splitlines()]
    lines = [ln for ln in lines if not re.fullmatch(r"[\W_]{0,4}(YouTube|Asl video|Bot)?[:\s]*", ln or "x") or not ln]
    post = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if "PDF" not in post:
        post += "\n\n📄 Qisqa xulosa PDFda, pastda."
    return post[:1024]


BUTTON_TEXT = "▶️ Butun darsni o'zbekcha eshit"


def build_tg_md(data: dict, meta: dict) -> str:
    bot = bot_link(meta["video_id"], "kanal", meta.get("tavsiya_id", ""))
    post = tg_caption(data, meta)
    sale = plain(data["sotuv_posti"]).replace("{HAVOLA_BOT}", bot)
    reply = plain(data.get("pdf_reply", ""))
    line = "-" * 34
    return f"""TELEGRAM POST: {data['sarlavha']}

TEZ YO'L: kanalga_yubor.bat  (rasm + shu matn + tugma + PDF ni o'zi kanalga joylaydi)

QO'LDA:
1) cover_post.png ni kanalga qo'ying, matnni rasm tagiga tashlang:
{line}
{post}
{line}

2) Tugma (kanal botlari orqali qo'shiladi): "{BUTTON_TEXT}"  ->  {bot}

3) Postga javob (reply) qilib xulosa.pdf ni yuboring, ostiga:
{line}
{reply}
{line}

SOTUV POSTI (har 4-5 foydali postdan keyin bitta)
{line}
{sale}
{line}
"""


# ----------------------------------------------------------------------------- jadval
def update_csv(row: dict):
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    path = OUT_ROOT / "jadval.csv"
    rows = []
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    rows = [r for r in rows if r.get("video_id") != row["video_id"]]
    rows.append(row)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def license_hint(lic: str) -> str:
    if lic and "creative commons" in lic.lower():
        return "CC BY: kredit bilan kutubxonaga qo'shsa bo'ladi (/libadd ... cc)"
    return "Ruxsat kerak: muallifga yozing yoki faqat so'ragan odamga yuboring"


# ----------------------------------------------------------------------------- asosiy
def _finalize_dir(out: Path, vid: str, meta: dict, data: dict) -> Path:
    """Paket papkasini videoning o'z nomiga o'tkazadi (ID emas). Band bo'lsa (2), (3)... qo'shadi."""
    base = safe_name(meta.get("title") or data.get("sarlavha"), vid)
    target, n = OUT_ROOT / base, 2
    while target.exists() and target.resolve() != out.resolve():
        other = target / "meta.json"
        try:
            same = other.exists() and json.loads(other.read_text(encoding="utf-8")).get("meta", {}).get("video_id") == vid
        except Exception:
            same = False
        if same:
            break
        target = OUT_ROOT / f"{base} ({n})"
        n += 1
    if target.resolve() == out.resolve():
        return out
    try:
        if target.exists():                      # xuddi shu video qayta yasalgan: eskisini almashtiramiz
            import shutil
            for f in out.iterdir():
                shutil.copy2(f, target / f.name)
            shutil.rmtree(out, ignore_errors=True)
        else:
            out.rename(target)
        return target
    except Exception as e:
        log(f"  (papkani qayta nomlab bo'lmadi: {str(e)[:80]})")
        return out


def build_pack(url: str, transcript_file: str = "", note: str = "", dub: bool = True) -> Path:
    vid = video_id_of(url)
    out = find_pack_dir(vid) or (OUT_ROOT / vid)      # ishlash vaqtida vaqtincha shu papka; oxirida o'z nomiga o'tadi
    out.mkdir(parents=True, exist_ok=True)
    log(f"\n== {url}")
    info = fetch_info(url)
    clean_url = f"https://youtu.be/{vid}"  # ?si=... kuzatuv izini olib tashlaymiz
    meta = {"url": clean_url, "video_id": vid, "title": info.get("title", ""), "channel": info.get("channel", ""),
            "channel_url": info.get("channel_url", ""), "license": info.get("license", ""),
            "duration": info.get("duration", 0.0)}
    if dub and os.getenv("DUBLYAJ", "1") != "0":
        try:
            import dublyaj
            if not (out / "dublyaj.mp4").exists() and not dublyaj.find_existing(vid):
                dublyaj.prefetch(clean_url, out / "_pre")   # video yuklab olish nutq tanishdan oldin/parallel boshlanadi
        except Exception as e:
            log(f"  (oldindan yuklash o'tkazib yuborildi: {str(e)[:80]})")
    segments = None
    if transcript_file:
        text = Path(transcript_file).read_text(encoding="utf-8")
        if not re.search(r"^\[\d", text, flags=re.M):
            text = "\n".join(f"[00:00] {ln}" for ln in text.splitlines() if ln.strip())
    else:
        work = out / "_ish"
        segments = transcribe_url(url, work)
        text = transcript_text(segments)
        if not meta["duration"] and segments:
            meta["duration"] = float(segments[-1].get("end") or 0)
        import shutil
        shutil.rmtree(work, ignore_errors=True)
    (out / "transkript.txt").write_text(text, encoding="utf-8")
    meta["tavsiya_id"] = ""
    dub_job = None
    if dub and os.getenv("DUBLYAJ", "1") != "0":
        import concurrent.futures as cf
        pool = cf.ThreadPoolExecutor(max_workers=1)

        def _dub():
            import dublyaj
            return dublyaj.ensure(clean_url, vid, dict(meta), segments, pack_dir=out)
        log("  Dublyaj fonda boshlandi (kontent yozish bilan bir vaqtda)...")
        dub_job = pool.submit(_dub)
    log("  3/4 Kontent yozilmoqda (LLM)...")
    data = generate_content(meta["title"], meta["channel"], meta["duration"], text)
    log("  4/4 PDF va muqova yasalmoqda...")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import pdf_kitob
        _rasm = pdf_kitob.make_illustration(data.get("rasm_sahna", ""), out / "xulosa_rasm.png")
        pdf_ok = pdf_kitob.make_pdf(data, meta, _rasm, out / "xulosa.pdf")
    except Exception as e:
        log(f"  (yangi PDF dizayni o'xshamadi, eskisi ishlatildi: {str(e)[:120]})")
        pdf_ok = render_pdf(build_pdf_html(data, meta), out / "xulosa.pdf")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from cover import make_covers
        c = data["cover"]
        make_covers(c["sarlavha"], c.get("urgu", ""), c.get("teg", ""), out)
    except Exception as e:
        log(f"  (cover rasm yasalmadi: {str(e)[:100]})")
    if dub_job is not None:
        log("  Dublyaj tugashi kutilmoqda...")
        try:
            meta["tavsiya_id"] = dub_job.result()
        except Exception as e:
            log(f"  (dublyaj bajarilmadi: {str(e)[:150]})")
        if not meta["tavsiya_id"]:
            log("  ESLATMA: tugma hozircha ishlamaydi. Qayta urinish: kontent.bat <havola>")
    import shutil as _sh
    asl_ok = False
    if os.getenv("THUMB_ASL", "0") == "1":
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from asl_muqova import make as asl_make
            log("  Videoning asl muqovasi olinmoqda, yozuvi o'zbekchaga tarjima qilinmoqda...")
            m1 = asl_make(meta["url"], out / "muqovalar")
            if m1:
                _sh.copy(m1, out / "cover_post.png")
                asl_ok = True
        except Exception as e:
            log(f"  (asl muqova olinmadi, eski usul: {str(e)[:120]})")
    if not asl_ok and os.getenv("THUMB", "1") != "0":
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from thumbnail import make_thumbnails
            vf = next((p for p in [out / "manba.mp4", *sorted((out / "_pre").rglob("*.mp4")), *sorted((out / "_pre").rglob("*.mkv")),
                                   *sorted((out / "_pre").rglob("*.webm")), out / "dublyaj.mp4"] if p.exists()), None)
            if vf:
                log("  Muqova (thumbnail) yasalmoqda: kadr tanlash, kesish, yozuv...")
                fl = make_thumbnails(meta["title"], meta["channel"], text, out / "muqovalar", video=vf, n=3, fmt="16:9", extra=["9:16"], url=meta["url"])
                main_png = next((f for f in fl if f.name == "muqova_1.png"), None)
                reel_png = next((f for f in fl if f.name.endswith("9x16.png")), None)
                if main_png:
                    _sh.copy(main_png, out / "cover_post.png")
                if reel_png:
                    _sh.copy(reel_png, out / "cover_reel.png")
        except Exception as e:
            log(f"  (yangi muqova yasalmadi, eski muqova qoldi: {str(e)[:120]})")
    _sh.rmtree(out / "_pre", ignore_errors=True)
    (out / "reel_ssenariy.md").write_text(build_reel_md(data, meta), encoding="utf-8")
    (out / "tg_post.md").write_text(build_tg_md(data, meta), encoding="utf-8")
    (out / "meta.json").write_text(json.dumps({"meta": meta, "kontent": data}, ensure_ascii=False, indent=2), encoding="utf-8")
    out = _finalize_dir(out, vid, meta, data)
    try:  # YouTube va Instagram papkalari
        import shutil as _sh2
        (out / "Instagram").mkdir(exist_ok=True)
        yt = out / "YouTube"; yt.mkdir(exist_ok=True)
        for nm in ("dublyaj.mp4", "cover_post.png", "xulosa.pdf"):
            src = out / nm
            if src.exists() and not (yt / nm).exists():
                try:
                    os.link(src, yt / nm)
                except Exception:
                    _sh2.copy2(src, yt / nm)
    except Exception as e:
        log(f"  (YouTube/Instagram papkalari: {str(e)[:80]})")
    update_csv({
        "sana": datetime.date.today().isoformat(), "video_id": vid, "sarlavha_uz": data["sarlavha"],
        "asl_sarlavha": meta["title"], "kanal": meta["channel"], "havola": url,
        "litsenziya_yt": meta["license"] or "-", "davomiylik_daq": round((meta["duration"] or 0) / 60, 1),
        "tavsiya": license_hint(meta["license"]), "holat": "tayyor" if pdf_ok else "PDF kerak",
        "reel_sana": "", "tg_post_sana": "", "bot_kutubxona_id": "", "izoh": note, "papka": str(out),
    })
    log(f"  Tayyor: {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description="Kontent paketi generatori")
    ap.add_argument("url", nargs="?", help="YouTube havolasi")
    ap.add_argument("--list", help="havolalar ro'yxati (har qatorda bitta)")
    ap.add_argument("--transcript", help="tayyor transkript fayli (yuklab bo'lmasa)")
    ap.add_argument("--url", dest="url2", help="--transcript bilan birga havola")
    ap.add_argument("--note", default="", help="jadvalga izoh")
    ap.add_argument("--dublyajsiz", action="store_true", help="faqat kontent paketi (video dublyaj qilinmaydi)")
    a = ap.parse_args()
    urls = []
    if a.list:
        urls = [ln.strip() for ln in Path(a.list).read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    elif a.url or a.url2:
        urls = [a.url or a.url2]
    if not urls:
        ap.print_help()
        return
    failed = []
    for u in urls:
        try:
            build_pack(u, a.transcript or "", a.note, dub=not a.dublyajsiz)
        except Exception as e:
            failed.append((u, str(e)))
            log(f"  XATO: {str(e)[:200]}")
    log(f"\nTugadi. Natija papkasi: {OUT_ROOT}")
    for u, e in failed:
        log(f"  Bajarilmadi: {u} — {e[:120]}")


if __name__ == "__main__":
    main()
