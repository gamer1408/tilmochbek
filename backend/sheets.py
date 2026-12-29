"""Har bir harakatni Google Sheets'ga yozish (Apps Script webhook orqali). Sozlanmagan bo'lsa jim turadi.
Asosiy ma'lumot manbai baza; jadval faqat kuzatish uchun nusxa. Xato botni hech qachon to'xtatmaydi."""
import os
import re
import asyncio
import logging
import datetime
from collections import deque

import requests

logger = logging.getLogger("Tilmochbek-Sheets")
_queue = deque(maxlen=5000)
_SECRET_RE = re.compile(r"(login_|link_|tgl:(?:ok|no):)[\w\-]+")


def _url() -> str:
    return os.getenv("SHEETS_WEBHOOK_URL", "").strip()


def clean(text) -> str:
    """Kirish tokenlari yashiriladi; formula sifatida ishlab ketadigan matn zararsizlantiriladi."""
    t = _SECRET_RE.sub(r"\1***", str(text or ""))[:500]
    return "'" + t if t[:1] in ("=", "+", "-", "@") else t


PURPOSES = {
    "havola:limit": "Sotuv: limiti tugaganlarga tarif taklif qilish",
    "havola": "Talab: qaysi videolar so'ralyapti",
    "natija:completed": "Hisob: tayyor bo'lgan videolar",
    "natija:cached": "Tejash: ombordan berilgan videolar",
    "natija:limit": "Sotuv: limiti tugaganlarga tarif taklif qilish",
    "natija": "Sifat: nosozlik va to'xtab qolgan joylar",
    "video_saqlandi": "Ombor: videolar ro'yxati (zaxira)",
    "video_berildi": "Ombor: qaysi video necha marta so'ralyapti",
    "tarif_yoqildi": "Daromad: tarif sotuvlari",
    "tugma": "Voronka: foydalanuvchi qayerda to'xtaydi",
    "xabar": "Qo'llab-quvvatlash: savol va takliflar",
}


def purpose(event: str) -> str:
    return PURPOSES.get(event) or PURPOSES.get(event.split(":")[0], "Kuzatuv")


def log(event: str, telegram_id=None, name: str = "", detail: str = "") -> None:
    if not _url():
        return
    now = datetime.datetime.utcnow() + datetime.timedelta(hours=5)
    _queue.append([now.strftime("%Y-%m-%d %H:%M:%S"), str(telegram_id or ""), clean(name), clean(event), purpose(event), clean(detail)])


def flush() -> int:
    if not _url() or not _queue:
        return 0
    rows = [_queue.popleft() for _ in range(min(200, len(_queue)))]
    try:
        r = requests.post(_url(), json={"secret": os.getenv("SHEETS_SECRET", ""), "rows": rows}, timeout=20)
        if r.status_code != 200 or r.text.strip() != "ok":
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:100]}")
        return len(rows)
    except Exception as e:
        _queue.extendleft(reversed(rows))  # keyingi urinishda qayta yuboriladi
        logger.warning(f"Sheets yozilmadi: {type(e).__name__}")
        return 0


async def flush_loop(interval_s: int = 15):
    while True:
        await asyncio.sleep(interval_s)
        await asyncio.to_thread(flush)


async def middleware(handler, event, data):
    """Botdagi har bir xabar va tugma bosilishi (faqat shaxsiy chat)."""
    try:
        user = event.from_user
        message = getattr(event, "message", None) or event
        if user and message.chat.type == "private":
            if hasattr(event, "data"):
                log("tugma", user.id, user.full_name, event.data)
            else:
                log("xabar", user.id, user.full_name, event.text or f"[{event.content_type}]")
    except Exception:
        pass
    return await handler(event, data)
