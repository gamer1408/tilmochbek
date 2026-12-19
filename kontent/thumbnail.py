#!/usr/bin/env python3
"""Thumbnail / muqova dvigateli (YouTube, Reels, Instagram).

Oqim:
  1) LLM "art-direktor": transkriptdan 3 ta KONSEPSIYA (qisqa o'zbekcha yozuv, urg'u, uslub, palitra, hissiyot).
  2) Videodan eng yaxshi kadrlar (yuz, o'tkirlik, matnsiz) tanlanadi, odam fondan kesiladi (rembg).
  3) Render: kuchli fon + nur, odam (oq kontur + yorug' chekka), katta Anton yozuv, urg'u, strelka, belgi.
  4) Ixtiyoriy AI rejim (Gemini "Nano Banana"): sahna AI chizadi, yozuvni biz qo'yamiz (o'zbek harflari buzilmasin).

Ishlatish:
  python kontent/thumbnail.py --pack "<Kutubxona/paket>"            # transkript+video paketdan
  python kontent/thumbnail.py --transkript t.txt --video v.mp4      # istalgan video
  python kontent/thumbnail.py --transkript t.txt --rasm kadr.png    # tayyor rasm bilan
  python kontent/thumbnail.py --matn "60 kunda 1 mln$" --rasm odam.png   # LLM'siz, o'zim yozgan yozuv
  --format 16:9 | 9:16 | 4:5 | 1:1    --n 3    --ai    --chiqish papka
"""
import argparse
import base64
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
ASSETS = ROOT / "reels" / "assets"
F_HEAD = ASSETS / "Anton-Regular.ttf"
F_TAG = ASSETS / "Inter-ExtraBold.otf"

SIZES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080)}

# palitralar: fon gradienti (c0 -> c1), nur rangi, urg'u rangi, urg'u ustidagi matn rangi
PAL = {
    "sariq":    dict(c0=(10, 10, 12),  c1=(48, 42, 8),    glow=(255, 205, 40),  accent=(255, 214, 0),  on_accent=(10, 10, 10)),
    "qizil":    dict(c0=(40, 4, 6),    c1=(176, 18, 24),  glow=(255, 70, 50),   accent=(255, 224, 20), on_accent=(10, 10, 10)),
    "kok":      dict(c0=(6, 22, 70),   c1=(24, 104, 250), glow=(80, 190, 255),  accent=(255, 226, 30), on_accent=(10, 10, 10)),
    "yashil":   dict(c0=(4, 34, 22),   c1=(14, 150, 84),  glow=(70, 255, 150),  accent=(255, 230, 30), on_accent=(10, 10, 10)),
    "binafsha": dict(c0=(26, 8, 60),   c1=(122, 48, 226), glow=(210, 120, 255), accent=(70, 240, 180), on_accent=(10, 10, 10)),
    "to'q":     dict(c0=(8, 8, 10),    c1=(36, 36, 44),   glow=(255, 255, 255), accent=(255, 70, 50),  on_accent=(255, 255, 255)),
}
PAL["qora"] = PAL["to'q"]
RED = (232, 40, 40)
GREEN = (30, 190, 90)


def log(m):
    print(m, flush=True)


# ------------------------------------------------------------------ yordamchilar
def _env(key, default=""):
    v = os.getenv(key)
    if v:
        return v
    p = ROOT / ".env"
    if p.exists():
        for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith(key + "="):
                return ln.split("=", 1)[1].strip().strip('"').strip("'")
    return default


def uz(s: str) -> str:
    """o', g' -> oʻ, gʻ (Anton shu belgini qo'llaydi)."""
    s = re.sub(r"([oOgG])[’'`´ʼ‘]", lambda m: m.group(1) + "ʻ", s or "")
    return s.strip()


def font(path, size):
    try:
        return ImageFont.truetype(str(path), int(size))
    except Exception:
        return ImageFont.load_default()


def lerp(a, b, t):
    return a + (b - a) * t


# ------------------------------------------------------------------ 1) KONSEPSIYA (LLM)
PROMPT = """Sen YouTube va Instagram uchun THUMBNAIL (muqova) art-direktorisan. Mukammal thumbnail 1 ta g'oya, 1 ta odam yuzi, 2-4 so'zli KATTA yozuv va kuchli rang bilan ishlaydi: odam to'xtab "buni ko'rishim kerak" deb o'ylasin.

Vazifa: quyidagi video uchun __N__ ta TURLI konsepsiya ber. Auditoriya: o'zbek tilida bilim va biznes qidirayotgan odamlar.

QOIDALAR (yozuv):
- "matn": 1-3 qator, HAMMASI 2-5 so'z. Har qator <= 14 belgi. Sarlavhani takrorlama, unga QO'SHIMCHA qiziqish och.
- Qiziqish bo'shlig'i: raqam, qarama-qarshilik, xato, yashirin narsa, savol. (Masalan: "100 TA MIJOZ?", "BU XATO O'LDIRADI", "1 MLN$ / 60 KUN", "KAMBAGʻAL BOʻLMA!")
- Faqat videodagi faktlar. Bo'rttirma va yolg'on va'da yo'q. Kuniga/jami farqiga e'tibor ber.
- O'zbek lotin: oʻ, gʻ, sh, ch. Yozuv BOSH HARFDA.
- "urgu": matndagi 1-2 so'z (aynan shunday yozilgan) rangli ajratiladi.
- "uslub": "yuz_ong" (odam o'ngda, yozuv chapda) | "yuz_chap" | "raqam" (katta raqam/summa + qisqa gap) | "oldin_keyin" (ikki holat: yorliq1 / yorliq2).
  Konsepsiyalar uslubi turlicha bo'lsin. "raqam" uslubida "raqam" maydoni (masalan "$1 000 000", "100x", "60 KUN") to'ldiriladi.
- "palitra": sariq | qizil | kok | yashil | binafsha | qora. Hissiyotga mos tanla (pul/ishonch: yashil yoki sariq; ogohlantirish: qizil; bilim: kok).
- "hissiyot": odam yuzi qanday bo'lsa yaxshi: hayrat | jiddiy | quvonch | tashvish | ishonch.
- "strelka": true/false (yozuv yoki raqamga e'tibor tortish uchun).
- "rasm_prompt": INGLIZCHA, AI rasm uchun qisqa sahna tavsifi (odamni o'zgartirma, fon va detallar: pul, grafik, soat, ogohlantiruvchi belgi...). Matn/harf/logotip YO'Q.
- "sabab": 1 gap, nega bu ishlaydi.

FAQAT JSON qaytar:
{"konseptlar":[{"matn":["...","..."],"urgu":"...","uslub":"yuz_ong","raqam":"","yorliq1":"","yorliq2":"","palitra":"sariq","hissiyot":"hayrat","strelka":true,"rasm_prompt":"...","sabab":"..."}]}

Video: __TITLE__
Kanal: __CHANNEL__

TRANSKRIPT (boshi):
__TRANSCRIPT__
"""


