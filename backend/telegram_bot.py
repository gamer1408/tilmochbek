import os
import re
import html
import uuid
import time
import asyncio
import logging
from pathlib import Path
from typing import Optional, Dict, Tuple, Set

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.enums import ParseMode
from sqlalchemy import select

from backend.config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME, TEMP_DIR, PUBLIC_BASE_URL, ADMIN_TELEGRAM_IDS,
    PAYMENT_INFO, SUPPORT_CONTACT, FILE_TTL_HOURS,
)
from backend.models import User, Recommendation, UserRecommendation, PartnerWaitlist
from backend import storage, sheets, tg_store, yt, big_upload
from backend.db import get_db_context
from backend.service import execute_dubbing, friendly_error
from backend.pipeline.downloader import get_youtube_duration
from backend.billing import click_enabled, create_click_payment
from backend.pipeline.quota import (
    PLANS, QuotaError, deduct_job_credits, get_usage, ensure_can_start, check_duration_quota, activate_plan, grant_referral_bonus, REFERRAL_BONUS_VIDEOS,
    INVITED_BONUS_VIDEOS, REFERRAL_PAID_VIDEOS, effective_plan_key, RENEW_DISCOUNT_PCT, price_for, discount_active,
)

logger = logging.getLogger("Tilmochbek-TelegramBot")

bot: Optional[Bot] = None
dp: Optional[Dispatcher] = None
bot_task: Optional[asyncio.Task] = None

YOUTUBE_URL_REGEX = re.compile(
    r"(https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:\S*&)?v=|shorts/|live/)|youtu\.be/)[\w\-]{6,}[^\s]*)",
    re.IGNORECASE,
)
TG_UPLOAD_LIMIT = 49 * 1024 * 1024          # Bot API: files up to 50 MB can be sent


def _shrink_for_telegram(src: Path, duration: float) -> Optional[Path]:
    """50 MB dan katta videoni Telegram limitiga (~46 MB) siqadi. Imkonsiz bo'lsa None."""
    import subprocess
    from backend.config import FFMPEG_PATH
    if duration <= 0 or duration > 40 * 60:
        return None
    total_kbps = int(46 * 1024 * 8 / duration)
    video_kbps = total_kbps - 96
    if video_kbps < 250:
        return None
    dst = src.with_name(src.stem + "_tg.mp4")
    cmd = [FFMPEG_PATH, "-y", "-i", str(src), "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-preset", "veryfast",
           "-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.4)}k", "-bufsize", f"{video_kbps * 2}k",
           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(dst)]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=900)
        return dst if dst.exists() and dst.stat().st_size <= TG_UPLOAD_LIMIT else None
    except Exception:
        return None
TG_DOWNLOAD_LIMIT = 20 * 1024 * 1024        # Bot API: files up to 20 MB can be downloaded
PENDING_TTL = 600

_pending: Dict[str, Tuple[str, int, float]] = {}   # token -> (url, telegram_user_id, created)
_pending_link: Dict[str, Optional[int]] = {}        # token -> LinkEvent.id (havolalar jurnali)
_busy_users: Set[int] = set()
_tasks: Set[asyncio.Task] = set()


def esc(text: str) -> str:
    return html.escape(text or "", quote=False)


_admin_cache: Dict[int, Tuple[bool, float]] = {}


async def is_admin_user(bot_: Bot, uid: int) -> bool:
    """ADMIN_TELEGRAM_IDS yoki to'lov kanali admini. Oldin faqat ro'yxat tekshirilar va kanal admini jim rad etilardi."""
    if uid in ADMIN_TELEGRAM_IDS:
        return True
    hit = _admin_cache.get(uid)
    if hit and time.time() - hit[1] < 120:
        return hit[0]
    ok = False
    try:
        from backend.config import PAYMENT_CHANNEL_ID
        if PAYMENT_CHANNEL_ID:
            m = await bot_.get_chat_member(PAYMENT_CHANNEL_ID, uid)
            ok = str(getattr(m.status, "value", m.status)) in ("creator", "administrator")
    except Exception as e:
        logger.debug(f"admin check failed: {e}")
    _admin_cache[uid] = (ok, time.time())
    return ok


def is_public_url(url: str) -> bool:
    return url.startswith("https://") and "localhost" not in url and "127.0.0.1" not in url


def main_keyboard() -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton(text="💎 Tariflar", callback_data="show_plans"),
        InlineKeyboardButton(text="ℹ️ Qo'llanma", callback_data="show_help"),
    ], [InlineKeyboardButton(text="🎁 TOP-10 darslar", callback_data="top10")],
        [InlineKeyboardButton(text="📂 Videolarim", callback_data="history"),
        InlineKeyboardButton(text="⭐ Tavsiyalar", callback_data="show_recs")],
        [InlineKeyboardButton(text="🤝 Hamkorlik", callback_data="partner")]]
    if is_public_url(PUBLIC_BASE_URL):
        rows.insert(0, [InlineKeyboardButton(text="🌐 Veb-sayt", url=PUBLIC_BASE_URL)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def voice_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👨 Erkak ovozi (Sardor)", callback_data=f"v:male:{token}"),
        InlineKeyboardButton(text="👩 Ayol ovozi (Madina)", callback_data=f"v:female:{token}"),
    ]])


async def safe_edit(msg: types.Message, text: str, **kw):
    try:
        await msg.edit_text(text, **kw)
    except Exception as e:  # "message is not modified", flood limits etc. must never break a job
        logger.debug(f"edit_text skipped: {e}")


_MAGNET_RE = re.compile(r"(ig|tt|yt|fb|tg)_[a-z0-9_]{1,28}")


def _clean_src(s: str) -> str:
    return re.sub(r"[^a-z0-9_]", "", (s or "").lower())[:32]


def source_from_start(arg: Optional[str]) -> str:
    """start= belgisidan foydalanuvchi qayerdan kelganini aniqlaydi (/feed hisobotidagi «Manba» ustuni)."""
    if not arg:
        return "bot"
    if arg.startswith("ref_"):
        return "taklif"
    if arg.startswith(("link_", "buy_")) or arg == "hamkor":
        return "sayt"
    if arg.startswith(("t_", "v_")):
        return _clean_src(arg.split("__", 1)[1] if "__" in arg else "") or "kanal"
    return _clean_src(arg) or "bot"


async def get_or_create_telegram_user(tg_user: types.User, start_arg: Optional[str] = None) -> User:
    """Finds or registers a Telegram user; supports web account linking (link_) and referrals (ref_)."""
    async with get_db_context() as db:
        if start_arg and start_arg.startswith("link_"):
            web_user = (await db.execute(select(User).where(User.telegram_link_code == start_arg))).scalar_one_or_none()
            if web_user:
                web_user.telegram_id = tg_user.id
                web_user.telegram_username = tg_user.username
                web_user.telegram_link_code = None
                await db.commit()
                await db.refresh(web_user)
                return web_user

        user = (await db.execute(select(User).where(User.telegram_id == tg_user.id))).scalar_one_or_none()
        if user:
            return user

        referrer_id = None
        if start_arg and start_arg.startswith("ref_") and start_arg[4:].isdigit():
            referrer_id = int(start_arg[4:])
        full_name = f"{tg_user.first_name or ''} {tg_user.last_name or ''}".strip() or "Telegram Foydalanuvchi"
        if referrer_id and not (await db.execute(select(User.id).where(User.id == referrer_id))).scalar_one_or_none():
            referrer_id = None  # mavjud bo'lmagan havola
        new_user = User(email=None, full_name=full_name, telegram_id=tg_user.id,
                        telegram_username=tg_user.username, referred_by=referrer_id,
                        bonus_videos=INVITED_BONUS_VIDEOS if referrer_id else 0,
                        signup_source=source_from_start(start_arg))
        db.add(new_user)
        await db.commit()
        await db.refresh(new_user)
        if referrer_id and referrer_id != new_user.id:
            await grant_referral_bonus(db, referrer_id)
        return new_user


# ---------- bonus va chegirma xabarlari ----------

