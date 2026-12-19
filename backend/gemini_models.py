"""Gemini model tanlovi: Google eski modellarni yangi kalitlarga yopib qo'yadi (404 'no longer available').
Bu modul ishlamaydigan modelni eslab qoladi va kalitga ochiq bo'lgan modellar ro'yxatidan eng mosini tanlaydi."""
import re
import logging

logger = logging.getLogger(__name__)

# Asosiy: 3.1 Flash-Lite (test: to'liqroq ma'no, siljish kam, 6x arzon); zaxira: 3.5 Flash. Ro'yxatda bo'lmasa, kalit ochiq modellardan topiladi.
PREFERRED = ["gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"]  # testda Lite yutdi (19-dek)
_dead: set = set()
_discovered: list = []
_SKIP = ("image", "live", "tts", "audio", "native", "embed", "robot", "computer", "customtools", "vision", "lite-preview")


def is_missing(err) -> bool:
    s = str(err)
    return "404" in s or "NOT_FOUND" in s or "no longer available" in s


def mark_dead(name: str):
    _dead.add(name)


def _rank(name: str):
    nums = [int(x) for x in re.findall(r"\d+", name.split("gemini-")[-1])[:2]] or [0]
    lite = "lite" in name
    preview = "preview" in name
    return (lite, preview, [-n for n in nums])  # oddiy, barqaror, eng yangisi birinchi


def discover(client) -> list:
    """Kalit ochiq bo'lgan Flash modellar (bir marta so'raladi)."""
    global _discovered
    if _discovered:
        return _discovered
    try:
        names = []
        for m in client.models.list():
            n = (getattr(m, "name", "") or "").replace("models/", "")
            acts = getattr(m, "supported_actions", None) or []
            if n.startswith("gemini-") and "flash" in n and not any(k in n for k in _SKIP) \
                    and (not acts or "generateContent" in acts):
                names.append(n)
        _discovered = sorted(set(names), key=_rank)
        logger.info(f"Kalit ochiq Gemini modellar: {_discovered[:6]}")
    except Exception as e:
        logger.warning(f"Modellar ro'yxatini olib bo'lmadi: {e}")
    return _discovered


def candidates(client, configured: str) -> list:
    base = [m for m in dict.fromkeys([configured] + PREFERRED) if m and m not in _dead]
    if not base:  # hammasi 404 bo'lgan: ro'yxatdan qidiramiz
        base = [m for m in discover(client) if m not in _dead][:3]
    return base
