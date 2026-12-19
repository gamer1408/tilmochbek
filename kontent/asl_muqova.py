#!/usr/bin/env python3
"""Asl YouTube muqovasi (original thumbnail).

Oqim:
  1) Videoning original muqovasi YouTube'dan olinadi (maxres -> sd -> hq).
  2) Gemini rasmdagi matnlarni topadi: ingliz asli, o'zbekcha tarjimasi, joyi.
  3) Matn joyi tozalanadi va o'sha joyga o'zbekcha tarjima shu uslubda yoziladi.
  4) Matn bo'lmasa original o'zgarishsiz qoladi. Yangi muqova YASALMAYDI.
Xato bo'lsa None qaytadi (eski usulga o'tiladi).
"""
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FONT = ROOT / "reels" / "assets" / "Anton-Regular.ttf"
YELLOW = (255, 214, 0)

PROMPT = """Bu YouTube video muqovasi (thumbnail). Undagi BARCHA matnli yozuvlarni top.
Har biri uchun qaytar:
- "asl": yozuv aynan qanday (ingliz tilida)
- "uz": o'zbek lotin alifbosidagi tarjimasi (qisqa, 1-4 so'z, BOSH HARFDA, o‘ va g‘ bilan: oʻ, gʻ)
- "box": yozuv joylashgan to'rtburchak [ymin, xmin, ymax, xmax], 0-1000 oralig'ida
Faqat JSON qaytar: {"matnlar":[{"asl":"...","uz":"...","box":[0,0,0,0]}]}
Matn bo'lmasa: {"matnlar":[]}
Odam yuzi yoki rasmning o'ziga tegma, faqat matnni ko'rsat."""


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


def video_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else None


def fetch_original(url, dest):
    """YouTube'ning original muqovasini yuklaydi. Topilmasa None."""
    vid = video_id(url)
    if not vid:
        return None
    for name in ("maxresdefault.jpg", "sddefault.jpg", "hqdefault.jpg"):
        try:
            req = urllib.request.Request(f"https://i.ytimg.com/vi/{vid}/{name}", headers={"User-Agent": "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=20).read()
            if len(data) > 5000:  # YouTube kichik "rasm yo'q" o'rniga 120x90 qaytaradi
                dest.write_bytes(data)
                return dest
        except Exception:
            continue
    return None


def read_text(img_path):
    """Gemini: rasmdagi matnlar [{asl, uz, box}] ro'yxati. Xato bo'lsa bo'sh ro'yxat."""
    key = _env("GEMINI_API_KEY")
    if not key:
        return []
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    data = Path(img_path).read_bytes()
    for model in dict.fromkeys([_env("GEMINI_MODEL", "gemini-3.5-flash"), "gemini-2.5-flash"]):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=[types.Part.from_bytes(data=data, mime_type="image/jpeg"), PROMPT],
                config=types.GenerateContentConfig(temperature=0.1, response_mime_type="application/json"))
            m = re.search(r"\{.*\}", resp.text or "", re.S)
            items = json.loads(m.group(0)).get("matnlar", []) if m else []
            return [i for i in items if i.get("uz") and isinstance(i.get("box"), list) and len(i["box"]) == 4]
        except Exception as e:
            print(f"  (Gemini {model} xato: {str(e)[:120]})")
    return []


def render(src, items, out_png):
    """Matn joyini tozalab, o'zbekcha tarjimani shu joyga yozadi."""
    img = cv2.imread(str(src))
    h, w = img.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    boxes = []
    for it in items:
        y0, x0, y1, x1 = [min(1000, max(0, int(v))) for v in it["box"]]
        x0, x1 = int(x0 * w / 1000), int(x1 * w / 1000)
        y0, y1 = int(y0 * h / 1000), int(y1 * h / 1000)
        if x1 <= x0 or y1 <= y0:
            continue
        pad = max(3, int(0.06 * (y1 - y0)))
        cv2.rectangle(mask, (max(0, x0 - pad), max(0, y0 - pad)), (min(w - 1, x1 + pad), min(h - 1, y1 + pad)), 255, -1)
        boxes.append(((x0, y0, x1, y1), str(it["uz"]).strip()))
    if boxes:
        img = cv2.inpaint(img, mask, 7, cv2.INPAINT_TELEA)
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(pil)
    for (x0, y0, x1, y1), text in boxes:
        bw, bh = x1 - x0, y1 - y0
        size = max(10, int(bh * 0.95))
        while True:
            f = ImageFont.truetype(str(FONT), size)
            l, t, r, b = d.textbbox((0, 0), text, font=f)
            if (r - l) <= bw or size <= 10:
                break
            size -= 2
        x = x0 + (bw - (r - l)) // 2 - l
        y = y0 + (bh - (b - t)) // 2 - t
        d.text((x, y), text, font=f, fill=YELLOW, stroke_width=max(2, size // 14), stroke_fill=(0, 0, 0))
    pil.save(out_png)
    return len(boxes)


def make(url, folder):
    """Asl muqova -> folder/muqova_1.png. Yozuv bo'lmasa original, xato bo'lsa None."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    src = fetch_original(url, folder / "asl_original.jpg")
    if not src:
        return None
    items = read_text(src)
    (folder / "asl_matnlar.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    out = folder / "muqova_1.png"
    if items:
        render(src, items, out)
    else:
        Image.open(src).convert("RGB").save(out)
    Image.open(out).convert("RGB").save(folder / "muqova_1.jpg", quality=92)
    return out


if __name__ == "__main__":
    print(make(sys.argv[1], sys.argv[2]))