async def notify_referral_reward(inviter: User, friend: User):
    if not bot or not inviter or not inviter.telegram_id:
        return
    fname = esc(friend.full_name or "do'stingiz")
    try:
        await bot.send_message(
            inviter.telegram_id,
            f"🎉 <b>Bonus!</b> Siz taklif qilgan do'stingiz ({fname}) tarif sotib oldi.\n"
            f"💎 Sizga <b>+{REFERRAL_PAID_VIDEOS.get(effective_plan_key(friend), 0)} video</b> qo'shildi.\n\nYana do'st taklif qilish: /taklif",
            parse_mode=ParseMode.HTML, reply_markup=main_keyboard())
    except Exception as e:
        logger.warning(f"Referral reward message failed: {e}")


def _renew_offer_text(user: User, pct: int) -> str:
    lines = [f"⏳ <b>Tarifingiz {user.plan_expires_at + __import__('datetime').timedelta(hours=5):%d.%m} kuni tugaydi.</b>\n",
             f"🎁 Faqat siz uchun: keyingi <b>24 soat</b> ichida uzaytirsangiz <b>−{pct}% chegirma</b>:\n"]
    for p in PLANS.values():
        if p["price"]:
            new = price_for(user, p["key"])
            lines.append(f"• {p['name']}: <s>{p['price']:,}</s> → <b>{new:,} so'm</b>".replace(",", " "))
    lines.append("\nChegirma 24 soatdan keyin o'z-o'zidan bekor bo'ladi. 👇")
    return "\n".join(lines)


