#!/usr/bin/env python3
"""YouTube havolasini Gemini'ga beradi va muqova uchun ENG YAXSHI soniyalarni JSON ko'rinishda oladi.
Javob: {"kadrlar":[{"soniya":134.5,"sabab":"...","yuz":true}, ...]}  (eng yaxshisi birinchi)
Xato bo'lsa bo'sh ro'yxat qaytadi (eski avtomatik tanlash ishlaydi)."""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PROMPT = """Bu YouTube videosi uchun eng kuchli THUMBNAIL (muqova) kadrini tanla.
Kadr talablari: odam yuzi aniq va katta, hissiyot kuchli (hayrat, jiddiylik, quvonch), ko'zlar ochiq,
harakatdan xira emas, ekranda subtitr/yozuv/logotip ustma-ust tushmagan, fon toza, yorug'lik yaxshi.
Reklama, intro va slayd kadrlarni tanlama. Odam bo'lmasa, mavzuni eng yaxshi ko'rsatadigan toza kadrni ol.
5 ta nomzod ber, eng yaxshisi birinchi. Soniya videoning boshidan, aniq (kasr bilan, masalan 134.5).
FAQAT JSON qaytar:
{"kadrlar":[{"soniya":0.0,"sabab":"qisqa o'zbekcha sabab","yuz":true}]}"""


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


def kadr_soniyalari(url, duration=None, save_to=None):
    key = _env("GEMINI_API_KEY")
    if not key or not url:
        return []
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    for model in dict.fromkeys([_env("GEMINI_MODEL", "gemini-3.5-flash"), "gemini-2.5-flash"]):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=types.Content(parts=[types.Part(file_data=types.FileData(file_uri=url)), types.Part(text=PROMPT)]),
                config=types.GenerateContentConfig(temperature=0.2, response_mime_type="application/json"))
            m = re.search(r"\{.*\}", resp.text or "", re.S)
            items = json.loads(m.group(0)).get("kadrlar", []) if m else []
            out = []
            for it in items:
                try:
                    t = float(it.get("soniya"))
                except Exception:
                    continue
                if t < 0 or (duration and t > duration):
                    continue
                out.append({"soniya": round(t, 1), "sabab": str(it.get("sabab", ""))[:160], "yuz": bool(it.get("yuz", True))})
            if out:
                if save_to:
                    Path(save_to).write_text(json.dumps({"kadrlar": out}, ensure_ascii=False, indent=2), encoding="utf-8")
                return out
        except Exception as e:
            print(f"  (Gemini kadr {model}: {str(e)[:120]})", flush=True)
    return []


if __name__ == "__main__":
    print(json.dumps({"kadrlar": kadr_soniyalari(sys.argv[1])}, ensure_ascii=False, indent=2))