def concepts(title: str, channel: str, transcript: str, n: int = 3) -> list:
    try:
        from kontent_paketi import call_llm, _extract_json
        p = (PROMPT.replace("__N__", str(n)).replace("__TITLE__", title or "?")
             .replace("__CHANNEL__", channel or "?").replace("__TRANSCRIPT__", (transcript or "")[:24000]))
        for attempt in range(2):
            try:
                d = _extract_json(call_llm(p, 0.8 if attempt == 0 else 0.5))
                cs = [c for c in d.get("konseptlar", []) if c.get("matn")]
                if cs:
                    return [_clean(c) for c in cs][:n]
            except Exception as e:
                log(f"  (LLM konsepsiya xatosi: {str(e)[:90]})")
    except Exception as e:
        log(f"  (LLM ulanmadi: {str(e)[:90]})")
    return fallback_concepts(title, n)


def _clean(c: dict) -> dict:
    m = c.get("matn", [])
    if isinstance(m, str):
        m = [m]
    c["matn"] = [uz(x).upper() for x in m if str(x).strip()][:4]
    c["urgu"] = uz(c.get("urgu", "")).upper()
    if not c["urgu"] and c["matn"]:
        c["urgu"] = c["matn"][-1]
    c["raqam"] = uz(c.get("raqam", "")).upper()
    c["yorliq1"] = uz(c.get("yorliq1", "")).upper()
    c["yorliq2"] = uz(c.get("yorliq2", "")).upper()
    c["uslub"] = c.get("uslub") if c.get("uslub") in ("yuz_ong", "yuz_chap", "raqam", "oldin_keyin") else "yuz_ong"
    c["palitra"] = c.get("palitra") if c.get("palitra") in PAL else "sariq"
    return c


def fallback_concepts(title: str, n=3) -> list:
    words = uz(title or "BU VIDEO").upper().split()
    a = " ".join(words[:3]) or "BU VIDEO"
    b = " ".join(words[3:6]) or "SIRI"
    base = [
        dict(matn=[a, b], urgu=words[0] if words else "", uslub="yuz_ong", palitra="sariq", strelka=True),
        dict(matn=["BU NIMA", "DEGANI?"], urgu="NIMA", uslub="yuz_chap", palitra="kok", strelka=False),
        dict(matn=["SIRI", "OCHILDI"], urgu="OCHILDI", uslub="yuz_ong", palitra="qizil", strelka=True),
    ]
    return [_clean(c) for c in base][:n]


# ------------------------------------------------------------------ 2) KADR TANLASH VA KESISH
def sample_frames(video: str, workdir: Path, step: float = 12.0, maxn: int = 40) -> list:
    workdir.mkdir(parents=True, exist_ok=True)
    pat = str(workdir / "k_%03d.jpg")
    dur = 0.0
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                             capture_output=True, text=True).stdout.strip()
        dur = float(out)
    except Exception:
        pass
    if dur:
        step = max(step, dur / maxn)
    sample_frames.t0, sample_frames.step = min(8, dur * 0.03), step
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", str(min(8, dur * 0.03)), "-i", video,
                    "-vf", f"fps=1/{step:.2f},scale=1280:-2", "-q:v", "3", pat], check=False)
    return sorted(workdir.glob("k_*.jpg"))


_CASCADE = None


def _faces(img: Image.Image):
    """[(x,y,w,h)] yuzlar (OpenCV Haar). cv2 yo'q bo'lsa [] ."""
    global _CASCADE
    try:
        import cv2
        if _CASCADE is None:
            cand = [Path(getattr(getattr(cv2, "data", None), "haarcascades", "") or "") / "haarcascade_frontalface_default.xml"]
            cand += list(Path(cv2.__file__).parent.rglob("haarcascade_frontalface_default.xml"))
            xml = next((p for p in cand if p.exists()), None)
            _CASCADE = cv2.CascadeClassifier(str(xml)) if xml else False
        if not _CASCADE:
            return []
        g = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
        fs = _CASCADE.detectMultiScale(g, 1.12, 6, minSize=(int(img.width * 0.05),) * 2)
        return [tuple(int(v) for v in f) for f in fs]
    except Exception:
        return []


def _sharp(img: Image.Image, box=None) -> float:
    g = np.asarray(img.convert("L").crop(box) if box else img.convert("L"), dtype=np.float32)
    if g.size < 100:
        return 0.0
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def rank_frames(paths: list, want: int = 6) -> list:
    """Yuz bor, o'tkir, yuz kattaroq kadrlar. [(score, path, face)]"""
    res = []
    for p in paths:
        im = Image.open(p).convert("RGB")
        fs = _faces(im)
        if not fs:
            continue
        f = max(fs, key=lambda b: b[2] * b[3])
        fh = f[3] / im.height
        sc = min(fh / 0.22, 1.2) * (0.4 + min(_sharp(im, (f[0], f[1], f[0] + f[2], f[1] + f[3])) / 120.0, 1.0))
        res.append((sc, p, f))
    res.sort(key=lambda r: -r[0])
    # bir-biriga juda yaqin kadrlarni olib tashlash
    out, used = [], []
    for r in res:
        k = int(re.findall(r"(\d+)", r[1].stem)[-1])
        if all(abs(k - u) > 1 for u in used):
            out.append(r)
            used.append(k)
        if len(out) >= want:
            break
    return out