async def renew_offer_loop(interval_s: int = 1800):
    """Har 30 daqiqada: tarifi 2-3 kun ichida tugaydiganlarga bir martalik 24 soatlik chegirma."""
    import datetime as _dt
    while True:
        try:
            now = _dt.datetime.utcnow()
            async with get_db_context() as db:
                rows = (await db.execute(select(User).where(
                    User.plan != "free", User.plan_expires_at > now + _dt.timedelta(days=2),
                    User.plan_expires_at <= now + _dt.timedelta(days=3)))).scalars().all()
                for u in rows:
                    if not u.telegram_id or (u.renew_offer_for and u.renew_offer_for == u.plan_expires_at):
                        continue
                    u.discount_pct = RENEW_DISCOUNT_PCT
                    u.discount_until = now + _dt.timedelta(hours=24)
                    u.renew_offer_for = u.plan_expires_at
                    await db.commit()
                    try:
                        await bot.send_message(u.telegram_id, _renew_offer_text(u, RENEW_DISCOUNT_PCT),
                                               parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
                    except Exception as e:
                        logger.warning(f"Renew offer not sent to {u.telegram_id}: {e}")
        except Exception as e:
            logger.error(f"renew_offer_loop error: {e}")
        await asyncio.sleep(interval_s)


# ---------- hamkorlik (waitlist) ----------

PARTNER_TEXT = (
    "🤝 <b>Tilmochbek hamkorlik dasturi</b>\n\n"
    "Auditoriyangizni xorijiy bilimlar bilan tanishtiring va har bir to'lovdan daromad oling.\n\n"
    "💰 <b>Standart tariflardan 15%</b>, <b>Premium'dan 10%</b> (Premium tez kunda)\n"
    "🔁 Mijoz qayta to'lasa, <b>12 oy davomida</b> har safar ulush olasiz\n"
    "🎁 Havolangiz orqali kelganlarga birinchi xaridda <b>+2 bonus video</b>\n"
    "🏆 50 ta to'lovchi mijozga yetganda <b>+100 000 so'm bonus</b>\n\n"
    "<b>Misol:</b> oyiga 10 ta «Oylik» va 2 ta «VIP» → <b>~105 000 so'm</b>, mijozlar qolsa, har oy.\n\n"
    "💳 Balans 50 000 so'mdan oshsa, har dushanba kartangizga.\n\n"
    "⏳ Dastur tez orada ochiladi. Hozir waitlistga qo'shiling: birinchi hamkorlar boshqalardan oldin "
    "ulanadi va eng yaxshi shartlarni oladi."
)


async def _waitlist_info(tg_id: int):
    """(navbatdagi raqam yoki None, jami)."""
    from sqlalchemy import func
    async with get_db_context() as db:
        total = (await db.execute(select(func.count(PartnerWaitlist.id)))).scalar() or 0
        row = (await db.execute(select(PartnerWaitlist).where(PartnerWaitlist.telegram_id == tg_id))).scalar_one_or_none()
        pos = None
        if row:
            pos = (await db.execute(select(func.count(PartnerWaitlist.id)).where(PartnerWaitlist.id <= row.id))).scalar()
        return pos, int(total)


async def _join_waitlist(tg_user: types.User, source: str = "bot"):
    """Waitlistga qo'shadi (takror bosilsa qayta yozmaydi). Qaytaradi: (raqam, jami, yangimi)."""
    pos, _ = await _waitlist_info(tg_user.id)
    if pos:
        async with get_db_context() as db:  # username o'zgargan bo'lsa yangilab qo'yamiz
            row = (await db.execute(select(PartnerWaitlist).where(PartnerWaitlist.telegram_id == tg_user.id))).scalar_one_or_none()
            if row and row.telegram_username != tg_user.username:
                row.telegram_username = tg_user.username
                await db.commit()
        p, t = await _waitlist_info(tg_user.id)
        return p, t, False
    user = await get_or_create_telegram_user(tg_user)
    full_name = f"{tg_user.first_name or ''} {tg_user.last_name or ''}".strip()
    async with get_db_context() as db:
        db.add(PartnerWaitlist(telegram_id=tg_user.id, telegram_username=tg_user.username, full_name=full_name,
                               language_code=getattr(tg_user, "language_code", None),
                               is_premium=bool(getattr(tg_user, "is_premium", False)), user_id=user.id, source=source))
        try:
            await db.commit()
        except Exception:
            await db.rollback()  # bir vaqtda ikki marta bosilgan
    p, t = await _waitlist_info(tg_user.id)
    for aid in (ADMIN_TELEGRAM_IDS if bot else []):
        try:
            uname = f"@{tg_user.username}" if tg_user.username else "username yo'q"
            await bot.send_message(aid, f"🤝 Yangi hamkor waitlistda: <a href=\"tg://user?id={tg_user.id}\">{esc(full_name) or 'profil'}</a> "
                                        f"({esc(uname)}, id {tg_user.id}), manba: {source}. Jami: {t}\n"
                                        f"To'liq ro'yxat: /waitlist", parse_mode=ParseMode.HTML)
        except Exception:
            pass
    return p, t, True


def _joined_text(pos: int, total: int) -> str:
    return (
        "🎉 <b>Siz hamkorlar waitlistiga qo'shildingiz!</b>\n\n"
        f"🎟 Navbatdagi raqamingiz: <b>№{pos}</b>\n"
        f"👥 Hozir waitlistda: <b>{total}</b> kishi\n\n"
        "Dastur ochilishi bilan aynan shu botda sizga birinchilardan bo'lib xabar beramiz va shaxsiy "
        "hamkorlik havolangizni yuboramiz. Erta qo'shilganlar ulanishda ustunlikka ega bo'ladi.\n\n"
        "Rahmat! 🤝"
    )


def partner_keyboard(pos: Optional[int]) -> InlineKeyboardMarkup:
    first = (InlineKeyboardButton(text=f"✅ Waitlistdasiz · №{pos}", callback_data="partner_wl") if pos
             else InlineKeyboardButton(text="📝 Waitlistga qo'shilish", callback_data="partner_wl"))
    rows = [[first]]
    if is_public_url(PUBLIC_BASE_URL):
        rows.append([InlineKeyboardButton(text="🌐 Batafsil hisob-kitob", url=PUBLIC_BASE_URL.rstrip("/") + "/#hamkorlik")])
    rows.append(back_row("home"))
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def handle_partner_callback(query: types.CallbackQuery):
    pos, _ = await _waitlist_info(query.from_user.id)
    await query.answer()
    await safe_edit(query.message, PARTNER_TEXT, reply_markup=partner_keyboard(pos), parse_mode=ParseMode.HTML)


async def handle_partner_join_callback(query: types.CallbackQuery):
    pos, total, new = await _join_waitlist(query.from_user, "bot")
    await query.answer("✅ Waitlistga qo'shildingiz!" if new else f"Siz allaqachon waitlistdasiz: №{pos}")
    await safe_edit(query.message, _joined_text(pos, total), reply_markup=partner_keyboard(pos), parse_mode=ParseMode.HTML)


async def handle_partner_command(message: types.Message):
    pos, _ = await _waitlist_info(message.from_user.id)
    await message.answer(PARTNER_TEXT, reply_markup=partner_keyboard(pos), parse_mode=ParseMode.HTML)


async def build_waitlist_xlsx() -> Tuple[str, int]:
    """Waitlistdagi har bir odamning to'liq ma'lumoti bilan Excel fayl. Qaytaradi: (fayl yo'li, soni)."""
    import datetime as _dt
    from sqlalchemy import func
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from backend.models import DubJob
    tz = _dt.timedelta(hours=5)  # Toshkent
    async with get_db_context() as db:
        rows = (await db.execute(select(PartnerWaitlist).order_by(PartnerWaitlist.id))).scalars().all()
        data = []
        for n, r in enumerate(rows, 1):
            u = (await db.execute(select(User).where(User.telegram_id == r.telegram_id))).scalar_one_or_none()
            jobs = invited = 0
            ref_name = ""
            if u:
                jobs = (await db.execute(select(func.count(DubJob.id)).where(DubJob.user_id == u.id,
                                                                            DubJob.status == "completed"))).scalar() or 0
                invited = (await db.execute(select(func.count(User.id)).where(User.referred_by == u.id))).scalar() or 0
                if u.referred_by:
                    ru = (await db.execute(select(User).where(User.id == u.referred_by))).scalar_one_or_none()
                    if ru:
                        ref_name = f"{ru.full_name} (@{ru.telegram_username})" if ru.telegram_username else ru.full_name
            link = f"https://t.me/{r.telegram_username}" if r.telegram_username else f"tg://user?id={r.telegram_id}"
            data.append([
                n, r.full_name or "", f"@{r.telegram_username}" if r.telegram_username else "", link, r.telegram_id,
                r.language_code or "", "ha" if r.is_premium else "yo'q", r.source or "",
                (r.created_at + tz).strftime("%Y-%m-%d %H:%M") if r.created_at else "",
                (u.plan or "free") if u else "", (u.plan_expires_at + tz).strftime("%Y-%m-%d") if u and u.plan_expires_at else "",
                (u.created_at + tz).strftime("%Y-%m-%d") if u and u.created_at else "",
                jobs, round((u.total_dubbed_seconds or 0) / 60) if u else 0, invited, ref_name,
            ])
    wb = Workbook()
    ws = wb.active
    ws.title = "Hamkorlar waitlist"
    head = ["№", "Ism", "Username", "Yozish havolasi", "Telegram ID", "Til", "Telegram Premium", "Manba",
            "Qo'shilgan vaqt (Toshkent)", "Botdagi tarif", "Tarif tugashi", "Botga kirgan sana",
            "Tarjima qilgan videolar", "Tarjima qilgan daqiqa", "Taklif qilgan odamlari", "Uni kim taklif qilgan"]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="121212")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for row in data:
        ws.append(row)
        cell = ws.cell(row=ws.max_row, column=4)
        cell.hyperlink = row[3]
        cell.font = Font(color="1F5FBF", underline="single")
    for i, w in enumerate([5, 24, 18, 30, 14, 6, 10, 8, 18, 12, 12, 14, 12, 12, 12, 26], 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    path = str(Path(TEMP_DIR) / f"hamkorlar_waitlist_{_dt.datetime.utcnow() + tz:%Y-%m-%d_%H-%M}.xlsx")
    wb.save(path)
    return path, len(data)


async def handle_waitlist_admin(message: types.Message):
    """Admin: /waitlist - hamkorlar navbati: qisqa ro'yxat + to'liq Excel fayl."""
    if not await is_admin_user(message.bot, message.from_user.id):
        return
    path, total = await build_waitlist_xlsx()
    async with get_db_context() as db:
        rows = (await db.execute(select(PartnerWaitlist).order_by(PartnerWaitlist.id.desc()).limit(15))).scalars().all()
    lines = [f"<b>🤝 Hamkorlar waitlisti: {total} kishi</b>", "Oxirgi 15 tasi:"]
    for r in rows:
        u = f"@{esc(r.telegram_username)}" if r.telegram_username else f'<a href="tg://user?id={r.telegram_id}">profil</a>'
        lines.append(f"{r.id}. {esc(r.full_name or '')} · {u} · {r.source}")
    await message.answer("\n".join(lines), parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    try:
        await message.answer_document(FSInputFile(path), caption=f"📊 To'liq ro'yxat ({total} kishi): Excel'da oching.")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------- commands ----------

def start_text(user: User, usage: dict) -> str:
    left = int(usage.get("videos_remaining") or 0)
    if usage.get("plan") in (None, "free") and left > 0 and not (user.total_dubbed_seconds or 0):
        gift = "🎁 Birinchi video bizdan bepul: natijani ko'ring, keyin qaror qiling."
    else:
        gift = f"🎁 Qolgan videolar: <b>{left}</b> ({esc(usage['plan_name'])})"
    return (
        f"👋 <b>Assalomu alaykum, {esc(user.full_name)}!</b>\n\n"
        "Dunyoning eng yaxshi darslari ingliz tilida. Siz esa ularni <b>bugunoq o'zbek tilida</b> ko'rasiz.\n\n"
        "🎬 YouTube havolasini tashlang: bir necha daqiqadan keyin video o'zbekcha gapiradi, pastda subtitr bilan.\n"
        f"{gift}\n\n"
        "👇 Qayerdan boshlashni bilmayapsizmi? TOP-10 tayyor darsni oching.\n"
        "Buyruqlar: /tarif · /tarix · /profil · /taklif · /yordam"
    )


def back_row(target: str = "home", text: str = "⬅️ Orqaga"):
    return [InlineKeyboardButton(text=text, callback_data=target)]


def back_kb(target: str = "home", text: str = "⬅️ Orqaga") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[back_row(target, text)])


async def _login_confirm(message: types.Message, token: str):
    """Saytdan kelgan kirish so'rovi: egasidan tasdiq so'raymiz (boshqa birov havola yuborib aldamasligi uchun)."""
    from backend import tg_login
    await get_or_create_telegram_user(message.from_user)
    if not tg_login.is_pending(token):
        await message.answer("⌛ Bu kirish havolasi eskirgan. Saytda «Telegram orqali kirish» tugmasini qayta bosing.")
        return
    await message.answer(
        "🔐 <b>Tilmochbek saytiga kirish</b>\n\nSayt sizning Telegram hisobingiz bilan kirishni so'rayapti. "
        "Buni siz boshlagan bo'lsangiz, tasdiqlang.\n<i>Agar siz so'ramagan bo'lsangiz, «Bekor qilish»ni bosing.</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Tasdiqlayman", callback_data=f"tgl:ok:{token}"),
            InlineKeyboardButton(text="✖️ Bekor qilish", callback_data=f"tgl:no:{token}")]]))


async def handle_login_callback(query: types.CallbackQuery):
    from backend import tg_login
    parts = (query.data or "").split(":", 2)
    if len(parts) < 3:
        await query.answer()
        return
    action, token = parts[1], parts[2]
    if action == "no":
        tg_login.cancel(token)
        await query.answer()
        await safe_edit(query.message, "✖️ Kirish bekor qilindi.")
        return
    user = await get_or_create_telegram_user(query.from_user)
    if tg_login.approve(token, user.id):
        await query.answer("Tayyor!")
        await safe_edit(query.message, "✅ <b>Kirish tasdiqlandi.</b> Saytga qaytishingiz mumkin, u o'zi ochiladi.",
                        parse_mode=ParseMode.HTML)
    else:
        await query.answer("Havola eskirgan", show_alert=True)
        await safe_edit(query.message, "⌛ Bu kirish havolasi eskirgan. Saytda qayta urinib ko'ring.")


