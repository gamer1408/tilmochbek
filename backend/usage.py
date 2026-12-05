"""LLM token hisoblagichi: har bir Gemini/Gemma chaqiruvida qancha token ketganini yozib boradi.

Fayl: storage/usage.jsonl (har qator = bitta chaqiruv). /xarajat buyrug'i shundan hisoblaydi.
Narxlar (1 mln token uchun, USD) env orqali o'zgartiriladi: PRICE_GEMINI_IN, PRICE_GEMINI_OUT.
Standart: gemini-2.5-flash = 0.30 kirish / 2.50 chiqish (thinking tokenlari ham chiqish narxida).
"""
import json
import os
import time
import logging
from pathlib import Path
from backend.config import STORAGE_DIR

logger = logging.getLogger(__name__)
_FILE = Path(STORAGE_DIR) / "usage.jsonl"
USD_TO_UZS = float(os.getenv("USD_TO_UZS", "12500"))


def _price(kind: str, model: str = "") -> float:
    """1 mln token narxi (USD). Google sahifasidagi narxlar; o'zgarsa PRICE_GEMINI_IN / PRICE_GEMINI_OUT bilan yozib qo'ying."""
    m = (model or "").lower()
    if "lite" in m:
        d = {"in": 0.25, "out": 1.50}
    elif "2.5" in m:
        d = {"in": 0.30, "out": 2.50}
    else:  # 3.x Flash: ehtiyot uchun yuqori narx
        d = {"in": 1.50, "out": 9.00}
    return float(os.getenv(f"PRICE_GEMINI_{kind.upper()}", d[kind]))


def log_usage(service: str, model: str, response=None, ok: bool = True, segments: int = 0):
    """response.usage_metadata dan token sonlarini oladi. Hech qachon xato ko'tarmaydi."""
    try:
        um = getattr(response, "usage_metadata", None)
        rec = {
            "t": int(time.time()), "service": service, "model": model, "ok": bool(ok), "segments": segments,
            "in": int(getattr(um, "prompt_token_count", 0) or 0),
            "out": int(getattr(um, "candidates_token_count", 0) or 0),
            "think": int(getattr(um, "thoughts_token_count", 0) or 0),
        }
        _FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception as e:  # hisoblagich asosiy ishni to'xtatmasin
        logger.debug(f"usage log failed: {e}")


def summary(days: int = 1) -> dict:
    since = time.time() - days * 86400
    tot = {"calls": 0, "in": 0, "out": 0, "think": 0, "segments": 0, "by_service": {}}
    if not _FILE.exists():
        return {**tot, "usd": 0.0, "uzs": 0}
    for line in _FILE.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("t", 0) < since:
            continue
        s = tot["by_service"].setdefault(r["service"], {"calls": 0, "in": 0, "out": 0, "think": 0})
        for d in (tot, s):
            d["calls"] += 1
            d["in"] += r.get("in", 0)
            d["out"] += r.get("out", 0)
            d["think"] += r.get("think", 0)
        tot["segments"] += r.get("segments", 0)
        if r["service"] == "gemini":  # faqat pullik Gemini narxlanadi (Gemma/Groq emas)
            m = r.get("model", "")
            tot["_usd"] = tot.get("_usd", 0.0) + (r.get("in", 0) * _price("in", m)
                                                 + (r.get("out", 0) + r.get("think", 0)) * _price("out", m)) / 1_000_000
    usd = tot.pop("_usd", 0.0)
    return {**tot, "usd": round(usd, 4), "uzs": int(usd * USD_TO_UZS)}