def hires_frame(url: str, t: float, work: Path, tag: str):
    """YouTube'dan shu soniya atrofidagi 1080p (bo'lsa) kadrni oladi. Bo'lmasa None (720p kadr qoladi)."""
    try:
        import yt_dlp
        from yt_dlp.utils import download_range_func
    except Exception:
        return None
    work.mkdir(parents=True, exist_ok=True)
    t0 = max(0.0, t - 0.5)
    attempts = [{}, {"extractor_args": {"youtube": {"player_client": ["android_vr"]}}},
                {"extractor_args": {"youtube": {"player_client": ["tv"]}}}]
    br = _env("CONTENT_COOKIES_BROWSER")
    if br:
        attempts.append({"cookiesfrombrowser": (br,)})
    for extra in attempts:
        for f in work.glob(f"hr_{tag}.*"):
            f.unlink(missing_ok=True)
        opts = {"format": "bv*[height<=1080]/bv*", "outtmpl": str(work / f"hr_{tag}.%(ext)s"), "overwrites": True,
                "quiet": True, "no_warnings": True, "nocheckcertificate": True, "noplaylist": True,
                "download_ranges": download_range_func(None, [(t0, t0 + 3)]), "force_keyframes_at_cuts": True,
                "js_runtimes": {"deno": {}, "node": {}}, "remote_components": ["ejs:github"], **extra}
        try:
            from backend.config import YTDLP_COOKIES_FILE
            if "cookiesfrombrowser" not in extra and YTDLP_COOKIES_FILE and os.path.exists(YTDLP_COOKIES_FILE):
                opts["cookiefile"] = YTDLP_COOKIES_FILE
        except Exception:
            pass
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            clip = next(work.glob(f"hr_{tag}.*"))
            fd = work / f"hr_{tag}_f"
            fd.mkdir(exist_ok=True)
            for f in fd.glob("*.png"):
                f.unlink(missing_ok=True)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(clip), "-vf", "fps=4", str(fd / "f_%02d.png")], check=False)
            fs = sorted(fd.glob("f_*.png"))
            if not fs:
                continue
            best, bs = fs[len(fs) // 2], -1
            for f in fs:
                im = Image.open(f).convert("RGB")
                fc = _faces(im)
                sc = (max(b[2] * b[3] for b in fc) / (im.width * im.height) if fc else 0) * 1000 + _sharp(im) / 1000
                if sc > bs:
                    best, bs = f, sc
            return best
        except Exception as e:
            log(f"    (HD kadr: {str(e)[:70]})")
    return None


_SESS = None


def cutout(img: Image.Image) -> Image.Image:
    """Odamni fondan kesadi -> RGBA. rembg bo'lmasa None."""
    global _SESS
    try:
        from rembg import remove, new_session
        if _SESS is None:
            _SESS = new_session(os.getenv("THUMB_MODEL", "u2net_human_seg"))
        out = remove(img.convert("RGB"), session=_SESS)
        return out.convert("RGBA")
    except Exception as e:
        log(f"  (kesish ishlamadi: {str(e)[:80]})")
        return None


def _text_on_person(rgba: Image.Image) -> float:
    """Odam ustidagi oq yozuv (subtitr) ulushi - kamroq yaxshi."""
    a = np.asarray(rgba)
    m = a[..., 3] > 200
    if m.sum() < 500:
        return 1.0
    white = (a[..., 0] > 238) & (a[..., 1] > 238) & (a[..., 2] > 238) & m
    return float(white.sum()) / float(m.sum())


def tidy_alpha(rgba: Image.Image) -> Image.Image:
    """Eng katta bo'lakni qoldiradi, chetlarni yumshatadi."""
    a = rgba.getchannel("A")
    a = a.filter(ImageFilter.GaussianBlur(1.2)).point(lambda v: 0 if v < 60 else min(255, int((v - 60) * 1.6)))
    out = rgba.copy()
    out.putalpha(a)
    bb = a.getbbox()
    return out.crop(bb) if bb else out


# ------------------------------------------------------------------ 3) RENDER
def make_bg(W, H, pal, glow_xy, rnd):
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    t = np.clip((x / W) * 0.55 + (y / H) * 0.45, 0, 1)[..., None]
    c0, c1 = np.array(pal["c0"], np.float32), np.array(pal["c1"], np.float32)
    img = c0 + (c1 - c0) * (1 - t) if pal["c1"][2] < 100 and False else c0 + (c1 - c0) * t
    gx, gy = glow_xy
    r = np.sqrt(((x - gx * W) / (0.55 * max(W, H) * 0.8)) ** 2 + ((y - gy * H) / (0.55 * max(W, H) * 0.8)) ** 2)
    glow = np.exp(-r ** 2 * 2.2)[..., None] * np.array(pal["glow"], np.float32) * 0.62
    img = img + glow
    # vinyetka
    v = 1 - 0.38 * np.clip(((x / W - 0.5) ** 2 + (y / H - 0.5) ** 2) * 2.4, 0, 1)[..., None]
    img = img * v + np.random.default_rng(rnd.randrange(1 << 30)).normal(0, 2.2, (H, W, 1))
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB").convert("RGBA")
    # nur nurlari
    rays = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(rays)
    cx, cy = gx * W, gy * H
    n, base = 14, rnd.uniform(0, 360)
    for i in range(n):
        a0 = math.radians(base + i * 360 / n)
        a1 = a0 + math.radians(360 / n * 0.42)
        R = max(W, H) * 1.6
        d.polygon([(cx, cy), (cx + R * math.cos(a0), cy + R * math.sin(a0)), (cx + R * math.cos(a1), cy + R * math.sin(a1))],
                  fill=pal["glow"] + (26,))
    rays = rays.filter(ImageFilter.GaussianBlur(6))
    return Image.alpha_composite(im, rays)


def scrim(canvas, side, strength=0.62, span=0.62):
    """Yozuv tomonida qorong'ilashtirish (o'qilishi uchun)."""
    W, H = canvas.size
    x = np.linspace(0, 1, W, dtype=np.float32)
    a = np.clip(1 - x / span, 0, 1) if side == "l" else np.clip(1 - (1 - x) / span, 0, 1)
    a = (a ** 1.4 * strength * 255)[None, :].repeat(H, 0)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    lay.putalpha(Image.fromarray(a.astype(np.uint8)))
    return Image.alpha_composite(canvas, lay)


def place_subject(canvas, rgba, cx, bottom, target_h, pal, flip=False, max_up=2.4):
    """Odamni qo'yadi: oq kontur, rang chekka yorug'ligi, soya. Qaytaradi: (x0,y0,x1,y1) joy."""
    W, H = canvas.size
    sub = tidy_alpha(rgba)
    if flip:
        sub = ImageOps.mirror(sub)
    s = min(target_h / sub.height, max_up)
    sub = sub.resize((max(1, int(sub.width * s)), max(1, int(sub.height * s))), Image.LANCZOS)
    sub = ImageEnhance.Contrast(sub).enhance(1.07)
    sub = ImageEnhance.Color(sub).enhance(1.14)
    sub = sub.filter(ImageFilter.UnsharpMask(1.6, 90, 3))
    pad = 90
    x0, y0 = int(cx - sub.width / 2), int(bottom - sub.height)
    a = sub.getchannel("A")
    big = Image.new("L", (sub.width + 2 * pad, sub.height + 2 * pad), 0)
    big.paste(a, (pad, pad))
    ow = max(6, int(H * 0.011))
    outline = big.filter(ImageFilter.GaussianBlur(ow * 0.6)).point(lambda v: min(255, v * 7))
    glow = big.filter(ImageFilter.GaussianBlur(ow * 3.2)).point(lambda v: min(255, int(v * 1.5)))
    shadow = big.filter(ImageFilter.GaussianBlur(ow * 2.2)).point(lambda v: int(v * 0.65))
    gx, gy = x0 - pad, y0 - pad
    sh = Image.new("RGBA", big.size, (0, 0, 0, 255))
    sh.putalpha(shadow)
    canvas.alpha_composite(sh, (gx + 10, gy + 16)) if gx + 10 >= 0 and gy + 16 >= 0 else canvas.paste(sh, (gx + 10, gy + 16), sh)
    gl = Image.new("RGBA", big.size, pal["glow"] + (255,))
    gl.putalpha(glow.point(lambda v: int(v * 0.55)))
    canvas.paste(gl, (gx, gy), gl)
    ol = Image.new("RGBA", big.size, (255, 255, 255, 255))
    ol.putalpha(outline)
    canvas.paste(ol, (gx, gy), ol)
    canvas.paste(sub, (x0, y0), sub)
    return (x0, y0, x0 + sub.width, y0 + sub.height)


def _wlen(f, s):
    return f.getlength(s)


def cap_metrics(size):
    f = font(F_HEAD, size)
    bb = f.getbbox("H")
    return bb[1], bb[3] - bb[1]


def render_line(words, size, hl, pal, boxed, stroke=None):
    """Bitta qator -> (RGBA qatlam, bosh harf tepasi ofseti, bosh harf balandligi)."""
    f = font(F_HEAD, size)
    sp = f.getlength(" ") * 0.9
    st = stroke if stroke is not None else max(5, size // 13)
    wid = sum(f.getlength(w) for w in words) + sp * (len(words) - 1)
    ct, ch = cap_metrics(size)
    pad = st * 4 + int(size * 0.2)
    W, H = int(wid + pad * 2), int(ct + ch + pad * 2)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(lay), ImageDraw.Draw(sh)
    x = pad
    for w in words:
        key = re.sub(r"[^\w$%ʻ]", "", w)
        is_hl = key in hl or w in hl
        wl = f.getlength(w)
        if is_hl and boxed:
            px, py = size * 0.14, ch * 0.16
            box = [x - px, pad + ct - py, x + wl + px, pad + ct + ch + py]
            d.rounded_rectangle(box, radius=int(size * 0.12), fill=pal["accent"])
            d.text((x, pad), w, font=f, fill=pal["on_accent"])
            ds.rounded_rectangle(box, radius=int(size * 0.12), fill=(0, 0, 0, 255))
        else:
            col = pal["accent"] if is_hl else (255, 255, 255)
            d.text((x, pad), w, font=f, fill=col, stroke_width=st, stroke_fill=(8, 8, 8))
            ds.text((x, pad), w, font=f, fill=(0, 0, 0, 255), stroke_width=st + 2, stroke_fill=(0, 0, 0, 255))
        x += wl + sp
    sh = sh.filter(ImageFilter.GaussianBlur(max(4, size // 18)))
    sa = sh.getchannel("A").point(lambda v: int(v * 0.85))
    sh.putalpha(sa)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.alpha_composite(sh, (int(size * 0.03), int(size * 0.07)))
    out.alpha_composite(lay)
    return out, pad + ct, ch, pad


def draw_text(canvas, lines, zone, pal, hl, style, align="l", weights=None):
    """lines -> zona ichiga sig'diriladi. Qaytaradi: (x0,y0,x1,y1) matn bloki."""
    x0, y0, x1, y1 = zone
    zw, zh = x1 - x0, y1 - y0
    hlset = set(re.sub(r"[^\w$%ʻ]", "", w) for w in hl.split()) | set(hl.split())
    weights = weights or [1.0] * len(lines)
    toks = [ln.split() for ln in lines]
    sizes = []
    for t, wgt in zip(toks, weights):
        lo, hi = 20, int(zh * 0.9)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            f = font(F_HEAD, mid)
            w = sum(f.getlength(x) for x in t) + f.getlength(" ") * 0.9 * (len(t) - 1)
            if w <= zw * 0.96:
                lo = mid
            else:
                hi = mid - 1
        sizes.append(int(lo * wgt))
    mn = min(sizes)
    sizes = [min(s, int(mn * 1.8)) for s in sizes]

    def heights(sz):
        chs = [cap_metrics(s)[1] for s in sz]
        gaps = [0.30 * min(chs[i], chs[i + 1]) for i in range(len(chs) - 1)]
        return chs, gaps, sum(chs) + sum(gaps)
    chs, gaps, tot = heights(sizes)
    if tot > zh:
        k = zh / tot
        sizes = [int(s * k) for s in sizes]
        chs, gaps, tot = heights(sizes)
    y = y0 + (zh - tot) / 2
    top = y
    bx0, bx1 = 10 ** 9, -1
    for i, (t, s) in enumerate(zip(toks, sizes)):
        boxed = style == "box" and any((re.sub(r"[^\w$%ʻ]", "", w) in hlset or w in hlset) for w in t)
        ly, cap_top, ch, pad = render_line(t, s, hlset, pal, boxed)
        ang = (1.3 if i % 2 == 0 else -1.1) if style != "flat" else 0
        r = ly.rotate(ang, resample=Image.BICUBIC, expand=True)
        dx = (r.width - ly.width) / 2
        dy = (r.height - ly.height) / 2
        if align == "c":
            px = x0 + (zw - ly.width) / 2 - dx
        else:
            px = x0 - pad * 0.6 - dx
        canvas.alpha_composite(r, (int(px), int(y - cap_top - dy))) if px >= 0 and y - cap_top - dy >= 0 else canvas.paste(r, (int(px), int(y - cap_top - dy)), r)
        bx0, bx1 = min(bx0, px + pad), max(bx1, px + ly.width - pad)
        y += ch + (gaps[i] if i < len(gaps) else 0)
    return (int(bx0), int(top), int(bx1), int(y))


def arrow(canvas, p0, p1, color, bend=0.35, width=None):
    """Egri strelka: qora kontur + rangli tana + uchi."""
    W, H = canvas.size
    width = width or int(H * 0.022)
    (x0, y0), (x1, y1) = p0, p1
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    cx, cy = mx - dy * bend, my + dx * bend
    pts = []
    for i in range(41):
        t = i / 40
        pts.append(((1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1,
                    (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t * t * y1))
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    a = math.atan2(pts[-1][1] - pts[-4][1], pts[-1][0] - pts[-4][0])
    hl = width * 3.0
    tip = pts[-1]
    base = (tip[0] - hl * 0.9 * math.cos(a), tip[1] - hl * 0.9 * math.sin(a))
    head = [tip, (base[0] + hl * 0.62 * math.cos(a + math.pi / 2), base[1] + hl * 0.62 * math.sin(a + math.pi / 2)),
            (base[0] + hl * 0.62 * math.cos(a - math.pi / 2), base[1] + hl * 0.62 * math.sin(a - math.pi / 2))]
    body = pts[:-3]
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ds = ImageDraw.Draw(sh)
    for dd, wd, col, off in ((ds, width + 14, (0, 0, 0, 200), 6),):
        dd.line([(x + off, y + off) for x, y in body], fill=col, width=wd, joint="curve")
        dd.polygon([(x + off, y + off) for x, y in head], fill=col)
    sh = sh.filter(ImageFilter.GaussianBlur(5))
    canvas.alpha_composite(sh)
    d.line(body, fill=(10, 10, 10, 255), width=width + 12, joint="curve")
    d.polygon(head, fill=(10, 10, 10, 255), outline=(10, 10, 10, 255), width=10)
    d.line(body, fill=color + (255,), width=width, joint="curve")
    d.polygon(head, fill=color + (255,))
    canvas.alpha_composite(lay)


def badge(canvas, text="O'ZBEKCHA", pos="tl", scale=1.0):
    W, H = canvas.size
    f = font(F_TAG, int(H * 0.034 * scale))
    t = uz(text).upper().replace("ʻ", "'")
    tw = f.getlength(t)
    h = int(H * 0.066 * scale)
    pad = int(h * 0.42)
    bw = int(tw + pad * 3.0 + h * 0.6)
    m = int(H * 0.035)
    x0, y0 = (m, m) if pos == "tl" else (W - m - bw, m)
    lay = Image.new("RGBA", (bw + 30, h + 30), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.rounded_rectangle([15, 15, 15 + bw, 15 + h], radius=h // 2, fill=RED + (255,), outline=(255, 255, 255, 255), width=max(2, h // 16))
    cx, cy = 15 + pad + h * 0.05, 15 + h / 2
    r = h * 0.2
    d.polygon([(cx - r * 0.6, cy - r), (cx - r * 0.6, cy + r), (cx + r * 1.0, cy)], fill=(255, 255, 255, 255))
    d.text((15 + pad + h * 0.55, 15 + h / 2), t, font=f, fill=(255, 255, 255, 255), anchor="lm")
    sh = Image.new("RGBA", lay.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([15, 22, 15 + bw, 22 + h], radius=h // 2, fill=(0, 0, 0, 150))
    canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)), (x0 - 15, y0 - 15))
    canvas.alpha_composite(lay, (x0 - 15, y0 - 15))


# ------------------------------------------------------------------ KOMPOZITSIYA
def compose(c, frames, fmt="16:9", seed=1, photo=None):
    """c: konsepsiya, frames: [RGBA kesilgan odam yoki RGB kadr ...]. Qaytaradi RGB."""
    W, H = SIZES[fmt]
    portrait = H > W * 1.05
    pal = PAL[c.get("palitra", "sariq")]
    uslub = c.get("uslub", "yuz_ong")
    rnd = random.Random(seed)
    lines = list(c["matn"])
    hl = c.get("urgu", "")
    style = c.get("_stil", "plain")
    weights = None
    if uslub == "raqam" and c.get("raqam"):
        lines = [c["raqam"]] + lines
        hl = (hl + " " + c["raqam"]).strip()
        weights = [1.35] + [1.0] * (len(lines) - 1)
    if uslub == "oldin_keyin" and len(frames) >= 2:
        return compose_split(c, frames, fmt, pal, seed)
    side = "r" if uslub != "yuz_chap" else "l"        # odam tomoni
    have = frames and frames[0] is not None
    if portrait:
        glow = (0.5, 0.74)
    else:
        glow = (0.74, 0.55) if side == "r" else (0.26, 0.55)
    canvas = make_bg(W, H, pal, glow, rnd)
    zone = None
    subj = None
    if not have and photo is not None:
        ph = ImageOps.fit(photo.convert("RGB"), (W, H), Image.LANCZOS, centering=(0.5, 0.3))
        ph = ImageEnhance.Contrast(ImageEnhance.Color(ph).enhance(1.2)).enhance(1.12)
        tint = Image.new("RGB", (W, H), pal["c1"])
        ph = Image.blend(ph, ImageChops.multiply(ph, tint), 0.35)
        base = Image.blend(canvas.convert("RGB"), ph, 0.78).convert("RGBA")
        canvas = scrim(base, "l", 0.7, 0.9)
        zone = (int(W * 0.05), int(H * 0.14), int(W * 0.7), int(H * 0.9))
    if have:
        sub = frames[0]
        if portrait:
            subj = place_subject(canvas, sub, W * 0.5, H * 1.02, H * (0.60 if H > W * 1.5 else 0.56), pal)
            zone = (int(W * 0.06), int(H * 0.115), int(W * 0.94), int(H * 0.41))
        else:
            canvas = scrim(canvas, "l" if side == "r" else "r", 0.58, 0.6)
            cx = W * (0.73 if side == "r" else 0.27)
            subj = place_subject(canvas, sub, cx, H * 1.02, H * 1.0, pal, flip=(side == "l"))
            zone = (int(W * 0.04), int(H * 0.14), int(W * 0.56), int(H * 0.9)) if side == "r" else (int(W * 0.44), int(H * 0.14), int(W * 0.96), int(H * 0.9))
    elif zone is None:
        zone = (int(W * 0.06), int(H * 0.12), int(W * 0.94), int(H * 0.88))
    al = "c" if (portrait or (not have and photo is None)) else "l"
    tb = draw_text(canvas, lines, zone, pal, hl, style, align=al, weights=weights)
    if c.get("strelka") and have and not portrait:
        # yozuv pastidan odamga qarab
        sx = tb[2] - int(W * 0.03) if side == "r" else tb[0] + int(W * 0.03)
        p0 = (sx, min(int(H * 0.93), tb[3] + int(H * 0.02)))
        p1 = (subj[0] + int((subj[2] - subj[0]) * (0.18 if side == "r" else 0.82)), int(H * 0.66))
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > W * 0.16:
            arrow(canvas, p0, p1, pal["accent"], bend=0.3 if side == "r" else -0.3)
    badge(canvas, "O'ZBEKCHA", "tl" if side == "r" or portrait else "tr")
    return canvas.convert("RGB")


def compose_split(c, frames, fmt, pal, seed):
    """Oldin / keyin: ikki kadr yonma-yon, qiyshiq chiziq, yuqorida yozuv."""
    W, H = SIZES[fmt]
    rnd = random.Random(seed)
    canvas = make_bg(W, H, pal, (0.5, 0.5), rnd)
    half = W // 2 + int(W * 0.04)
    for k, fr in enumerate(frames[:2]):
        im = fr if fr.mode == "RGBA" else fr.convert("RGBA")
        bb = im.getchannel("A").getbbox() or (0, 0, im.width, im.height)
        im = im.crop(bb)
        s = max((H * 0.92) / im.height, (W * 0.52) / im.width) if False else (H * 0.98) / im.height
        s = min(s, 2.4)
        im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
        if k == 0:
            im = ImageEnhance.Color(im).enhance(0.25)
            im = ImageEnhance.Brightness(im).enhance(0.72)
            cx = W * 0.26
        else:
            im = ImageEnhance.Color(im).enhance(1.2)
            cx = W * 0.74
        place_subject(canvas, im, cx, H * 1.02, H * 0.98, pal if k else dict(pal, glow=(120, 120, 130)))
    d = ImageDraw.Draw(canvas)
    # markaziy qiyshiq chiziq
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(lay).polygon([(W * 0.5 - 12, 0), (W * 0.5 + 12, 0), (W * 0.5 - 4, H), (W * 0.5 - 28, H)], fill=(255, 255, 255, 235))
    canvas.alpha_composite(lay)
    # yorliqlar
    for txt, col, cx in ((c.get("yorliq1") or "OLDIN", RED, W * 0.2), (c.get("yorliq2") or "KEYIN", GREEN, W * 0.8)):
        f = font(F_HEAD, int(H * 0.085))
        w = f.getlength(txt) + H * 0.07
        lay = Image.new("RGBA", (int(w), int(H * 0.13)), (0, 0, 0, 0))
        dd = ImageDraw.Draw(lay)
        dd.rounded_rectangle([0, 0, w - 1, H * 0.13 - 1], radius=14, fill=col + (255,), outline=(255, 255, 255, 255), width=5)
        dd.text((w / 2, H * 0.065), txt, font=f, fill=(255, 255, 255, 255), anchor="mm")
        lay = lay.rotate(3 if cx < W / 2 else -3, expand=True, resample=Image.BICUBIC)
        canvas.alpha_composite(lay, (int(cx - lay.width / 2), int(H * 0.06)))
    zone = (int(W * 0.18), int(H * 0.74), int(W * 0.82), int(H * 0.97))
    draw_text(canvas, c["matn"], zone, pal, c.get("urgu", ""), "plain", align="c")
    badge(canvas, "O'ZBEKCHA", "tl")
    return canvas.convert("RGB")


# ------------------------------------------------------------------ AI REJIM (Gemini rasm)
def ai_scene(frame_path: Path, c: dict, fmt: str, out: Path) -> Path | None:
    """Gemini rasm modeli: odam (kadrdan) saqlanadi, fon/sahna AI. Yozuv KIRITILMAYDI.
    Muvaffaqiyatsiz bo'lsa None (lokal rejimga o'tiladi)."""
    key = _env("GEMINI_API_KEY")
    if not key:
        return None
    import urllib.request
    import urllib.error
    models = [m for m in (_env("THUMB_AI_MODEL"), "gemini-3.1-flash-image", "gemini-3-pro-image", "gemini-2.5-flash-image") if m]
    side = "right" if c.get("uslub") != "yuz_chap" else "left"
    prompt = (
        "Use the person from the reference photo as the hero subject: keep the SAME real face, hair, clothing and identity. "
        f"Create a bold, high-contrast, professional YouTube thumbnail scene. Person large on the {side} third of the frame, "
        f"expression: {c.get('hissiyot', 'surprise')}, subtle white outline, dramatic rim light, shallow depth of field. "
        f"Scene: {c.get('rasm_prompt', '')}. Color mood: {c.get('palitra', 'yellow')}. "
        f"Keep the opposite side relatively clean and darker so large text can be added later. "
        "ABSOLUTELY NO text, letters, numbers, captions, watermarks or logos anywhere in the image."
    )
    b64 = base64.b64encode(Path(frame_path).read_bytes()).decode()
    mime = "image/png" if str(frame_path).lower().endswith(".png") else "image/jpeg"
    body = {"contents": [{"parts": [{"inlineData": {"mimeType": mime, "data": b64}}, {"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"], "imageConfig": {"aspectRatio": fmt}}}
    for m in models:
        try:
            req = urllib.request.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
            d = json.load(urllib.request.urlopen(req, timeout=120))
            for part in d["candidates"][0]["content"]["parts"]:
                inl = part.get("inlineData") or part.get("inline_data")
                if inl and inl.get("data"):
                    out.write_bytes(base64.b64decode(inl["data"]))
                    log(f"  AI sahna tayyor ({m})")
                    return out
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")[:160].replace("\n", " ")
            log(f"  (AI {m}: HTTP {e.code} {msg})")
            if e.code in (401, 403, 429):
                break
        except Exception as e:
            log(f"  (AI {m}: {str(e)[:100]})")
    return None


def compose_ai(c, scene_path: Path, fmt, seed=1):
    """AI sahna ustiga yozuv, strelka va belgi."""
    W, H = SIZES[fmt]
    pal = PAL[c.get("palitra", "sariq")]
    im = Image.open(scene_path).convert("RGB")
    im = ImageOps.fit(im, (W, H), Image.LANCZOS).convert("RGBA")
    side = "r" if c.get("uslub") != "yuz_chap" else "l"
    portrait = H > W * 1.05
    if portrait:
        zone = (int(W * 0.06), int(H * 0.115), int(W * 0.94), int(H * 0.41))
    else:
        zone = (int(W * 0.04), int(H * 0.14), int(W * 0.56), int(H * 0.9)) if side == "r" else (int(W * 0.44), int(H * 0.14), int(W * 0.96), int(H * 0.9))
        im = scrim(im, "l" if side == "r" else "r", 0.5, 0.55)
    lines, hl, weights = list(c["matn"]), c.get("urgu", ""), None
    if c.get("uslub") == "raqam" and c.get("raqam"):
        lines = [c["raqam"]] + lines
        hl = (hl + " " + c["raqam"]).strip()
        weights = [1.35] + [1.0] * (len(lines) - 1)
    tb = draw_text(im, lines, zone, pal, hl, c.get("_stil", "plain"), align="c" if portrait else "l", weights=weights)
    badge(im, "O'ZBEKCHA", "tl" if side == "r" or portrait else "tr")
    return im.convert("RGB")


# ------------------------------------------------------------------ ASOSIY OQIM
def prepare_subjects(video=None, rasm=None, work=None, need=2, ai=False, url=None):
    """[(RGBA kesilgan odam, original kadr yo'li)] qaytaradi. Eng yaxshisi birinchi."""
    work = Path(work or tempfile.mkdtemp(prefix="thumb_"))
    cands = []
    if rasm:
        for r in rasm:
            cands.append((Path(r), None))
    elif video:
        log("  Videodan kadrlar olinmoqda...")
        fr = sample_frames(str(video), work / "kadr")
        ranked = rank_frames(fr, want=7)
        if not ranked and fr:
            log("  (yuz topilmadi/OpenCV yo'q: kadrlar teng oralikda olindi)")
            step = max(1, len(fr) // 5)
            ranked = [(0, fr[i], None) for i in range(len(fr) // 10, len(fr), step)][:5]
        cands = [(p, f) for _, p, f in ranked]
        if url and _env("THUMB_HD", "1") != "0":
            t0, st = getattr(sample_frames, "t0", 0.0), getattr(sample_frames, "step", 12.0)
            log("  HD kadrlar YouTube'dan olinmoqda (aniqroq yuz uchun)...")
            for k, (p, f) in enumerate(cands[:4]):
                try:
                    idx = int(re.findall(r"(\d+)", p.stem)[-1])
                    hp = hires_frame(url, t0 + (idx - 1) * st, work / "hd", str(k))
                    if hp:
                        cands[k] = (hp, f)
                except Exception as e:
                    log(f"    (HD o'tkazildi: {str(e)[:60]})")
    if url and video and _env("THUMB_GEMINI", "1") != "0":
        try:
            from gemini_kadr import kadr_soniyalari
            log("  Gemini: muqova uchun eng yaxshi soniyalar so'ralmoqda...")
            gk = kadr_soniyalari(url, save_to=work / "gemini_kadrlar.json")
            picked = []
            for k, it in enumerate(gk[:4]):
                t = it["soniya"]
                log(f"    Gemini: {t} s - {it['sabab']}")
                hp = hires_frame(url, t, work / "hd_gemini", f"g{k}") if _env("THUMB_HD", "1") != "0" else None
                if not hp:
                    lp = work / "gemini" / f"g{k}.png"
                    lp.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", str(t), "-i", str(video), "-frames:v", "1", str(lp)], check=False)
                    hp = lp if lp.exists() else None
                if hp:
                    picked.append((Path(hp), None))
            if picked:
                cands = picked + cands
        except Exception as e:
            log(f"    (Gemini kadr o'tkazildi: {str(e)[:80]})")
    out = []
    for p, _ in cands:
        im = Image.open(p).convert("RGB")
        cu = cutout(im)
        if cu is None:
            out.append((None, p, 1.0))
            continue
        bb = cu.getchannel("A").point(lambda v: 255 if v > 128 else 0).getbbox()
        if not bb or (bb[3] - bb[1]) < 0.35 * im.height:
            continue   # odam topilmadi yoki juda kichik (slayd, sahifa va h.k.)
        tp = _text_on_person(cu)
        out.append((cu, p, tp))
    if not out and cands:
        out.append((None, cands[0][0], 1.0))
    # subtitr ustida yozuv bor kadrlarni oxiriga
    if not (url and video and _env('THUMB_GEMINI', '1') != '0' and (work / 'gemini_kadrlar.json').exists()):
        out.sort(key=lambda r: (r[2] > 0.006, ))
    return out


STILLAR = ["plain", "box", "plain"]


def make_thumbnails(title, channel, transcript, out_dir, video=None, rasm=None, n=3, fmt="16:9", ai=None, matn=None, prefix="muqova", konsepsiya=None, extra=None, url=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "_thumb_ish"
    work.mkdir(exist_ok=True)
    if konsepsiya:
        cs = [_clean(c) for c in json.loads(Path(konsepsiya).read_text(encoding="utf-8"))][:n]
    elif matn:
        cs = [_clean(dict(matn=[x.strip() for x in matn.split("/")], urgu="", uslub="yuz_ong", palitra=p, strelka=(i % 2 == 0)))
              for i, p in enumerate(["sariq", "kok", "qizil"][:n])]
    else:
        log("  1/3 Konsepsiyalar (LLM)...")
        cs = concepts(title, channel, transcript, n)
    log("  2/3 Kadr va kesish...")
    subs = prepare_subjects(video, rasm, work, url=url)
    if ai is None:
        ai = bool(_env("GEMINI_API_KEY")) and _env("THUMB_AI", "0") == "1" and bool(subs)
    log("  3/3 Render...")
    files = []
    for i, c in enumerate(cs):
        c["_stil"] = STILLAR[i % len(STILLAR)]
        fr = []
        if subs:
            order = subs[i % len(subs):] + subs[:i % len(subs)]
            fr = [s[0] for s in order[:2]]
            if c["uslub"] != "oldin_keyin":
                fr = fr[:1]
            elif len(subs) >= 2:
                # oldin: videoning boshidagi, keyin: oxiridagi kadr
                srt = sorted(subs, key=lambda s: s[1].name)
                fr = [srt[0][0], srt[-1][0]]
        try:
            photo = None
            if fr and fr[0] is None:
                fr = []
                photo = Image.open(subs[i % len(subs)][1])
            im = compose(c, fr, fmt, seed=i + 1, photo=photo)
        except Exception as e:
            log(f"  (render xatosi {i + 1}: {e})")
            continue
        name = f"{prefix}_{i + 1}"
        im.save(out_dir / f"{name}.png")
        im.resize((1280, int(1280 * im.height / im.width)) if im.width >= im.height else (im.width, im.height), Image.LANCZOS).convert("RGB").save(out_dir / f"{name}.jpg", quality=92)
        files.append(out_dir / f"{name}.png")
        log(f"  ✓ {name}: {' / '.join(c['matn'])}  [{c['uslub']}, {c['palitra']}]")
    # AI variant (birinchi konsepsiya)
    if ai and subs and cs:
        log("  AI sahna yaratilmoqda (Gemini)...")
        c = dict(cs[0])
        c["_stil"] = "plain"
        sp = ai_scene(subs[0][1], c, fmt if fmt in ("16:9", "9:16", "4:5", "1:1") else "16:9", work / "ai_sahna.png")
        if sp:
            im = compose_ai(c, sp, fmt)
            im.save(out_dir / f"{prefix}_AI.png")
            im.convert("RGB").save(out_dir / f"{prefix}_AI.jpg", quality=92)
            files.append(out_dir / f"{prefix}_AI.png")
            log(f"  ✓ {prefix}_AI: {' / '.join(c['matn'])}")
        else:
            log("  (AI variant bo'lmadi, lokal variantlar tayyor)")
    for xf in (extra or []):
        try:
            c0 = dict(cs[0]); c0["_stil"] = STILLAR[0]
            fr0 = [subs[0][0]] if subs and subs[0][0] is not None else []
            ph0 = Image.open(subs[0][1]) if subs and subs[0][0] is None else None
            imx = compose(c0, fr0, xf, seed=1, photo=ph0)
            nm = f"{prefix}_{xf.replace(':', 'x')}"
            imx.save(out_dir / f"{nm}.png")
            files.append(out_dir / f"{nm}.png")
            log(f"  ✓ {nm}")
        except Exception as e:
            log(f"  (qo'shimcha format {xf}: {e})")
    (out_dir / f"{prefix}_konsepsiya.json").write_text(json.dumps(cs, ensure_ascii=False, indent=2), encoding="utf-8")
    return files


def read_pack(pack: Path):
    meta = {}
    if (pack / "meta.json").exists():
        meta = json.loads((pack / "meta.json").read_text(encoding="utf-8"))
    tr = ""
    for nm in ("transkript.txt", "transcript.txt"):
        if (pack / nm).exists():
            tr = (pack / nm).read_text(encoding="utf-8", errors="ignore")
            break
    video = None
    for nm in ("manba.mp4", "dublyaj.mp4"):
        if (pack / nm).exists():
            video = pack / nm
            break
    return meta, tr, video


VID_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def interaktiv():
    """Argumentsiz ishga tushganda: fayllarni so'raydi."""
    print("Thumbnail yasash. Fayl yo'lini shu oynaga sudrab tashlang (yoki yo'lni yozing) va Enter bosing.")
    print("Qo'yish mumkin: video, rasm (odam surati/kadr), transkript (.txt), yoki YouTube paketi papkasi.")
    print("Bir nechta bo'lsa, birin-ketin kiriting. Tugatish uchun bo'sh Enter.\n")
    fl = []
    while True:
        x = input("Fayl/papka: ").strip().strip('"')
        if not x:
            break
        fl.append(Path(x))
    pack = next((f for f in fl if f.is_dir()), None)
    video = next((f for f in fl if f.suffix.lower() in VID_EXT), None)
    rasm = [f for f in fl if f.suffix.lower() in IMG_EXT]
    tr = next((f for f in fl if f.suffix.lower() == ".txt"), None)
    mavzu = ""
    if not (pack or tr):
        mavzu = input("Mavzu yoki asosiy fikr (1-2 gap, o'zbekcha yoki ruscha/inglizcha): ").strip()
    fmt = input("Format? 1 = YouTube (16:9)   2 = Reels muqovasi (9:16)   3 = Instagram post (4:5)   [1]: ").strip()
    fmt = {"2": "9:16", "3": "4:5"}.get(fmt, "16:9")
    return pack, video, rasm, tr, mavzu, fmt


def main():
    if len(sys.argv) == 1:
        pack, video, rasm, tr, mavzu, fmt = interaktiv()
        meta, trs, pv = ({}, "", None)
        if pack:
            meta, trs, pv = read_pack(pack)
        if tr:
            trs = tr.read_text(encoding="utf-8", errors="ignore")
        out = (pack / "muqovalar") if pack else Path.cwd() / "muqovalar"
        fl = make_thumbnails(mavzu or meta.get("title", ""), meta.get("channel", ""), trs or mavzu, out,
                             video=video or pv, rasm=rasm or None, n=3, fmt=fmt, url=meta.get("url"))
        log(f"\nTayyor: {out}  ({len(fl)} ta)")
        try:
            os.startfile(str(out))
        except Exception:
            pass
        return
    ap = argparse.ArgumentParser(description="Thumbnail/muqova yasash")
    ap.add_argument("--pack")
    ap.add_argument("--transkript")
    ap.add_argument("--video")
    ap.add_argument("--rasm", nargs="*")
    ap.add_argument("--sarlavha", default="")
    ap.add_argument("--kanal", default="")
    ap.add_argument("--matn", help="o'zim yozgan yozuv: 'QATOR1 / QATOR2' (LLM ishlatilmaydi)")
    ap.add_argument("--format", default="16:9", choices=list(SIZES))
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--konsepsiya", help="tayyor konsepsiya JSON fayli (LLM o'rniga)")
    ap.add_argument("--ai", action="store_true", help="AI sahna ham yaratilsin")
    ap.add_argument("--ai-yoq", action="store_true")
    ap.add_argument("--chiqish")
    a = ap.parse_args()
    meta, tr, video = ({}, "", None)
    pack = Path(a.pack) if a.pack else None
    if pack:
        meta, tr, video = read_pack(pack)
    if a.transkript:
        tr = Path(a.transkript).read_text(encoding="utf-8", errors="ignore")
    if a.video:
        video = Path(a.video)
    out = Path(a.chiqish) if a.chiqish else (pack / "muqovalar" if pack else Path.cwd() / "muqovalar")
    ai = True if a.ai else (False if a.ai_yoq else None)
    fl = make_thumbnails(a.sarlavha or meta.get("title", ""), a.kanal or meta.get("channel", ""), tr, out,
                         video=video, rasm=a.rasm, n=a.n, fmt=a.format, ai=ai, matn=a.matn, konsepsiya=a.konsepsiya, url=meta.get("url"))
    log(f"\nTayyor: {out}  ({len(fl)} ta)")


if __name__ == "__main__":
    main()
