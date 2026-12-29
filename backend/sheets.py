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
_actions = deque(maxlen=20000)  # bazaga yoziladigan harakatlar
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


async def flush_actions() -> int:
    """Navbatdagi harakatlarni bazaga yozadi. Xato bo'lsa keyingi urinishda qayta yoziladi."""
    if not _actions:
        return 0
    from backend.db import get_db_context
    from backend.models import ActionLog
    rows = [_actions.popleft() for _ in range(len(_actions))]
    try:
        async with get_db_context() as db:
            db.add_all([ActionLog(telegram_id=t, kind=k, detail=d, created_at=at) for t, k, d, at in rows])
            await db.commit()
        return len(rows)
    except Exception as e:
        _actions.extendleft(reversed(rows))
        logger.warning(f"Harakatlar yozilmadi: {type(e).__name__}")
        return 0


def _record(kind: str, user, detail) -> None:
    _actions.append((user.id, kind, clean(detail), datetime.datetime.utcnow()))
    log(kind, user.id, user.full_name, detail)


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


async def build_stats() -> dict:
    """Dashboard uchun jamlanma sonlar (bazadan, Toshkent vaqti). Shaxsiy ma'lumot yuborilmaydi."""
    from sqlalchemy import select
    from backend.db import get_db_context
    from backend.models import User, DubJob, LinkEvent, Payment

    def day(t):
        return (t + datetime.timedelta(hours=5)).strftime("%Y-%m-%d")

    days, months, sources, active = {}, {}, {}, {}

    def add(t, key, n=1):
        d = day(t)
        for table, k in ((days, d), (months, d[:7])):
            table.setdefault(k, dict.fromkeys(STAT_KEYS, 0))[key] += n

    async with get_db_context() as db:
        for created, source in (await db.execute(select(User.created_at, User.signup_source))).all():
            if created:
                add(created, "users")
                k = (day(created)[:7], source or "noma'lum")
                sources[k] = sources.get(k, 0) + 1
        for created, uid, status in (await db.execute(select(LinkEvent.created_at, LinkEvent.user_id, LinkEvent.status))).all():
            if created:
                add(created, "links")
                if status == "limit":
                    add(created, "limit")
                if uid:
                    for k in (day(created), day(created)[:7]):
                        active.setdefault(k, set()).add(uid)
        for created, status in (await db.execute(select(DubJob.created_at, DubJob.status))).all():
            if created and status in ("completed", "failed"):
                add(created, "videos" if status == "completed" else "failed")
        paid = select(Payment.paid_at, Payment.created_at, Payment.amount).where(Payment.status == "paid")
        for paid_at, created, amount in (await db.execute(paid)).all():
            t = paid_at or created
            if t:
                add(t, "payments")
                add(t, "revenue", amount or 0)

    def rows(table):
        return [[k] + [len(active.get(k, ())) if x == "active" else table[k][x] for x in STAT_KEYS] for k in sorted(table)]

    return {"daily": rows(days), "monthly": rows(months), "sources": [[m, s, n] for (m, s), n in sorted(sources.items())],
            "updated": (datetime.datetime.utcnow() + datetime.timedelta(hours=5)).strftime("%Y-%m-%d %H:%M")}


async def user_table() -> list:
    """/feed faylidagi «Foydalanuvchilar» varag'i: dashboard aynan shu jadvalni ko'rsatadi."""
    from openpyxl import load_workbook
    from backend import funnel

    path, _ = await funnel.build_feed_xlsx()
    try:
        book = load_workbook(path, read_only=True)
        rows = [["" if v is None else v for v in r] for r in book["Foydalanuvchilar"].iter_rows(values_only=True)]
        book.close()
        return rows
    finally:
        os.remove(path)


STAT_KEYS = ["users", "active", "links", "videos", "failed", "limit", "payments", "revenue"]


def send_stats(stats: dict) -> bool:
    try:
        r = requests.post(_url(), json={"secret": os.getenv("SHEETS_SECRET", ""), "rows": [], "stats": stats}, timeout=60)
        return r.status_code == 200 and r.text.strip() == "ok"
    except Exception as e:
        logger.warning(f"Sheets hisobot yozilmadi: {type(e).__name__}")
        return False


async def flush_loop(interval_s: int = 15):
    tick = 0
    while True:
        await asyncio.sleep(interval_s)
        await flush_actions()
        await asyncio.to_thread(flush)
        if _url() and tick % 40 == 1:  # ishga tushgach va keyin har 10 daqiqada
            try:
                stats = await build_stats()
                stats["users"] = await user_table()
                await asyncio.to_thread(send_stats, stats)
            except Exception as e:
                logger.warning(f"Hisobot tayyorlanmadi: {type(e).__name__}")
        tick += 1


async def middleware(handler, event, data):
    """Botdagi har bir xabar va tugma bosilishi (faqat shaxsiy chat)."""
    try:
        user = event.from_user
        message = getattr(event, "message", None) or event
        from backend import feedback
        if user and message.chat.type == "private" and not feedback.is_private_event(user.id, event):
            if hasattr(event, "data"):
                _record("tugma", user, event.data)
            else:
                _record("xabar", user, event.text or f"[{event.content_type}]")
    except Exception:
        pass
    return await handler(event, data)