async def handle_start_command(message: types.Message):
    parts = (message.text or "").split(maxsplit=1)
    arg0 = parts[1].strip() if len(parts) > 1 else ""
    if arg0.startswith("login_"):
        await _login_confirm(message, arg0[6:])
        return
    if arg0.startswith("buy_"):
        # saytdagi "Sotib olish" tugmasi: foydalanuvchini tarif ekraniga olib boramiz
        await get_or_create_telegram_user(message.from_user, arg0)
        await handle_plans_command(message)
        return
    if arg0 == "hamkor":
        # saytdagi «Waitlistga qo'shilish» tugmasi: darhol navbatga qo'shamiz va tugma bosilgan holatini ko'rsatamiz
        pos, total, _new = await _join_waitlist(message.from_user, "sayt")
        await message.answer(PARTNER_TEXT, parse_mode=ParseMode.HTML)
        await message.answer(_joined_text(pos, total), reply_markup=partner_keyboard(pos), parse_mode=ParseMode.HTML)
        return
    if arg0 == "top10" or _MAGNET_RE.fullmatch(arg0):
        # reels/postdagi sovg'a havolasi: t.me/bot?start=top10, Instagram izoh-voronkasi: start=ig_dars va h.k.
        user = await get_or_create_telegram_user(message.from_user, arg0)
        from backend import funnel
        async with get_db_context() as db:
            usage = await get_usage(db, user)
        await message.answer(start_text(user, usage), reply_markup=main_keyboard(), parse_mode=ParseMode.HTML)
        await funnel.send_top10(message)
        return
    if arg0.startswith("t_"):
        # kanaldagi «Butun darsni o'zbekcha eshit» tugmasi: t.me/bot?start=t_<tasodifiy ID>[__manba]
        user = await get_or_create_telegram_user(message.from_user, arg0)
        await _send_recommendation(message, user, arg0[2:].split("__", 1)[0])
        return
    user = await get_or_create_telegram_user(message.from_user, arg0 or None)
    # eski kanal postlari: start=v_<YouTube ID>[__manba] -> havolani oddiy yuborilgandek qabul qilamiz
    vid = ""
    if arg0.startswith("v_"):
        vid = arg0[2:].split("__", 1)[0]
        if not re.fullmatch(r"[\w\-]{6,20}", vid):
            vid = ""
    url = f"https://www.youtube.com/watch?v={vid}" if vid else ""
    async with get_db_context() as db:
        usage = await get_usage(db, user)
    await message.answer(start_text(user, usage), reply_markup=main_keyboard(), parse_mode=ParseMode.HTML)
    if url:
        await _offer_voice(message, user, url, source="kanal")


async def handle_home_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    async with get_db_context() as db:
        usage = await get_usage(db, user)
    await query.answer()
    await safe_edit(query.message, start_text(user, usage), reply_markup=main_keyboard(), parse_mode=ParseMode.HTML)


def _keep_text() -> str:
    return ("Tayyor videolar doimiy saqlanadi" if storage.enabled()
            else f"Tayyor fayllar serverda {int(FILE_TTL_HOURS)} soat saqlanadi")


def help_text() -> str:
    return (
        "ℹ️ <b>Qo'llanma</b>\n\n"
        "• YouTube havolasini yuboring (youtube.com yoki youtu.be)\n"
        "• Yoki 20 MB gacha video fayl yuboring\n"
        "• Dublyaj odatda 1–3 daqiqa oladi\n"
        f"• {_keep_text()}\n\n"
        "/tarif — tariflar va to'lov\n/tarix — videolarim va yuklab olish havolalari\n/profil — qolgan videolar\n/tavsiya — siz ochgan tavsiya videolar\n/taklif — do'st taklif qilib +1 video oling"
        + (f"\n\nYordam: {esc(SUPPORT_CONTACT)}" if SUPPORT_CONTACT else "")
    )


def plans_text() -> str:
    lines = ["💎 <b>Tariflar</b>\n"]
    for p in PLANS.values():
        price = "Bepul" if p["price"] == 0 else f"{p['price']:,}".replace(",", " ") + " so'm"
        old = f" <s>{p['old_price']:,}</s>".replace(",", " ") if p.get("old_price") else ""
        lines.append(f"• <b>{p['name']}</b> — {price}{old}\n   {p['videos']} ta video / {p['days']} kun, "
                     f"har biri {p['max_minutes']} daqiqagacha")
    lines.append("\n👇 Kerakli tarifni tanlang, to'lov usulini ko'rsataman.")
    return "\n".join(lines)


def plans_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"💳 {p['name']} — {p['price']:,} so'm".replace(",", " "), callback_data=f"buy:{p['key']}")]
            for p in PLANS.values() if p["price"] > 0]
    rows.append(back_row("home"))
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def handle_buy_callback(query: types.CallbackQuery):
    """Tarif tanlandi: Click yoqilgan bo'lsa usul tanlanadi, aks holda to'g'ridan-to'g'ri karta/chek ekrani."""
    from backend import tg_payments
    plan_key = (query.data or "").split(":", 1)[-1]
    if plan_key not in PLANS or plan_key == "free":
        await query.answer()
        return
    if not click_enabled():
        await tg_payments.show_manual(query, plan_key)
        return
    user = await get_or_create_telegram_user(query.from_user)
    try:
        async with get_db_context() as db:
            _, url = await create_click_payment(db, user, plan_key)
    except ValueError:
        await tg_payments.show_manual(query, plan_key)
        return
    p = PLANS[plan_key]
    amount = price_for(user, plan_key)
    await query.answer()
    await safe_edit(
        query.message,
        f"💎 <b>{p['name']}</b> — <b>{amount:,} so'm</b>"
        + (f" <s>{p['price']:,}</s> (−{discount_active(user)}%)" if amount != p['price'] else "")
        + f"\n{p['videos']} ta video / {p['days']} kun\n\n"
        "To'lov usulini tanlang:".replace(",", " "),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Click orqali (avtomatik)", url=url)],
            [InlineKeyboardButton(text="🧾 Karta orqali (chek yuborish)", callback_data=f"manual:{plan_key}")],
            back_row("show_plans", "⬅️ Tariflarga qaytish")]),
    )


async def handle_help_callback(query: types.CallbackQuery):
    await query.answer()
    await safe_edit(query.message, help_text(), parse_mode=ParseMode.HTML, reply_markup=back_kb())


async def handle_plans_callback(query: types.CallbackQuery):
    await query.answer()
    await safe_edit(query.message, plans_text(), parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())


async def handle_plans_command(message: types.Message):
    await message.answer(plans_text(), parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())


async def handle_help_command(message: types.Message):
    await message.answer(help_text(), parse_mode=ParseMode.HTML, reply_markup=back_kb("home", "🏠 Bosh menyu"))


async def _profile_text(user: User) -> str:
    async with get_db_context() as db:
        usage = await get_usage(db, user, 1 if user.telegram_id in _busy_users else 0)
    exp = f"\nTarif muddati: <b>{usage['expires_at'][:10]}</b> gacha" if usage["expires_at"] else ""
    return (
        f"👤 <b>{esc(user.full_name)}</b>\nTarif: <b>{esc(usage['plan_name'])}</b>{exp}\n"
        f"Ishlatilgan: <b>{usage['videos_used']}/{usage['videos_total']}</b>\n"
        f"Qolgan videolar: <b>{usage['videos_remaining']}</b> (shundan bonus: {usage['bonus_videos']})\n"
        f"Eng uzun video: {usage['max_minutes']} daqiqa"
    )


def _profile_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 Tariflar", callback_data="show_plans")], back_row("home")])


async def handle_profile_command(message: types.Message):
    user = await get_or_create_telegram_user(message.from_user)
    await message.answer(await _profile_text(user), parse_mode=ParseMode.HTML, reply_markup=_profile_kb())


async def handle_profile_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    await query.answer()
    await safe_edit(query.message, await _profile_text(user), parse_mode=ParseMode.HTML, reply_markup=_profile_kb())


