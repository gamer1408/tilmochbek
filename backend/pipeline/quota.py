"""Tariff plans and usage quotas (matches the business model document)."""
import os
import logging
import datetime
from typing import Optional, Dict, Any

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from backend.models import User, DubJob
from backend import sheets

logger = logging.getLogger(__name__)

# videos = number of videos per period, days = period length, max_minutes = max single video length
PLANS: Dict[str, Dict[str, Any]] = {
    # Narxlar 19-dek-2026: tannarx ~45 so'm/daqiqa (Groq Whisper + Gemini 3.1 Flash-Lite + qisqartirish, 15% zaxira).
    # Marja o'rtacha 15 daqiqalik video bilan limit TO'LIQ ishlatilganda: haftalik 66%, oylik 53%, VIP 53%.
    "free":    {"key": "free",    "name": "Sinov",          "price": 0,     "videos": 1,  "days": 7,  "max_minutes": 30},
    "weekly":  {"key": "weekly",  "name": "Haftalik",       "price": 19900, "videos": 10, "days": 7,  "max_minutes": 30,
                "old_price": 29900},
    "monthly": {"key": "monthly", "name": "Oylik Standart", "price": 49900, "videos": 35, "days": 30, "max_minutes": 60,
                "old_price": 99900},
    "vip":     {"key": "vip",     "name": "Oylik VIP",      "price": 99900, "videos": 70, "days": 30, "max_minutes": 120,
                "old_price": 199900},
}

REFERRAL_BONUS_VIDEOS = 1          # do'stni olib kelgan odamga (do'st botga kirganda)
INVITED_BONUS_VIDEOS = 1           # taklif havolasi orqali kelgan yangi foydalanuvchiga
REFERRAL_PAID_VIDEOS = {"weekly": 1, "monthly": 3, "vip": 5}  # do'st birinchi marta to'lasa: taklif qilganga bonus video
RENEW_DISCOUNT_PCT = int(os.getenv("RENEW_DISCOUNT_PCT", "20"))  # tarif tugashidan 3 kun oldin, 24 soatlik chegirma


def discount_active(user: Optional[User]) -> int:
    """Faol chegirma foizi (0 = yo'q)."""
    if not user or not getattr(user, "discount_pct", 0) or not getattr(user, "discount_until", None):
        return 0
    return int(user.discount_pct) if user.discount_until > utcnow() else 0


def price_for(user: Optional[User], plan_key: str) -> int:
    """Foydalanuvchi uchun haqiqiy narx (faol chegirma bo'lsa, 100 so'mgacha yaxlitlangan)."""
    base = int(PLANS[plan_key]["price"])
    pct = discount_active(user)
    if not pct or not base:
        return base
    return int(round(base * (100 - pct) / 100 / 100.0) * 100)


async def reward_referrer_on_payment(db: AsyncSession, user: User):
    """Taklif qilingan do'st BIRINCHI marta to'laganda: taklif qilganga do'st tarifiga qarab bonus video.
    Bonus videolar muddatsiz. Qaytaradi: mukofot olgan foydalanuvchi yoki None."""
    try:
        from backend.models import Payment
        user.discount_pct = 0  # to'lov qilindi: chegirma ishlatildi
        await db.commit()
        if not user.referred_by or user.referred_by == user.id:
            return None
        paid = (await db.execute(select(func.count(Payment.id)).where(
            Payment.user_id == user.id, Payment.status == "paid"))).scalar() or 0
        if paid != 1:
            return None
        inviter = (await db.execute(select(User).where(User.id == user.referred_by))).scalar_one_or_none()
        if not inviter:
            return None
        reward = REFERRAL_PAID_VIDEOS.get(effective_plan_key(user), 0)
        if not reward:
            return None
        inviter.bonus_videos = (inviter.bonus_videos or 0) + reward
        await db.commit()
        await db.refresh(inviter)
        sheets.log("referal_mukofot", inviter.telegram_id, inviter.full_name, f"+{reward} video")
        return inviter
    except Exception as e:
        logger.error(f"Referral reward failed: {e}")
        await db.rollback()
        return None


class QuotaError(Exception):
    """Raised when a user is not allowed to start/finish a job (user-facing Uzbek message)."""


def utcnow() -> datetime.datetime:
    return datetime.datetime.utcnow()


def effective_plan_key(user: Optional[User]) -> str:
    if not user:
        return "free"
    key = user.plan or "free"
    if key not in PLANS:
        return "free"
    if key != "free" and (not user.plan_expires_at or user.plan_expires_at < utcnow()):
        return "free"
    return key


def window_start(user: User, plan_key: str) -> datetime.datetime:
    plan = PLANS[plan_key]
    if plan_key == "free":
        return utcnow() - datetime.timedelta(days=plan["days"])
    if user.plan_period_start:
        return user.plan_period_start
    # eski yozuvlar (ustun qo'shilishidan oldingi): boshlanish sanasi kelajakda bo'lib qolmasin
    days = datetime.timedelta(days=plan["days"])
    return min(user.plan_expires_at - days, utcnow() - days) if user.plan_expires_at - days > utcnow() \
        else user.plan_expires_at - days


def videos_total_for(user: Optional[User], plan_key: str) -> int:
    if plan_key != "free" and user is not None and user.plan_videos is not None:
        return int(user.plan_videos)
    return PLANS[plan_key]["videos"]


