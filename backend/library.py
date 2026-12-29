"""Tayyor video kutubxonasi: file_id kesh, bonus hisoblagich, anonim /top."""
import re
import hashlib
import logging
import datetime
from typing import Optional, List, Tuple

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import User, LibraryItem, LibraryRequest, LIBRARY_PUBLIC_LICENSES
from backend import yt
from backend.pipeline.quota import effective_plan_key, window_start

logger = logging.getLogger("Tilmochbek-Library")

# Kutubxona bonusi: tarif oynasi (haftalik/oylik) ichida nechta tayyor video (o'z tarjima limitidan ayirilmaydi)
LIBRARY_BONUS = {"free": 3, "weekly": 10, "monthly": 40, "vip": 9999}
LICENSES = ("own", "cc", "permission", "private")
TOP_MIN_USERS = 3          # /top ro'yxatiga kirish uchun kamida shuncha turli odam so'ragan bo'lishi kerak

_YT_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|live/)([\w\-]{6,})")


def video_key(url: str) -> str:
    vid = yt.video_id(url)
    if vid:
        return vid
    m = _YT_ID.search(url or "")
    if m:
        return m.group(1)
    return "u" + hashlib.sha1((url or "").strip().lower().encode()).hexdigest()[:20]


def utcnow() -> datetime.datetime:
    return datetime.datetime.utcnow()


async def get_item(db: AsyncSession, url: str, voice: str) -> Optional[LibraryItem]:
    res = await db.execute(select(LibraryItem).where(
        LibraryItem.video_key == video_key(url), LibraryItem.voice_gender == voice))
    return res.scalar_one_or_none()


async def get_item_by_id(db: AsyncSession, item_id: int) -> Optional[LibraryItem]:
    return (await db.execute(select(LibraryItem).where(LibraryItem.id == item_id))).scalar_one_or_none()


async def bonus_status(db: AsyncSession, user: User) -> Tuple[int, int]:
    """(ishlatilgan, limit) joriy tarif oynasi uchun."""
    plan_key = effective_plan_key(user)
    start = window_start(user, plan_key)
    used = int((await db.execute(select(func.count(LibraryRequest.id)).where(
        LibraryRequest.user_id == user.id, LibraryRequest.kind == "bonus",
        LibraryRequest.created_at >= start))).scalar() or 0)
    return used, LIBRARY_BONUS.get(plan_key, 0)


async def record_request(db: AsyncSession, user_id: int, item_id: int, kind: str) -> None:
    db.add(LibraryRequest(user_id=user_id, item_id=item_id, kind=kind))
    await db.commit()


async def save_after_dub(db: AsyncSession, user_id: Optional[int], url: str, voice: str, title: str,
                         duration: float, file_id: Optional[str]) -> Optional[LibraryItem]:
    """Dublyaj tugagach videoni kutubxonaga yozadi (litsenziya 'private': ommaviy emas)."""
    if not url or not file_id:
        return None
    item = await get_item(db, url, voice)
    if item is None:
        item = LibraryItem(video_key=video_key(url), voice_gender=voice, url=url[:1000],
                           title=(title or "Video")[:500], duration=duration or 0.0, tg_file_id=file_id)
        db.add(item)
    else:
        item.tg_file_id = file_id
    await db.commit()
    await db.refresh(item)
    if user_id:
        await record_request(db, user_id, item.id, "dub")
    return item


async def register_admin_item(db: AsyncSession, url: str, voice: str, title: str, duration: float,
                              license_: str, credit: Optional[str], file_id: str) -> LibraryItem:
    item = await get_item(db, url, voice)
    if item is None:
        item = LibraryItem(video_key=video_key(url), voice_gender=voice, url=url[:1000])
        db.add(item)
    item.title = (title or item.title or "Video")[:500]
    item.duration = duration or item.duration or 0.0
    item.license = license_ if license_ in LICENSES else "private"
    item.credit = (credit or None)
    item.tg_file_id = file_id
    await db.commit()
    await db.refresh(item)
    return item


async def set_license(db: AsyncSession, item_id: int, license_: str, credit: Optional[str]) -> Optional[LibraryItem]:
    item = await get_item_by_id(db, item_id)
    if not item or license_ not in LICENSES:
        return None
    item.license = license_
    if credit is not None:
        item.credit = credit or None
    await db.commit()
    return item


async def invalidate_file_id(db: AsyncSession, item_id: int) -> None:
    item = await get_item_by_id(db, item_id)
    if item:
        item.tg_file_id = None
        await db.commit()


async def top_items(db: AsyncSession, limit: int = 10, min_users: int = TOP_MIN_USERS) -> List[Tuple[LibraryItem, int]]:
    """Eng ko'p so'ralgan tayyor videolar: faqat soni (turli odamlar) ko'rinadi, kim ekani hech qachon emas."""
    users = func.count(func.distinct(LibraryRequest.user_id))
    rows = (await db.execute(
        select(LibraryItem, users).join(LibraryRequest, LibraryRequest.item_id == LibraryItem.id)
        .where(LibraryItem.tg_file_id.isnot(None))
        .group_by(LibraryItem.id).having(users >= min_users).order_by(users.desc()).limit(limit)
    )).all()
    return [(r[0], int(r[1])) for r in rows]