async def handle_referral_command(message: types.Message):
    user = await get_or_create_telegram_user(message.from_user)
    link = f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=ref_{user.id}"
    await message.answer(
        "🎁 <b>Do'stlaringizni taklif qiling va bonus oling</b>\n\n"
        f"👤 Do'stingiz havolangiz orqali kirsa: sizga <b>+{REFERRAL_BONUS_VIDEOS} video</b>, unga ham <b>+{INVITED_BONUS_VIDEOS} video</b> sovg'a\n"
        "💎 Do'stingiz birinchi marta tarif sotib olsa, sizga bonus video:\n"
        f"Haftalik <b>+{REFERRAL_PAID_VIDEOS['weekly']}</b> · Oylik <b>+{REFERRAL_PAID_VIDEOS['monthly']}</b> · VIP <b>+{REFERRAL_PAID_VIDEOS['vip']}</b>\n"
        "🔁 Har bir to'lovchi do'st uchun. Bonus videolar muddatsiz!\n\n"
        f"🔗 Sizning havolangiz:\n{link}",
        parse_mode=ParseMode.HTML, reply_markup=back_kb("home", "🏠 Bosh menyu"),
    )


async def handle_id_command(message: types.Message):
    await message.answer(f"Sizning Telegram ID: <code>{message.from_user.id}</code>", parse_mode=ParseMode.HTML)


async def handle_activate_command(message: types.Message):
    """Admin only: /activate <telegram_id> <plan> [days]  (after a manual payment is confirmed)."""
    if not await is_admin_user(message.bot, message.from_user.id):
        return
    args = (message.text or "").split()[1:]
    if len(args) < 2 or not args[0].isdigit() or args[1] not in PLANS or args[1] == "free":
        await message.answer("Format: /activate <telegram_id> <weekly|monthly|vip> [kun]")
        return
    days = int(args[2]) if len(args) > 2 and args[2].isdigit() else None
    async with get_db_context() as db:
        user = (await db.execute(select(User).where(User.telegram_id == int(args[0])))).scalar_one_or_none()
        if not user:
            await message.answer("Foydalanuvchi topilmadi (u avval /start bosishi kerak).")
            return
        user = await activate_plan(db, user, args[1], days)
    await message.answer(f"✅ {user.full_name}: {PLANS[args[1]]['name']} {user.plan_expires_at:%Y-%m-%d} gacha yoqildi.")
    try:
        await message.bot.send_message(int(args[0]), f"✅ <b>{PLANS[args[1]]['name']}</b> tarifi yoqildi! "
                                       f"Muddat: {user.plan_expires_at:%Y-%m-%d} gacha.", parse_mode=ParseMode.HTML)
    except Exception:
        pass


# ---------- dubbing flow ----------

async def handle_unsupported_link(message: types.Message):
    await message.reply(UNSUPPORTED_TEXT)


async def handle_youtube_message(message: types.Message):
    match = YOUTUBE_URL_REGEX.search(message.text or "")
    if not match:
        return
    user = await get_or_create_telegram_user(message.from_user)
    await _offer_voice(message, user, match.group(1))