async def _used_in_window(db: AsyncSession, user_id: int, start: datetime.datetime) -> int:
    return int((await db.execute(select(func.count(DubJob.id)).where(
        DubJob.user_id == user_id, DubJob.status == "completed", DubJob.created_at >= start))).scalar() or 0)


def public_plans() -> list:
    return [p for p in PLANS.values()]


def max_seconds_for(user: Optional[User]) -> float:
    return PLANS[effective_plan_key(user)]["max_minutes"] * 60.0


async def get_usage(db: AsyncSession, user: User, in_flight: int = 0) -> Dict[str, Any]:
    """Returns the user's current plan, used/remaining videos and expiry."""
    plan_key = effective_plan_key(user)
    plan = PLANS[plan_key]
    start = window_start(user, plan_key)
    used = await _used_in_window(db, user.id, start) + max(0, in_flight)
    total = videos_total_for(user, plan_key)
    plan_left = max(0, total - used)
    bonus = int(user.bonus_videos or 0)
    return {
        "plan": plan_key,
        "plan_name": plan["name"],
        "videos_total": total,
        "videos_used": min(used, total),
        "videos_remaining": plan_left + bonus,
        "bonus_videos": bonus,
        "max_minutes": plan["max_minutes"],
        "expires_at": user.plan_expires_at.isoformat() if plan_key != "free" and user.plan_expires_at else None,
        "resets_at": (start + datetime.timedelta(days=plan["days"])).isoformat() if plan_key == "free" else None,
    }


async def ensure_can_start(db: AsyncSession, user: Optional[User], in_flight: int = 0) -> Dict[str, Any]:
    """Raises QuotaError if the user may not start a new dubbing job."""
    if not user:
        raise QuotaError("Dublyaj qilish uchun tizimga kiring (Google yoki Telegram orqali). Birinchi video bepul!")
    usage = await get_usage(db, user, in_flight)
    if usage["videos_remaining"] <= 0:
        raise QuotaError(
            "Sizning videolar limitingiz tugadi. Davom etish uchun tarifni tanlang yoki do'stingizni taklif qilib "
            "+1 bepul video oling."
        )
    return usage


def check_duration_quota(user: Optional[User], duration_seconds: float) -> None:
    """Raises QuotaError if the video is longer than the plan allows."""
    limit = max_seconds_for(user)
    if duration_seconds and duration_seconds > limit:
        mins = int(limit // 60)
        plan_name = PLANS[effective_plan_key(user)]["name"]
        raise QuotaError(
            f"Video juda uzun ({duration_seconds / 60:.0f} daqiqa). '{plan_name}' tarifida eng ko'pi bilan "
            f"{mins} daqiqalik video qabul qilinadi."
        )


async def deduct_job_credits(db: AsyncSession, user_id: Optional[int], duration_seconds: float) -> Optional[int]:
    """
    Call BEFORE the completed DubJob row is inserted. Records dubbed seconds and consumes one
    bonus (referral) video when the plan allowance for the period is already used up.
    """
    if not user_id:
        return None
    try:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if not user:
            return None
        plan_key = effective_plan_key(user)
        start = window_start(user, plan_key)
        used_before = await _used_in_window(db, user_id, start)
        if used_before >= videos_total_for(user, plan_key) and (user.bonus_videos or 0) > 0:
            user.bonus_videos = user.bonus_videos - 1
        user.total_dubbed_seconds = (user.total_dubbed_seconds or 0.0) + (duration_seconds or 0.0)
        await db.commit()
        return int(user.bonus_videos or 0)
    except Exception as e:
        logger.error(f"Failed to update usage for user {user_id}: {e}")
        await db.rollback()
        return None


async def activate_plan(db: AsyncSession, user: User, plan_key: str, days: Optional[int] = None) -> User:
    """Activates (or extends) a paid plan. Used by admin tools / payment confirmation."""
    if plan_key not in PLANS or plan_key == "free":
        raise ValueError("Noto'g'ri tarif.")
    plan = PLANS[plan_key]
    days = days or plan["days"]
    added = max(1, round(plan["videos"] * days / plan["days"]))  # qisqa bonus muddatiga mutanosib video
    now = utcnow()
    current = effective_plan_key(user)
    if current == plan_key:
        # uzaytirish: davr boshi o'zgarmaydi, yangi videolar qoldiqqa qo'shiladi
        total = videos_total_for(user, current) + added
        start = window_start(user, current)
        base = user.plan_expires_at
    else:
        left = 0
        if current != "free" and user.id:  # pullik tarifdan boshqasiga o'tsa, qoldiq yonmaydi
            left = max(0, videos_total_for(user, current) - await _used_in_window(db, user.id, window_start(user, current)))
        total, start, base = added + left, now, now
    user.plan_period_start, user.plan_videos = start, total
    user.plan = plan_key
    user.plan_expires_at = base + datetime.timedelta(days=days)
    await db.commit()
    await db.refresh(user)
    sheets.log("tarif_yoqildi", user.telegram_id, user.full_name, f"{plan_key}, {days} kun, jami {total} video")
    return user


async def grant_referral_bonus(db: AsyncSession, inviter_id: int) -> None:
    inviter = (await db.execute(select(User).where(User.id == inviter_id))).scalar_one_or_none()
    if inviter:
        inviter.bonus_videos = (inviter.bonus_videos or 0) + REFERRAL_BONUS_VIDEOS
        await db.commit()