async def recent_items(db: AsyncSession, limit: int = 15) -> List[Tuple[LibraryItem, int]]:
    users = func.count(func.distinct(LibraryRequest.user_id))
    rows = (await db.execute(
        select(LibraryItem, users).outerjoin(LibraryRequest, LibraryRequest.item_id == LibraryItem.id)
        .group_by(LibraryItem.id).order_by(LibraryItem.id.desc()).limit(limit)
    )).all()
    return [(r[0], int(r[1])) for r in rows]


async def new_public_items(db: AsyncSession, limit: int = 8) -> List[LibraryItem]:
    """Admin qo'shgan/ochiq litsenziyali (own, cc, permission) tayyor videolar: foydalanuvchi soni shart emas."""
    rows = (await db.execute(
        select(LibraryItem).where(LibraryItem.tg_file_id.isnot(None), LibraryItem.license.in_(LIBRARY_PUBLIC_LICENSES))
        .order_by(LibraryItem.id.desc()).limit(limit)
    )).scalars().all()
    return list(rows)


async def public_item_for(db: AsyncSession, url: str) -> Optional[LibraryItem]:
    """Kanaldagi «O'zbekcha eshit» tugmasi uchun: shu videoning admin ochgan (ommaviy) darsi, erkak ovozi birinchi."""
    rows = (await db.execute(
        select(LibraryItem).where(LibraryItem.video_key == video_key(url), LibraryItem.tg_file_id.isnot(None),
                                  LibraryItem.license.in_(LIBRARY_PUBLIC_LICENSES))
        .order_by(LibraryItem.voice_gender.desc()))).scalars().all()   # "male" > "female"
    return rows[0] if rows else None


async def has_request(db: AsyncSession, user_id: int, item_id: int, kind: Optional[str] = None) -> bool:
    q = select(func.count(LibraryRequest.id)).where(LibraryRequest.user_id == user_id, LibraryRequest.item_id == item_id)
    if kind:
        q = q.where(LibraryRequest.kind == kind)
    return int((await db.execute(q)).scalar() or 0) > 0


async def received_items(db: AsyncSession, user_id: int, limit: int = 15) -> List[LibraryItem]:
    """Foydalanuvchi olgan bonus darslar (takrorsiz, eng oxirgisi birinchi). Tarix ichidagi alohida bo'lim uchun."""
    rows = (await db.execute(
        select(LibraryRequest.item_id).where(LibraryRequest.user_id == user_id, LibraryRequest.kind == "bonus")
        .order_by(LibraryRequest.created_at.desc()).limit(200))).scalars().all()
    ids, seen = [], set()
    for i in rows:
        if i not in seen:
            seen.add(i)
            ids.append(i)
        if len(ids) >= limit:
            break
    if not ids:
        return []
    items = {it.id: it for it in (await db.execute(select(LibraryItem).where(LibraryItem.id.in_(ids)))).scalars().all()}
    return [items[i] for i in ids if i in items and items[i].tg_file_id]


async def lesson_for(db: AsyncSession, url: str) -> Optional[LibraryItem]:
    """Kanal tugmasi uchun: shu videoning tayyor versiyasi. Ochiq (ommaviy) birinchi, keyin erkak ovozi.
    Litsenziyasi yopiq bo'lsa ham tayyor dublyaj bor bo'lsa topiladi (havola bo'yicha so'rashda ham shunday ishlaydi)."""
    rows = (await db.execute(
        select(LibraryItem).where(LibraryItem.video_key == video_key(url), LibraryItem.tg_file_id.isnot(None)))).scalars().all()
    if not rows:
        return None
    rows.sort(key=lambda i: (0 if i.is_public else 1, 0 if i.voice_gender == "male" else 1, -(i.id or 0)))
    return rows[0]


async def publish_admin_items(db: AsyncSession, admin_user_ids: List[int]) -> int:
    """Adminlar o'zi dublyaj qilgan, lekin yopiq qolib ketgan videolarni bonus darsga ochadi. Nechta o'zgargani qaytadi."""
    if not admin_user_ids:
        return 0
    ids = [r for r in (await db.execute(
        select(LibraryRequest.item_id).where(LibraryRequest.user_id.in_(admin_user_ids), LibraryRequest.kind == "dub"))).scalars().all()]
    if not ids:
        return 0
    items = (await db.execute(select(LibraryItem).where(
        LibraryItem.id.in_(set(ids)), LibraryItem.tg_file_id.isnot(None),
        (LibraryItem.license.is_(None)) | (LibraryItem.license == "private")))).scalars().all()
    for it in items:
        it.license = "own"
    if items:
        await db.commit()
    return len(items)