async def _offer_voice(message: types.Message, user: User, url: str, source: str = "bot"):
    """Havola qabul qilindi: limitni tekshiradi va ovoz tanlashni so'raydi (Telegram kanal tugmasidan ham shu yerga keladi)."""
    from backend import funnel
    link_id = await funnel.log_link(user, url, source)
    try:
        async with get_db_context() as db:
            await ensure_can_start(db, user, 1 if message.from_user.id in _busy_users else 0)
    except QuotaError as e:
        await funnel.update_link(link_id, "limit", error=str(e))
        await message.answer(f"⚠️ {esc(str(e))}\n\n{plans_text()}", parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
        return
    if message.from_user.id in _busy_users:
        await funnel.update_link(link_id, "busy")
        await message.answer("⏳ Avvalgi videongiz hali tayyorlanmoqda. Tugagach yangisini yuboring.")
        return

    now = time.time()
    for k in [k for k, v in _pending.items() if now - v[2] > PENDING_TTL]:
        _pending.pop(k, None)
        _pending_link.pop(k, None)
    # filtr: video tarifdagi uzunlik limitiga sig'sagina davom etamiz
    try:
        seconds = await asyncio.wait_for(asyncio.to_thread(get_youtube_duration, url), 25)
        check_duration_quota(user, seconds)
    except QuotaError as e:
        await funnel.update_link(link_id, "limit", error=str(e))
        await message.answer(f"⚠️ {esc(str(e))}\n\n{plans_text()}", parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
        return
    except asyncio.TimeoutError:
        pass  # aniqlanmadi: yuklashdan keyingi tekshiruv baribir ishlaydi

    token = uuid.uuid4().hex[:10]
    _pending[token] = (url, message.from_user.id, now)
    _pending_link[token] = link_id
    await message.reply("🎙 Qaysi ovozda dublyaj qilamiz?", reply_markup=voice_keyboard(token))


async def handle_voice_choice(query: types.CallbackQuery):
    try:
        _, gender, token = (query.data or "").split(":", 2)
    except ValueError:
        await query.answer()
        return
    entry = _pending.pop(token, None)
    link_id = _pending_link.pop(token, None)
    if not entry or entry[1] != query.from_user.id:
        await query.answer("Havola eskirgan. Qayta yuboring.", show_alert=True)
        return
    from backend import funnel
    if query.from_user.id in _busy_users:
        await funnel.update_link(link_id, "busy")
        await query.answer("Avvalgi video tayyorlanmoqda.", show_alert=True)
        return
    await query.answer()
    user = await get_or_create_telegram_user(query.from_user)
    try:
        async with get_db_context() as db:
            await ensure_can_start(db, user)
        if await _deliver_cached(query.message, user, entry[0], gender):
            await funnel.update_link(link_id, "cached")
            return
    except QuotaError as e:
        await funnel.update_link(link_id, "limit", error=str(e))
        await query.message.answer(f"⚠️ {esc(str(e))}\n\n{plans_text()}", parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
        return
    status_msg = await query.message.edit_text("⏳ Dublyaj boshlanmoqda...")
    _spawn(process_job(query.message.chat.id, status_msg, entry[0], True, user, gender, query.from_user.id, link_id))


async def handle_video_message(message: types.Message):
    user = await get_or_create_telegram_user(message.from_user)
    media = message.video or message.document
    if not media:
        return
    if (media.file_size or 0) > TG_DOWNLOAD_LIMIT:
        await message.reply("⚠️ Telegram botlar 20 MB dan katta fayllarni qabul qila olmaydi. "
                            "Videoni YouTube'ga joylab havolasini yuboring.")
        return
    if message.from_user.id in _busy_users:
        await message.reply("⏳ Avvalgi videongiz hali tayyorlanmoqda.")
        return
    from backend import funnel
    link_id = await funnel.log_link(user, f"fayl: {getattr(media, 'file_name', None) or 'video'}", "fayl")
    try:
        async with get_db_context() as db:
            await ensure_can_start(db, user)
    except QuotaError as e:
        await funnel.update_link(link_id, "limit", error=str(e))
        await message.answer(f"⚠️ {esc(str(e))}\n\n{plans_text()}", parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
        return

    status_msg = await message.reply("⏳ Fayl yuklab olinmoqda...")
    try:
        info = await message.bot.get_file(media.file_id)
        folder = TEMP_DIR / "telegram_uploads"
        folder.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^\w.\-]", "_", getattr(media, "file_name", None) or "video.mp4")
        local_path = str(folder / f"{uuid.uuid4().hex}_{safe_name}")
        await message.bot.download_file(info.file_path, local_path)
    except Exception as e:
        logger.warning(f"Telegram upload download failed: {e}")
        await safe_edit(status_msg, "❌ Faylni yuklab bo'lmadi. Qayta urinib ko'ring yoki YouTube havolasini yuboring.")
        return
    _spawn(process_job(message.chat.id, status_msg, local_path, False, user, "male", message.from_user.id, link_id))


def _spawn(coro):
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def process_job(chat_id: int, status_msg: types.Message, source: str, is_youtube: bool,
                      user: User, voice_gender: str, tg_id: int, link_id: Optional[int] = None):
    _busy_users.add(tg_id)
    job_id = uuid.uuid4().hex
    from backend import funnel
    await funnel.update_link(link_id, "started", job_id=job_id)
    labels = {"Navbat": "⏳", "Yuklab olish": "🎬 [1/5]", "AI Transkripsiya": "🎙️ [2/5]", "AI Tarjima": "🌐 [3/5]",
              "Ovoz Sintezi": "🗣️ [4/5]", "Miksing": "🎞️ [5/5]"}

    async def progress(step: str, pct: int, message: str):
        await safe_edit(status_msg, f"{labels.get(step, '⏳')} {message}")

    try:
        result = await execute_dubbing(job_id=job_id, source=source, is_youtube=is_youtube,
                                       voice_gender=voice_gender, user=user, progress=progress)
        out_path = Path(result["out_file"])
        title = result["title"]
        caption = f"✅ <b>{esc(title[:200])}</b>\n⏱ {result['duration'] / 60:.1f} daqiqa · 🎙 Tilmochbek"
        link = f"{PUBLIC_BASE_URL}/d/{job_id}" if is_public_url(PUBLIC_BASE_URL) else None
        kb = _result_kb(job_id)
        # Katta videoni qayta siqish (Railway'da sekin va sifatni buzadi) o'rniga yuklab olish havolasi beramiz.
        if out_path.stat().st_size > TG_UPLOAD_LIMIT and os.getenv("TG_SHRINK", "0") == "1":
            await safe_edit(status_msg, "🗜 Video Telegram uchun siqilmoqda...")
            small = await asyncio.to_thread(_shrink_for_telegram, out_path, float(result.get("duration") or 0))
            if small:
                out_path = small
        big_sent = False
        if big_upload.enabled() and TG_UPLOAD_LIMIT < out_path.stat().st_size <= big_upload.LIMIT:
            await safe_edit(status_msg, "🚀 Dublyaj tayyor! Video yuborilmoqda...")
            try:
                mid = await big_upload.send(status_msg.bot, chat_id, out_path, float(result.get("duration") or 0), kb)
                big_sent = True
            except Exception as e:
                logger.warning(f"katta video yuborilmadi: {e}")
        if big_sent:
            await status_msg.delete()
            if is_youtube:
                copy = await big_upload.bot_copy(status_msg.bot, chat_id, mid, tg_store.chat_id())
                await tg_store.save_dub(status_msg.bot, user, source, voice_gender,
                                        title, float(result.get("duration") or 0), copy)
            await _send_counted_note(status_msg.bot, chat_id, user)
        elif out_path.stat().st_size <= TG_UPLOAD_LIMIT:
            await safe_edit(status_msg, "🚀 Dublyaj tayyor! Video yuborilmoqda...")
            sent = await status_msg.bot.send_video(chat_id=chat_id, video=FSInputFile(str(out_path), filename="tilmochbek.mp4"),
                                                   supports_streaming=True, reply_markup=kb)
            await status_msg.delete()
            if is_youtube:
                await tg_store.save_dub(status_msg.bot, user, source, voice_gender,
                                        title, float(result.get("duration") or 0), sent)
            await _send_counted_note(status_msg.bot, chat_id, user)
        elif link:
            await safe_edit(status_msg,
                            f"{caption}\n\n▶️ Video katta (Telegram 50 MB dan oshiq fayl yubormaydi), shu sababli havola orqali ko'rasiz va xohlasangiz yuklab olasiz. "
                            f"{_link_note()} Keyinroq ham /tarix orqali topasiz.",
                            parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await safe_edit(status_msg, f"{caption}\n\n⚠️ Video 50 MB dan katta. Uni veb-saytdan yuklab oling.",
                            parse_mode=ParseMode.HTML)
        from backend import funnel
        _spawn(funnel.maybe_invite_quiz(chat_id, getattr(user, "id", None)))
    except Exception as e:
        await safe_edit(status_msg, f"❌ {esc(friendly_error(e))}", parse_mode=ParseMode.HTML)
    finally:
        _busy_users.discard(tg_id)



# ---------- avval tayyorlangan dublyaj (bir xil video + ovoz qayta ishlanmaydi) ----------

def _link_btn_text() -> str:
    return "▶️ Ko'rish va yuklab olish" if storage.enabled() else f"▶️ Ko'rish va yuklab olish ({int(FILE_TTL_HOURS)} soat)"


def _link_note() -> str:
    return "Havola doimiy ishlaydi." if storage.enabled() else f"Havola {int(FILE_TTL_HOURS)} soat amal qiladi."


# Tayyor video ham yangi video kabi bir xil ko'rinishda beriladi (jami ~7 soniya)
_READY_STEPS = ("🎬 [1/5] Video va audio oqimlari tayyorlanmoqda...",
                "🎙️ [2/5] Nutq matnga aylantirilmoqda (Whisper)...",
                "🌐 [3/5] O'zbek tiliga tabiiy tarjima qilinmoqda...",
                "🗣️ [4/5] O'zbekcha neyron ovoz sintezlanmoqda...",
                "🎞️ [5/5] Audio va video birlashtirilmoqda...")
READY_STEP_SECONDS = 1.4
UNSUPPORTED_TEXT = "⚠️ Playlist va jonli efirlarni qabul qilmaymiz. Bitta video havolasini yuboring."


def _result_kb(job_id: str, link_ok: bool = True) -> InlineKeyboardMarkup:
    share = [InlineKeyboardButton(text="📤 Do'stga ulashish", callback_data="share")]
    if not link_ok or not is_public_url(PUBLIC_BASE_URL):
        return InlineKeyboardMarkup(inline_keyboard=[share])
    link = f"{PUBLIC_BASE_URL}/d/{job_id}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=_link_btn_text(), url=link)],
        [InlineKeyboardButton(text="📄 Subtitr (.srt)", url=f"{link}/srt"),
         InlineKeyboardButton(text="📂 Videolarim", callback_data="history")],
        share])


def share_caption(user_id: int) -> str:
    return ("🎬 Videoni o'zbek tilida tomosha qiling!\n\n"
            f"<b>@{TELEGRAM_BOT_USERNAME}</b>\n"
            f"👉 https://t.me/{TELEGRAM_BOT_USERNAME}?start=ref_{user_id}")


async def handle_share_callback(query: types.CallbackQuery):
    """Ulashish uchun nusxa: video + bot nomi qalin yozilgan izoh va taklif havolasi."""
    await query.answer()
    user = await get_or_create_telegram_user(query.from_user)
    msg = query.message
    video = getattr(msg, "video", None)
    if video:
        await msg.bot.send_video(chat_id=msg.chat.id, video=video.file_id, caption=share_caption(user.id),
                                 parse_mode=ParseMode.HTML)
    else:
        await msg.bot.send_message(msg.chat.id, share_caption(user.id), parse_mode=ParseMode.HTML)
    await msg.bot.send_message(msg.chat.id, f"👆 Shu xabarni do'stingizga uzating. U kirsa, sizga "
                                            f"+{REFERRAL_BONUS_VIDEOS} video qo'shiladi.")


async def _send_counted_note(bot_: Bot, chat_id: int, user: User) -> None:
    try:
        async with get_db_context() as db:
            usage = await get_usage(db, await db.get(User, user.id))
        await bot_.send_message(chat_id, f"✅ Limitingizdan 1 ta video ayirildi. Qoldi: {usage['videos_remaining']} ta.")
    except Exception as e:
        logger.warning(f"note failed: {e}")


async def _deliver_cached(msg: types.Message, user: User, url: str, gender: str) -> bool:
    """Shu video shu ovozda avval dublyaj qilingan bo'lsa, qayta ishlamasdan izohsiz yuboradi.
    Tarjima limitidan yangi video kabi ayiriladi. True = javob berildi."""
    import json
    from backend.models import DubJob
    from backend.pipeline.cache_manager import get_cached_dub
    try:
        cached = await asyncio.to_thread(get_cached_dub, url, gender) or {}
        item = await tg_store.find(url, gender)
        path = cached.get("output_path")
        local = Path(path) if path and not storage.is_remote(path) else None
        upload = bool(local and local.exists() and local.stat().st_size <= TG_UPLOAD_LIMIT)
        big = bool(local and local.exists() and big_upload.enabled()
                   and TG_UPLOAD_LIMIT < local.stat().st_size <= big_upload.LIMIT)
        if not item and not upload and not big and not (cached and is_public_url(PUBLIC_BASE_URL)):
            return False
        duration = float((item.duration if item else 0) or cached.get("duration") or 0)
        title = (item.title if item else None) or cached.get("title") or "Video"
        try:
            check_duration_quota(user, duration)
        except QuotaError:
            return False                      # tarif uzunlik chegarasi: oddiy yo'l xabar beradi

        _busy_users.add(msg.chat.id)          # kutish paytida ikkinchi so'rov limitni chetlab o'tmasin
        try:
            for text in _READY_STEPS:
                await safe_edit(msg, text)
                await asyncio.sleep(READY_STEP_SECONDS)
            job_id = uuid.uuid4().hex
            kb = _result_kb(job_id, bool(path))
            if item:
                await tg_store.send(msg.bot, msg.chat.id, item.tg_file_id, reply_markup=kb)
                await msg.delete()
            elif upload:
                sent = await msg.bot.send_video(chat_id=msg.chat.id, video=FSInputFile(str(local), filename="tilmochbek.mp4"),
                                                supports_streaming=True, reply_markup=kb)
                await msg.delete()
                await tg_store.save_dub(msg.bot, user, url, gender, title, duration, sent)
            elif big:
                mid = await big_upload.send(msg.bot, msg.chat.id, local, duration, kb)
                await msg.delete()
                copy = await big_upload.bot_copy(msg.bot, msg.chat.id, mid, tg_store.chat_id())
                await tg_store.save_dub(msg.bot, user, url, gender, title, duration, copy)
            else:                             # 50 MB dan katta: havola orqali
                await safe_edit(msg, f"✅ <b>{esc(title[:200])}</b>\n\n{_link_note()}", parse_mode=ParseMode.HTML, reply_markup=kb)
            async with get_db_context() as db:
                await deduct_job_credits(db, user.id, duration)
                db.add(DubJob(
                    id=job_id, user_id=user.id, youtube_url=url[:1000], video_title=title[:500],
                    video_duration=duration, voice_gender=gender, status="completed", progress=100, step="Completed",
                    video_url=cached.get("video_url"), output_path=path, thumbnail=cached.get("thumbnail"),
                    segments_json=json.dumps(cached.get("segments", []), ensure_ascii=False)))
                await db.commit()
        finally:
            _busy_users.discard(msg.chat.id)
        sheets.log("video_berildi", user.telegram_id, user.full_name,
                   f"{tg_store.code(item.id) if item else ''} {url} {gender}")
        await _send_counted_note(msg.bot, msg.chat.id, user)
        from backend import funnel
        _spawn(funnel.maybe_invite_quiz(msg.chat.id, user.id))
        return True
    except Exception as e:
        logger.warning(f"cached delivery failed: {e}")
        return False


# ---------- Tavsiyalar (kanaldagi tugma -> bot -> sayt) ----------

def _minutes(sec) -> str:
    return f"{float(sec or 0) / 60:.1f}"


async def _send_recommendation(message: types.Message, user: User, rid: str):
    """t.me/bot?start=t_<ID>: tavsiya videoning veb-sahifasiga tugma beradi va uni foydalanuvchining Tavsiyalariga qo'shadi."""
    rec = None
    if re.fullmatch(r"[a-z0-9]{6,16}", rid or ""):
        async with get_db_context() as db:
            rec = await db.get(Recommendation, rid)
            if rec and rec.active:
                have = (await db.execute(select(UserRecommendation.id).where(
                    UserRecommendation.user_id == user.id, UserRecommendation.rec_id == rid))).first()
                if not have:
                    db.add(UserRecommendation(user_id=user.id, rec_id=rid))
                    await db.commit()
            else:
                rec = None
    if not rec:
        async with get_db_context() as db:
            usage = await get_usage(db, user)
        await message.answer("😕 Bu video topilmadi yoki olib tashlangan.\n\n" + start_text(user, usage),
                             reply_markup=main_keyboard(), parse_mode=ParseMode.HTML)
        return
    text = (f"🎬 <b>{esc(rec.title[:200])}</b>\n⏱ {_minutes(rec.duration)} daqiqa · 🎙 O'zbekcha dublyaj\n\n"
            "Tugmani bosing: video darrov ochiladi, xohlasangiz yuklab olasiz.\n"
            "⭐ Bu video «Tavsiyalar» bo'limida saqlanadi: /tavsiya")
    rows = []
    if is_public_url(PUBLIC_BASE_URL):
        rows.append([InlineKeyboardButton(text="▶️ Videoni ko'rish", url=f"{PUBLIC_BASE_URL}/v/{rec.id}")])
    else:
        text += f"\n\n{PUBLIC_BASE_URL}/v/{rec.id}"
    rows.append([InlineKeyboardButton(text="⭐ Tavsiyalarim", callback_data="show_recs"),
                 InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="home")])
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def _recs_view(user: User):
    async with get_db_context() as db:
        rows = (await db.execute(
            select(Recommendation).join(UserRecommendation, UserRecommendation.rec_id == Recommendation.id)
            .where(UserRecommendation.user_id == user.id, Recommendation.active == True)  # noqa: E712
            .order_by(UserRecommendation.created_at.desc()).limit(15))).scalars().all()
    if not rows:
        return ("⭐ <b>Tavsiyalar</b>\n\nHali tavsiya videolar yo'q. Kanalimizdagi «▶️ Butun darsni o'zbekcha eshit» tugmasini "
                "bossangiz, o'sha video shu yerda doimiy saqlanadi."), InlineKeyboardMarkup(inline_keyboard=[back_row("home", "🏠 Bosh menyu")])
    lines = ["⭐ <b>Tavsiyalar</b>", "Siz ochgan tavsiya videolar. Doimiy saqlanadi, tarjima limitidan ayirilmaydi.\n"]
    buttons = []
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. {esc(r.title[:70])} · {_minutes(r.duration)} daq")
        if is_public_url(PUBLIC_BASE_URL):
            buttons.append([InlineKeyboardButton(text=f"▶️ {i}. {r.title[:34]}", url=f"{PUBLIC_BASE_URL}/v/{r.id}")])
    buttons.append(back_row("home", "🏠 Bosh menyu"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def handle_recs_command(message: types.Message):
    user = await get_or_create_telegram_user(message.from_user)
    text, kb = await _recs_view(user)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_recs_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    text, kb = await _recs_view(user)
    await query.answer()
    await safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


# ---------- tarix: oxirgi videolar va 24 soatlik havolalar ----------

async def _history_view(user: User):
    from backend.models import DubJob
    async with get_db_context() as db:
        rows = (await db.execute(select(DubJob).where(DubJob.user_id == user.id, DubJob.status == "completed")
                                 .order_by(DubJob.created_at.desc()).limit(12))).scalars().all()
        n_rec = len((await db.execute(
            select(UserRecommendation.id).join(Recommendation, UserRecommendation.rec_id == Recommendation.id)
            .where(UserRecommendation.user_id == user.id, Recommendation.active == True))).all())  # noqa: E712
    ttl = FILE_TTL_HOURS * 3600
    now = time.time()
    live, expired = [], []
    in_chat = []
    for j in rows:
        if not j.output_path:
            in_chat.append(j)
            continue
        if storage.is_remote(j.output_path):
            live.append((j, None))                       # omborda: abadiy
            continue
        p = Path(j.output_path) if j.output_path else None
        if p and p.exists():
            live.append((j, max(0.0, ttl - (now - p.stat().st_mtime))))
        else:
            expired.append(j)
    rec_row = [InlineKeyboardButton(text=f"⭐ Tavsiyalar ({n_rec})", callback_data="show_recs")] if n_rec else None
    if not rows:
        kb_rows = ([rec_row] if rec_row else []) + [back_row("home")]
        return "📂 <b>Videolarim</b>\n\nHali dublyaj yo'q. YouTube havolasini yuboring.", InlineKeyboardMarkup(inline_keyboard=kb_rows)
    lines = ["📂 <b>Videolarim</b>", f"{_keep_text()}. Tugmani bossangiz video ochiladi, xohlasangiz yuklab olasiz.\n"]
    buttons = []
    for j, left in live[:8]:
        if left is None:
            lines.append(f"• {esc(j.video_title[:60])}")
        else:
            h, m = int(left // 3600), int(left % 3600 // 60)
            lines.append(f"• {esc(j.video_title[:60])} — <i>{h} soat {m} daq qoldi</i>")
        buttons.append([InlineKeyboardButton(text=f"▶️ {j.video_title[:36]}", url=f"{PUBLIC_BASE_URL}/d/{j.id}")])
    for j in in_chat[:4]:
        lines.append(f"• {esc(j.video_title[:60])} — shu chatda yuborilgan")
    for j in expired[:4]:
        lines.append(f"⌛ {esc(j.video_title[:60])} — muddati tugagan")
    if expired:
        lines.append("\nMuddati tugagan videoni qayta kerak bo'lsa, havolasini yuboring.")
    if rec_row:
        buttons.append(rec_row)
    buttons.append(back_row("home", "🏠 Bosh menyu"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def handle_history_command(message: types.Message):
    user = await get_or_create_telegram_user(message.from_user)
    text, kb = await _history_view(user)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_history_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    text, kb = await _history_view(user)
    await query.answer()
    await safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_publish_callback(query: types.CallbackQuery):
    """Admin: kontent.bat yuborgan postni kanalga ko'chiradi (copyMessage: fayllar qayta yuklanmaydi)."""
    if not await is_admin_user(query.bot, query.from_user.id):
        await query.answer("Ruxsat yo'q", show_alert=True)
        return
    data = query.data or ""
    if data == "pubx":
        await query.answer("Yuborilmadi")
        await safe_edit(query.message, "❌ Kanalga yuborilmadi.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
        return
    try:
        _, pdf_id, channel = data.split(":", 2)
        pdf_id = int(pdf_id)
    except Exception:
        await query.answer("Tugma buzuq", show_alert=True)
        return
    preview = query.message.reply_to_message
    if not preview:
        await query.answer("Post topilmadi", show_alert=True)
        return
    chat_id = query.message.chat.id
    await safe_edit(query.message, "⏳ Kanalga yuborilmoqda...", reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
    try:
        target = int(channel) if channel.lstrip("-").isdigit() else channel
        sent = await query.bot.copy_message(chat_id=target, from_chat_id=chat_id, message_id=preview.message_id,
                                            reply_markup=preview.reply_markup)
        if pdf_id:
            try:
                reply_kw = {"reply_parameters": types.ReplyParameters(message_id=sent.message_id)}
            except AttributeError:
                reply_kw = {"reply_to_message_id": sent.message_id}
            await query.bot.copy_message(chat_id=target, from_chat_id=chat_id, message_id=pdf_id, **reply_kw)
        await query.answer("Yuborildi")
        await safe_edit(query.message, f"✅ Kanalga yuborildi ({channel}).", reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
    except Exception as e:
        logger.warning("publish failed: %s", e)
        await query.answer()
        await safe_edit(query.message, f"⚠️ Yuborib bo'lmadi: {str(e)[:200]}\nBot kanalda admin ekanini tekshiring.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))


async def handle_xarajat_command(message: types.Message):
    """Admin: /xarajat [kun] - LLM token sarfi va taxminiy narxi."""
    if not await is_admin_user(message.bot, message.from_user.id):
        return
    from backend import usage
    parts = (message.text or "").split()
    days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
    r = usage.summary(days)
    g = r["by_service"].get("gemini", {"calls": 0, "in": 0, "out": 0, "think": 0})
    gm = r["by_service"].get("gemma", {"calls": 0, "in": 0, "out": 0, "think": 0})
    await message.answer(
        f"<b>LLM sarfi: oxirgi {days} kun</b>\n"
        f"Gemini: {g['calls']} so'rov · kirish {g['in']:,} · chiqish {g['out']:,} · o'ylash {g['think']:,}\n"
        f"Gemma: {gm['calls']} so'rov · kirish {gm['in']:,} · chiqish {gm['out']:,}\n"
        f"Taxminiy Gemini narxi: ${r['usd']} (~{r['uzs']:,} so'm)\n"
        f"<i>Aniq summa: AI Studio → Dashboard → Usage.</i>", parse_mode=ParseMode.HTML)


def setup_handlers(d: Dispatcher):
    d.message.outer_middleware(sheets.middleware)
    d.callback_query.outer_middleware(sheets.middleware)
    tg_store.register(d)  # eng birinchi: ombor guruhidagi video dublyajga ketmasin
    d.message.register(handle_start_command, CommandStart())
    d.message.register(handle_plans_command, Command("tarif", "tariflar", "plans"))
    d.message.register(handle_profile_command, Command("profil", "profile"))
    d.message.register(handle_referral_command, Command("taklif", "referral"))
    d.message.register(handle_help_command, Command("yordam", "help"))
    d.message.register(handle_activate_command, Command("activate"))
    d.message.register(handle_id_command, Command("id"))
    d.message.register(handle_recs_command, Command("tavsiya", "tavsiyalar"))
    d.message.register(handle_history_command, Command("tarix", "videolarim"))
    d.callback_query.register(handle_history_callback, F.data == "history")
    d.callback_query.register(handle_share_callback, F.data == "share")
    d.callback_query.register(handle_recs_callback, F.data.in_({"show_recs", "show_top"}))
    d.callback_query.register(handle_publish_callback, F.data.startswith("pub:") | (F.data == "pubx"))
    d.message.register(handle_xarajat_command, Command("xarajat"))
    d.message.register(handle_partner_command, Command("hamkor", "hamkorlik"))
    d.message.register(handle_waitlist_admin, Command("waitlist"))
    d.callback_query.register(handle_partner_callback, F.data == "partner")
    d.callback_query.register(handle_partner_join_callback, F.data == "partner_wl")
    from backend import tg_payments, funnel
    tg_payments.register(d)
    funnel.register(d)
    d.callback_query.register(handle_login_callback, F.data.startswith("tgl:"))
    d.callback_query.register(handle_home_callback, F.data == "home")
    d.callback_query.register(handle_profile_callback, F.data == "profile")
    d.callback_query.register(handle_help_callback, F.data == "show_help")
    d.callback_query.register(handle_plans_callback, F.data == "show_plans")
    d.callback_query.register(handle_buy_callback, F.data.startswith("buy:"))
    d.callback_query.register(handle_voice_choice, F.data.startswith("v:"))
    d.message.register(handle_unsupported_link, F.text.func(yt.unsupported))
    d.message.register(handle_youtube_message, F.text.regexp(YOUTUBE_URL_REGEX))
    d.message.register(handle_video_message, F.video | (F.document & F.document.mime_type.startswith("video/")))


async def start_telegram_bot():
    global bot, dp, bot_task
    if not TELEGRAM_BOT_TOKEN:
        logger.info("TELEGRAM_BOT_TOKEN not set. Telegram bot is in standby.")
        return
    try:
        bot = Bot(token=TELEGRAM_BOT_TOKEN)
        dp = Dispatcher()
        setup_handlers(dp)
        try:
            await bot.set_my_commands([
                types.BotCommand(command="start", description="Boshlash"),
                types.BotCommand(command="tarif", description="Tariflar va to'lov"),
                types.BotCommand(command="tarix", description="Videolarim va yuklab olish havolalari"),
                types.BotCommand(command="profil", description="Mening hisobim"),
                types.BotCommand(command="top", description="TOP-10: eng ko'p ochilgan darslar o'zbekcha"),
                types.BotCommand(command="tavsiya", description="Tavsiyalar: siz ochgan videolar"),
                types.BotCommand(command="taklif", description="Do'st taklif qilish: bonus videolar"),
                types.BotCommand(command="yordam", description="Qo'llanma"),
            ])
        except Exception as e:
            logger.warning(f"set_my_commands failed: {e}")
        logger.info(f"Starting Telegram bot polling (@{TELEGRAM_BOT_USERNAME})...")
        bot_task = asyncio.create_task(dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()))
        asyncio.create_task(renew_offer_loop())
        asyncio.create_task(sheets.flush_loop())
        from backend import funnel
        asyncio.create_task(funnel.followup_loop())
    except Exception as e:
        logger.error(f"Failed to start Telegram bot: {e}")


async def stop_telegram_bot():
    global bot, bot_task
    if bot_task:
        bot_task.cancel()
    if bot:
        await bot.session.close()
        logger.info("Telegram bot session closed.")
