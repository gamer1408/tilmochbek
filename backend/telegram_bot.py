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
from backend.models import User
from backend.db import get_db_context
from backend.service import execute_dubbing, friendly_error
from backend.billing import click_enabled, create_click_payment
from backend import library as lib
from backend.pipeline.quota import (
    PLANS, QuotaError, get_usage, ensure_can_start, activate_plan, grant_referral_bonus, REFERRAL_BONUS_VIDEOS,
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
    ], [InlineKeyboardButton(text="📂 Videolarim", callback_data="history"),
        InlineKeyboardButton(text="🎁 Bonus", callback_data="show_top")]]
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
        new_user = User(email=None, full_name=full_name, telegram_id=tg_user.id,
                        telegram_username=tg_user.username, referred_by=referrer_id)
        db.add(new_user)
        await db.commit()
        await db.refresh(new_user)
        if referrer_id and referrer_id != new_user.id:
            await grant_referral_bonus(db, referrer_id)
        return new_user


# ---------- commands ----------

def start_text(user: User, usage: dict) -> str:
    return (
        f"👋 <b>Assalomu alaykum, {esc(user.full_name)}!</b>\n\n"
        "🎬 <b>Tilmochbek</b> — YouTube videolarni sun'iy intellekt yordamida <b>o'zbek tiliga</b> "
        "tabiiy ovozda dublyaj qiladi.\n\n"
        "📌 <b>Qanday ishlaydi?</b>\n"
        "1️⃣ YouTube havolasini yuboring\n"
        "2️⃣ Ovozni tanlang (erkak yoki ayol)\n"
        "3️⃣ Tayyor dublyaj qilingan videoni oling\n\n"
        f"🎁 Qolgan videolar: <b>{usage['videos_remaining']}</b> ({esc(usage['plan_name'])})\n"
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
        await get_or_create_telegram_user(message.from_user)
        await handle_plans_command(message)
        return
    user = await get_or_create_telegram_user(message.from_user, parts[1].strip() if len(parts) > 1 else None)
    # Telegram kanaldagi "O'zbekcha eshit" tugmasi: t.me/bot?start=v_<YouTube ID>[__manba]
    arg = parts[1].strip() if len(parts) > 1 else ""
    vid = ""
    if arg.startswith("v_"):
        vid = arg[2:].split("__", 1)[0]
        if not re.fullmatch(r"[\w\-]{6,20}", vid):
            vid = ""
    url = f"https://www.youtube.com/watch?v={vid}" if vid else ""
    if url:
        # admin shu videoning tayyor darsini ochgan bo'lsa: salomlashuvsiz darrov bonus dars sifatida beramiz (limitdan ayirilmaydi)
        try:
            async with get_db_context() as db:
                lesson = await lib.lesson_for(db, url)
                lesson_id = lesson.id if lesson else None
        except Exception as e:
            logger.warning(f"lesson lookup failed: {e}")
            lesson_id = None
        if lesson_id and await _deliver_from_library(message, user, "", "", item_id=lesson_id, allow_private=True):
            return
    async with get_db_context() as db:
        usage = await get_usage(db, user)
    await message.answer(start_text(user, usage), reply_markup=main_keyboard(), parse_mode=ParseMode.HTML)
    if url:
        await _offer_voice(message, user, url)


async def handle_home_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    async with get_db_context() as db:
        usage = await get_usage(db, user)
    await query.answer()
    await safe_edit(query.message, start_text(user, usage), reply_markup=main_keyboard(), parse_mode=ParseMode.HTML)


def help_text() -> str:
    return (
        "ℹ️ <b>Qo'llanma</b>\n\n"
        "• YouTube havolasini yuboring (youtube.com yoki youtu.be)\n"
        "• Yoki 20 MB gacha video fayl yuboring\n"
        "• Dublyaj odatda 1–3 daqiqa oladi\n"
        f"• Tayyor fayllar serverda {int(FILE_TTL_HOURS)} soat saqlanadi\n\n"
        "/tarif — tariflar va to'lov\n/tarix — oxirgi videolar va yuklab olish havolalari\n/profil — qolgan videolar\n/top — bonus darslar (tarjima limitidan ayirilmaydi)\n/taklif — do'st taklif qilib +1 video oling"
        + (f"\n\nYordam: {esc(SUPPORT_CONTACT)}" if SUPPORT_CONTACT else "")
    )


def plans_text() -> str:
    lines = ["💎 <b>Tariflar</b>\n"]
    for p in PLANS.values():
        price = "Bepul" if p["price"] == 0 else f"{p['price']:,}".replace(",", " ") + " so'm"
        old = f" <s>{p['old_price']:,}</s>".replace(",", " ") if p.get("old_price") else ""
        bonus = lib.LIBRARY_BONUS.get(p["key"], 0)
        bonus_txt = "cheksiz" if bonus >= 9999 else f"{bonus} ta"
        lines.append(f"• <b>{p['name']}</b> — {price}{old}\n   {p['videos']} ta video / {p['days']} kun, "
                     f"har biri {p['max_minutes']} daqiqagacha\n   🎁 + {bonus_txt} tayyor video bonus")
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
    await query.answer()
    await safe_edit(
        query.message,
        f"💎 <b>{p['name']}</b> — <b>{p['price']:,} so'm</b>\n{p['videos']} ta video / {p['days']} kun\n\n"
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
        f"🎁 <b>Do'stingizni taklif qiling</b> — har bir yangi foydalanuvchi uchun +{REFERRAL_BONUS_VIDEOS} bepul video!\n\n"
        f"Sizning havolangiz:\n{link}",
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

async def handle_youtube_message(message: types.Message):
    match = YOUTUBE_URL_REGEX.search(message.text or "")
    if not match:
        return
    user = await get_or_create_telegram_user(message.from_user)
    await _offer_voice(message, user, match.group(1))


async def _offer_voice(message: types.Message, user: User, url: str):
    """Havola qabul qilindi: limitni tekshiradi va ovoz tanlashni so'raydi (Telegram kanal tugmasidan ham shu yerga keladi)."""
    try:
        async with get_db_context() as db:
            await ensure_can_start(db, user, 1 if message.from_user.id in _busy_users else 0)
    except QuotaError as e:
        # limit tugagan bo'lsa ham, tayyor videoni bonus sifatida olish mumkin
        if not await _library_bonus_possible(user, url):
            await message.answer(f"⚠️ {esc(str(e))}\n\n{plans_text()}", parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
            return
    if message.from_user.id in _busy_users:
        await message.answer("⏳ Avvalgi videongiz hali tayyorlanmoqda. Tugagach yangisini yuboring.")
        return

    now = time.time()
    for k in [k for k, v in _pending.items() if now - v[2] > PENDING_TTL]:
        _pending.pop(k, None)
    token = uuid.uuid4().hex[:10]
    _pending[token] = (url, message.from_user.id, now)
    await message.reply("🎙 Qaysi ovozda dublyaj qilamiz?", reply_markup=voice_keyboard(token))


async def handle_voice_choice(query: types.CallbackQuery):
    try:
        _, gender, token = (query.data or "").split(":", 2)
    except ValueError:
        await query.answer()
        return
    entry = _pending.pop(token, None)
    if not entry or entry[1] != query.from_user.id:
        await query.answer("Havola eskirgan. Qayta yuboring.", show_alert=True)
        return
    if query.from_user.id in _busy_users:
        await query.answer("Avvalgi video tayyorlanmoqda.", show_alert=True)
        return
    await query.answer()
    user = await get_or_create_telegram_user(query.from_user)
    if await _deliver_from_library(query.message, user, entry[0], gender):
        return
    try:
        async with get_db_context() as db:
            await ensure_can_start(db, user)
    except QuotaError as e:
        await query.message.answer(f"⚠️ {esc(str(e))}\n\n{plans_text()}", parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
        return
    status_msg = await query.message.edit_text("⏳ Dublyaj boshlanmoqda...")
    _spawn(process_job(query.message.chat.id, status_msg, entry[0], True, user, gender, query.from_user.id))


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
    try:
        async with get_db_context() as db:
            await ensure_can_start(db, user)
    except QuotaError as e:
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
    _spawn(process_job(message.chat.id, status_msg, local_path, False, user, "male", message.from_user.id))


def _spawn(coro):
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def process_job(chat_id: int, status_msg: types.Message, source: str, is_youtube: bool,
                      user: User, voice_gender: str, tg_id: int):
    _busy_users.add(tg_id)
    job_id = uuid.uuid4().hex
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
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"▶️ Ko'rish va yuklab olish ({int(FILE_TTL_HOURS)} soat)", url=link)],
            [InlineKeyboardButton(text="📂 Videolarim", callback_data="history")]]) if link else None
        # Katta videoni qayta siqish (Railway'da sekin va sifatni buzadi) o'rniga yuklab olish havolasi beramiz.
        if out_path.stat().st_size > TG_UPLOAD_LIMIT and os.getenv("TG_SHRINK", "0") == "1":
            await safe_edit(status_msg, "🗜 Video Telegram uchun siqilmoqda...")
            small = await asyncio.to_thread(_shrink_for_telegram, out_path, float(result.get("duration") or 0))
            if small:
                out_path = small
        if out_path.stat().st_size <= TG_UPLOAD_LIMIT:
            await safe_edit(status_msg, "🚀 Dublyaj tayyor! Video yuborilmoqda...")
            sent = await status_msg.bot.send_video(chat_id=chat_id, video=FSInputFile(str(out_path), filename="tilmochbek.mp4"),
                                                   caption=caption, parse_mode=ParseMode.HTML, supports_streaming=True,
                                                   reply_markup=kb)
            if is_youtube:
                item_id = await _remember_in_library(user, source, voice_gender, title, float(result.get("duration") or 0), sent)
                if item_id and await is_admin_user(status_msg.bot, tg_id):
                    auto = os.getenv("ADMIN_DUB_AUTO_PUBLIC", "1") != "0"
                    rows = list(kb.inline_keyboard) if kb else []
                    if auto:
                        try:
                            _, author = await asyncio.to_thread(_oembed, source)
                            async with get_db_context() as db:
                                await lib.set_license(db, item_id, LISTED, author or None)
                            rows.append([InlineKeyboardButton(text="🔴 Bonusdan o'chirish", callback_data=f"libset:{item_id}:off")])
                            await status_msg.bot.send_message(
                                chat_id, "🎁 Bu dublyaj <b>bonus darslarga avtomatik qo'shildi</b>: kanaldagi «Butun darsni o'zbekcha eshit» "
                                         "tugmasi shu videoni darrov beradi. Xohlamasangiz, videoning ostidagi «🔴 Bonusdan o'chirish» tugmasini bosing.",
                                parse_mode=ParseMode.HTML)
                        except Exception as e:
                            logger.warning(f"auto publish failed: {e}")
                            auto = False
                    if not auto:
                        rows.append([InlineKeyboardButton(text="🎁 Bonus darsga qo'shish", callback_data=f"libset:{item_id}:on")])
                    try:
                        await sent.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
                    except Exception as e:
                        logger.debug(f"admin button skipped: {e}")
            await status_msg.delete()
        elif link:
            await safe_edit(status_msg,
                            f"{caption}\n\n▶️ Video katta (Telegram 50 MB dan oshiq fayl yubormaydi), shu sababli havola orqali ko'rasiz va xohlasangiz yuklab olasiz. "
                            f"Havola {int(FILE_TTL_HOURS)} soat amal qiladi. Keyinroq ham /tarix orqali topasiz.",
                            parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await safe_edit(status_msg, f"{caption}\n\n⚠️ Video 50 MB dan katta. Uni veb-saytdan yuklab oling.",
                            parse_mode=ParseMode.HTML)
    except Exception as e:
        await safe_edit(status_msg, f"❌ {esc(friendly_error(e))}", parse_mode=ParseMode.HTML)
    finally:
        _busy_users.discard(tg_id)



# ---------- library (tayyor videolar, bonus, /top) ----------

async def _library_bonus_possible(user: User, url: str) -> bool:
    try:
        async with get_db_context() as db:
            used, limit = await lib.bonus_status(db, user)
            if used >= limit:
                return False
            for gender in ("male", "female"):
                item = await lib.get_item(db, url, gender)
                if item and item.tg_file_id:
                    return True
    except Exception as e:
        logger.warning(f"library bonus check failed: {e}")
    return False


async def _remember_in_library(user: User, url: str, voice: str, title: str, duration: float, sent: types.Message):
    """Dublyajni kutubxonaga yozadi va item id qaytaradi (xato bo'lsa None)."""
    try:
        file_id = sent.video.file_id if sent and sent.video else None
        async with get_db_context() as db:
            item = await lib.save_after_dub(db, user.id, url, voice, title, duration, file_id)
            return item.id if item else None
    except Exception as e:  # kutubxona xatosi hech qachon yetkazib berishni buzmasligi kerak
        logger.warning(f"library save failed: {e}")
        return None


def _lesson_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Bonus darslar", callback_data="show_top"),
         InlineKeyboardButton(text="📂 Tarix", callback_data="history")]])


async def _send_lib_file(msg: types.Message, file_id: str, caption: str):
    """file_id video bo'lsa send_video, hujjat bo'lsa send_document bilan yuboradi."""
    try:
        return await msg.bot.send_video(chat_id=msg.chat.id, video=file_id, caption=caption, parse_mode=ParseMode.HTML,
                                        supports_streaming=True, reply_markup=_lesson_kb())
    except Exception as e1:
        try:
            return await msg.bot.send_document(chat_id=msg.chat.id, document=file_id, caption=caption,
                                               parse_mode=ParseMode.HTML, reply_markup=_lesson_kb())
        except Exception:
            raise e1


async def _deliver_from_library(msg: types.Message, user: User, url: str, gender: str, item_id: Optional[int] = None,
                                allow_private: bool = False) -> bool:
    """Tayyor videoni bonus dars sifatida yuboradi. True = yuborildi (yoki foydalanuvchiga javob berildi).
    Bir marta olingan darsni qayta ko'rish bepul. Bonus tarjima limitidan ALOHIDA hisoblanadi."""
    try:
        async with get_db_context() as db:
            item = await lib.get_item_by_id(db, item_id) if item_id else await lib.get_item(db, url, gender)
            if not item or not item.tg_file_id:
                return False
            already = await lib.has_request(db, user.id, item.id, "bonus")
            if item_id and not allow_private and not item.is_public and not already and not await lib.has_request(db, user.id, item.id):
                return False            # yopiq videoni faqat o'zi tayyorlatgan yoki oldin olgan odam ko'ra oladi
            used, limit = await lib.bonus_status(db, user)
            fid, iid, title = item.tg_file_id, item.id, item.title
            credit = item.credit if item.is_public else None
        if not already and used >= limit:
            if item_id:
                await msg.answer("🎁 Bu davrdagi bonus limitingiz tugadi. Tarifni yangilang yoki do'stingizni taklif qiling.\n\n"
                                 + plans_text(), parse_mode=ParseMode.HTML, reply_markup=plans_keyboard())
                return True
            return False
        if already:
            note = "Bu dars sizda bor edi, qayta yuborildi. Bonusdan ayirilmadi."
        else:
            left = "cheksiz" if limit >= 9999 else str(max(0, limit - used - 1))
            note = f"<b>Bonus dars</b>: tarjima limitingizdan ayirilmadi. Bonus qoldi: <b>{left}</b>"
        caption = f"🎁 <b>{esc(title[:200])}</b>\n{note}"
        if credit:
            caption += f"\nManba: {esc(credit)}"
        try:
            await _send_lib_file(msg, fid, caption)
        except Exception as e:
            logger.warning(f"library file_id send failed (item {iid}): {e}")
            async with get_db_context() as db:
                await lib.invalidate_file_id(db, iid)
            return False
        if not already:
            async with get_db_context() as db:
                await lib.record_request(db, user.id, iid, "bonus")
        if not item_id:
            await safe_edit(msg, "✅ Tayyor video bonus sifatida yuborildi.")
        return True
    except Exception as e:
        logger.warning(f"library delivery failed: {e}")
        return False


# ---------- tarix: oxirgi videolar va 24 soatlik havolalar ----------

async def _history_view(user: User):
    from backend.models import DubJob
    async with get_db_context() as db:
        rows = (await db.execute(select(DubJob).where(DubJob.user_id == user.id, DubJob.status == "completed")
                                 .order_by(DubJob.created_at.desc()).limit(12))).scalars().all()
    ttl = FILE_TTL_HOURS * 3600
    now = time.time()
    live, expired = [], []
    for j in rows:
        p = Path(j.output_path) if j.output_path else None
        if p and p.exists():
            left = max(0.0, ttl - (now - p.stat().st_mtime))
            live.append((j, left))
        else:
            expired.append(j)
    try:
        async with get_db_context() as db:
            n_bonus = len(await lib.received_items(db, user.id))
    except Exception:
        n_bonus = 0
    bonus_row = [InlineKeyboardButton(text=f"🎁 Bonus darslarim ({n_bonus})", callback_data="history_bonus")] if n_bonus else None
    if not rows:
        kb_rows = ([bonus_row] if bonus_row else []) + [back_row("home")]
        return ("📂 <b>Videolarim</b>\n\nHali dublyaj yo'q. YouTube havolasini yuboring."
                + ("\n\n🎁 Olgan bonus darslaringiz alohida bo'limda." if bonus_row else "")), InlineKeyboardMarkup(inline_keyboard=kb_rows)
    lines = ["📂 <b>Videolarim</b>", f"Tayyor videolar {int(FILE_TTL_HOURS)} soat saqlanadi. Tugmani bossangiz video ochiladi, xohlasangiz yuklab olasiz.\n"]
    buttons = []
    for j, left in live[:8]:
        h, m = int(left // 3600), int(left % 3600 // 60)
        lines.append(f"• {esc(j.video_title[:60])} — <i>{h} soat {m} daq qoldi</i>")
        buttons.append([InlineKeyboardButton(text=f"▶️ {j.video_title[:36]}", url=f"{PUBLIC_BASE_URL}/d/{j.id}")])
    for j in expired[:4]:
        lines.append(f"⌛ {esc(j.video_title[:60])} — muddati tugagan")
    if expired:
        lines.append("\nMuddati tugagan videoni qayta kerak bo'lsa, havolasini yuboring.")
    if bonus_row:
        buttons.append(bonus_row)
    buttons.append(back_row("home", "🏠 Bosh menyu"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def _bonus_history_view(user: User):
    async with get_db_context() as db:
        items = await lib.received_items(db, user.id)
    if not items:
        return ("🎁 <b>Bonus darslarim</b>\n\nHali bonus dars olmagansiz. «Bonus» bo'limidan tanlang."), InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="🎁 Bonus darslar", callback_data="show_top")], back_row("history", "📂 Videolarim")])
    lines = ["🎁 <b>Bonus darslarim</b>", "Bu darslar muddatsiz saqlanadi va qayta ko'rish bonusdan ayirilmaydi.\n"]
    buttons = []
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. {esc(it.title[:70])}")
        buttons.append([InlineKeyboardButton(text=f"▶️ {i}. {it.title[:34]}", callback_data=f"lib:{it.id}")])
    buttons.append(back_row("history", "📂 Videolarim"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def handle_history_bonus_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    text, kb = await _bonus_history_view(user)
    await query.answer()
    await safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_history_command(message: types.Message):
    user = await get_or_create_telegram_user(message.from_user)
    text, kb = await _history_view(user)
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_history_callback(query: types.CallbackQuery):
    user = await get_or_create_telegram_user(query.from_user)
    text, kb = await _history_view(user)
    await query.answer()
    await safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


def _library_view(fresh, top, admin: bool = False):
    """Bonus darslar oynasi: yangi darslar + ko'p so'ralganlar. Tarjima limitidan ayirilmaydi.
    Admin uchun har bir dars yonida o'chirish tugmasi va boshqaruv qatori bor."""
    lines = ["🎁 <b>Bonus darslar</b>", "Tayyor dublyajlar. Tarjima limitingizdan ayirilmaydi.\n"]
    buttons, seen, n = [], set(), 0
    if fresh:
        lines.append("🆕 <b>Yangi darslar</b>")
        for item in fresh:
            n += 1
            seen.add(item.id)
            credit = f" · {esc(item.credit)}" if item.credit else ""
            lines.append(f"{n}. <b>{esc(item.title[:80])}</b>{credit}")
            row = [InlineKeyboardButton(text=f"▶️ {n}-ni ko'rish", callback_data=f"lib:{item.id}")]
            if admin:
                row.append(InlineKeyboardButton(text="🔴 o'chirish", callback_data=f"libset:{item.id}:off"))
            buttons.append(row)
    hot = [(i, u) for i, u in top if i.id not in seen]
    if hot:
        lines.append("\n🔥 <b>Ko'p so'ralganlar</b>")
        for item, users_n in hot:
            n += 1
            lines.append(f"{n}. <b>{esc(item.title[:80])}</b> — {users_n} kishi")
            buttons.append([InlineKeyboardButton(text=f"▶️ {n}-ni ko'rish", callback_data=f"lib:{item.id}")])
    if not fresh and not hot:
        lines.append("Hozircha darslar yo'q. Tez orada paydo bo'ladi.")
    buttons.append([InlineKeyboardButton(text="📚 Olgan darslarim", callback_data="history_bonus")])
    if admin:
        buttons.append([InlineKeyboardButton(text="⚙️ Boshqaruv", callback_data="libadm"),
                        InlineKeyboardButton(text="➕ Yangi dars", callback_data="libnew")])
    buttons.append(back_row("home", "🏠 Bosh menyu"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def _bonus_screen(admin: bool):
    async with get_db_context() as db:
        fresh = await lib.new_public_items(db)
        top = await lib.top_items(db)
    return _library_view(fresh, top, admin)


async def handle_top_command(message: types.Message):
    admin = await is_admin_user(message.bot, message.from_user.id)
    text, kb = await _bonus_screen(admin)
    await message.answer(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=kb)


async def handle_top_callback(query: types.CallbackQuery):
    admin = await is_admin_user(query.bot, query.from_user.id)
    text, kb = await _bonus_screen(admin)
    await query.answer()
    await safe_edit(query.message, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=kb)


async def handle_library_callback(query: types.CallbackQuery):
    try:
        item_id = int((query.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        await query.answer()
        return
    user = await get_or_create_telegram_user(query.from_user)
    await query.answer()
    ok = await _deliver_from_library(query.message, user, "", "", item_id=item_id)
    if not ok:
        await query.message.answer("Bu video hozir mavjud emas. Havolasini yuborsangiz, yangidan tayyorlab beraman.")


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


LISTED, HIDDEN = "own", "private"       # ochiq (bonus ro'yxatida) / ro'yxatda emas. Boshqa nomlar eski yozuvlar uchun, ochiq hisoblanadi.
_libadd_state: Dict[int, dict] = {}      # admin tg id -> {"url", "media", "ts"}
LIBADD_TTL = 900


def _toggle_btn(item) -> InlineKeyboardButton:
    if item.is_public:
        return InlineKeyboardButton(text=f"🔴 #{item.id} bonusdan o'chirish", callback_data=f"libset:{item.id}:off")
    return InlineKeyboardButton(text=f"🟢 #{item.id} bonusga yoqish", callback_data=f"libset:{item.id}:on")


async def _lib_admin_view():
    async with get_db_context() as db:
        rows = await lib.recent_items(db, 12)
    lines, buttons = ["<b>Bonus boshqaruvi</b>", "🟢 bonusda · ⚪ bonusda emas\n"], []
    if not rows:
        lines.append("Hali video yo'q. Botda dublyaj qiling yoki «Yangi dars qo'shish» ni bosing.")
    for item, users_n in rows:
        mark = "🟢" if item.is_public else "⚪"
        lines.append(f"{mark} #{item.id} {esc(item.title[:50])} · {users_n} kishi" + ("" if item.tg_file_id else " · fayl yo'q"))
        if item.tg_file_id:
            buttons.append([_toggle_btn(item)])
    buttons.append([InlineKeyboardButton(text="➕ Yangi dars qo'shish", callback_data="libnew")])
    buttons.append(back_row("show_top", "🎁 Bonus darslar"))
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def handle_lib_command(message: types.Message):
    """Admin: bonus boshqaruvi (har bir videoni bonusda yoqish/o'chirish, yangi dars qo'shish)."""
    if not await is_admin_user(message.bot, message.from_user.id):
        return
    text, kb = await _lib_admin_view()
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_libadm_callback(query: types.CallbackQuery):
    if not await is_admin_user(query.bot, query.from_user.id):
        await query.answer("Faqat adminlar uchun.", show_alert=True)
        return
    text, kb = await _lib_admin_view()
    await query.answer()
    await safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_libset_command(message: types.Message):
    """Admin: /libset <id> on|off"""
    if not await is_admin_user(message.bot, message.from_user.id):
        return
    args = (message.text or "").split()[1:]
    if len(args) < 2 or not args[0].isdigit() or args[1].lower() not in ("on", "off", "och", "yoq", "ochir"):
        await message.answer("Format: /libset <id> on  yoki  /libset <id> off")
        return
    on = args[1].lower() in ("on", "och", "yoq")
    async with get_db_context() as db:
        item = await lib.set_license(db, int(args[0]), LISTED if on else HIDDEN, None)
    await message.answer(("🟢 Bonusga yoqildi." if on else "🔴 Bonusdan o'chirildi.") if item else "Topilmadi.")


async def handle_libset_callback(query: types.CallbackQuery):
    """libset:<id>:on|off (eski yozuvlar: own/cc/permission = on, private = off)"""
    if not await is_admin_user(query.bot, query.from_user.id):
        await query.answer("Faqat adminlar uchun.", show_alert=True)
        return
    try:
        _, sid, mode = (query.data or "").split(":")
        item_id = int(sid)
    except ValueError:
        await query.answer()
        return
    on = mode not in ("off", "private")
    async with get_db_context() as db:
        item = await lib.set_license(db, item_id, LISTED if on else HIDDEN, None)
    if not item:
        await query.answer("Topilmadi", show_alert=True)
        return
    await query.answer("Bonusga yoqildi" if on else "Bonusdan o'chirildi")
    head = (query.message.text or "") if query.message else ""
    if head.startswith("Bonus boshqaruvi"):
        text, kb = await _lib_admin_view()
        await safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)
    elif head.startswith("🎁 Bonus darslar"):
        text, kb = await _bonus_screen(True)
        await safe_edit(query.message, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=kb)
    else:
        link = f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=v_{item.video_key}"
        extra = f"\n\nKanal tugmasi shu videoni darrov beradi:\n{link}" if on else ""
        await safe_edit(query.message, (f"🟢 #{item.id} <b>{esc(item.title[:80])}</b> bonus darslarda." if on
                                        else f"🔴 #{item.id} bonus darslardan o'chirildi.") + extra,
                        parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def _repair_admin_library(extra_tg_ids=()) -> int:
    """Adminlar oldin dublyaj qilgan, bonusda ko'rinmay qolgan videolarni bonusga yoqadi (ishga tushganda ham, /libtuzat da ham)."""
    try:
        tg_ids = set(ADMIN_TELEGRAM_IDS) | set(extra_tg_ids)
        if not tg_ids:
            return 0
        async with get_db_context() as db:
            uids = (await db.execute(select(User.id).where(User.telegram_id.in_(tg_ids)))).scalars().all()
            return await lib.publish_admin_items(db, list(uids))
    except Exception as e:
        logger.warning(f"library repair failed: {e}")
        return 0


async def handle_libtuzat_command(message: types.Message):
    """Admin: o'zingiz dublyaj qilgan, bonusda ko'rinmay qolgan videolarni yoqadi va holatni ko'rsatadi."""
    if not await is_admin_user(message.bot, message.from_user.id):
        return
    n = await _repair_admin_library({message.from_user.id})
    text, kb = await _lib_admin_view()
    await message.answer(f"🔧 Bonusga yoqildi: <b>{n}</b> ta video.\n\n" + text, parse_mode=ParseMode.HTML, reply_markup=kb)


def _oembed(url: str) -> Tuple[str, str]:
    """YouTube sarlavhasi va kanal nomi (kalitsiz, oEmbed)."""
    import json
    from urllib.parse import quote
    from urllib.request import urlopen
    try:
        with urlopen(f"https://www.youtube.com/oembed?url={quote(url, safe='')}&format=json", timeout=6) as r:
            d = json.loads(r.read().decode("utf-8", "ignore"))
        return (d.get("title") or "")[:300], (d.get("author_name") or "")[:120]
    except Exception:
        return "", ""


# ---------- yangi bonus dars qo'shish: 2 qadam (havola + video), tartibi farqsiz ----------

def _libadd_active(message: types.Message) -> bool:
    st = _libadd_state.get(message.from_user.id)
    if not st:
        return False
    if time.time() - st["ts"] > LIBADD_TTL:
        _libadd_state.pop(message.from_user.id, None)
        return False
    if message.text:
        return not message.text.startswith("/")
    if (message.caption or "").lower().startswith("/libadd"):
        return False
    return bool(message.video or message.document)


def _libadd_prompt(st: dict) -> str:
    have_u, have_m = bool(st.get("url")), bool(st.get("media"))
    steps = [f"{'✅' if have_u else '1️⃣'} YouTube havolasi" + (" qabul qilindi" if have_u else " (asl video)"),
             f"{'✅' if have_m else '2️⃣'} Tayyor o'zbekcha video" + (" qabul qilindi" if have_m else " (shu yerga yuboring: video yoki fayl)")]
    return "➕ <b>Yangi bonus dars</b>\n" + "\n".join(steps) + "\n\nBekor qilish: /bekor"


async def _libadd_start(message: types.Message, url: Optional[str] = None):
    _libadd_state[message.from_user.id] = {"url": url, "media": None, "ts": time.time()}
    await message.answer(_libadd_prompt(_libadd_state[message.from_user.id]), parse_mode=ParseMode.HTML)


async def handle_libadd_command(message: types.Message):
    """/libadd [havola]: qadamma-qadam. Video izohida /libadd <havola> bo'lsa ham ishlaydi."""
    if not await is_admin_user(message.bot, message.from_user.id):
        await message.reply("⛔ Bu buyruq faqat adminlar uchun. Telegram ID: "
                            f"<code>{message.from_user.id}</code> (Railway'da ADMIN_TELEGRAM_IDS ga qo'shing).", parse_mode=ParseMode.HTML)
        return
    if message.video or message.document:
        await handle_libadd(message)
        return
    m = YOUTUBE_URL_REGEX.search(message.text or "")
    await _libadd_start(message, m.group(1) if m else None)


async def handle_libnew_callback(query: types.CallbackQuery):
    if not await is_admin_user(query.bot, query.from_user.id):
        await query.answer("Faqat adminlar uchun.", show_alert=True)
        return
    await query.answer()
    await _libadd_start(_FromQuery(query))


class _FromQuery:
    """Callback'dan wizardni boshlash uchun message-ga o'xshash o'ram."""
    def __init__(self, q: types.CallbackQuery):
        self.from_user, self._m = q.from_user, q.message

    async def answer(self, *a, **k):
        return await self._m.answer(*a, **k)


async def handle_libcancel_command(message: types.Message):
    if _libadd_state.pop(message.from_user.id, None) is not None:
        await message.answer("Bekor qilindi.")


async def handle_libadd_step(message: types.Message):
    """Wizard: havola yoki video kelganda saqlaydi, ikkalasi bo'lsa darrov qo'shadi."""
    st = _libadd_state.get(message.from_user.id)
    if not st:
        return
    st["ts"] = time.time()
    if message.text:
        m = YOUTUBE_URL_REGEX.search(message.text)
        if not m:
            await message.reply("Bu YouTube havolasiga o'xshamaydi. Havolani qayta yuboring yoki /bekor.")
            return
        st["url"] = m.group(1)
    else:
        media = message.video or message.document
        if message.document and not (message.document.mime_type or "").startswith("video/"):
            await message.reply("Bu video fayl emas. Tayyor video yuboring yoki /bekor.")
            return
        st["media"] = (media.file_id, float(getattr(media, "duration", 0) or 0))
    if st.get("url") and st.get("media"):
        _libadd_state.pop(message.from_user.id, None)
        await _libadd_register(message, st["url"], st["media"][0], st["media"][1], [], "", None)
    else:
        await message.reply(_libadd_prompt(st), parse_mode=ParseMode.HTML)


async def _libadd_register(message: types.Message, url: str, file_id: str, duration: float, words, title: str, credit: Optional[str]):
    hidden = any(w in ("private", "yopiq") for w in words)
    gender = next((w for w in words if w in ("male", "female")), "male")
    if not title or not credit:
        yt_title, yt_author = await asyncio.to_thread(_oembed, url)
        title = title or yt_title or "Video"
        credit = credit or yt_author or None
    async with get_db_context() as db:
        item = await lib.register_admin_item(db, url, gender, title, duration, HIDDEN if hidden else LISTED, credit, file_id)
    link = f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=v_{item.video_key}"
    kb = InlineKeyboardMarkup(inline_keyboard=[[_toggle_btn(item)], [InlineKeyboardButton(text="➕ Yana dars", callback_data="libnew")]])
    await message.reply((f"✅ #{item.id} <b>{esc(item.title[:80])}</b> bonus darslarga qo'shildi.\n"
                         if not hidden else f"📥 #{item.id} <b>{esc(item.title[:80])}</b> saqlandi (bonusda ko'rinmaydi).\n")
                        + f"Kanal tugmasi shu videoni darrov beradi:\n{link}",
                        parse_mode=ParseMode.HTML, disable_web_page_preview=True, reply_markup=kb)


async def handle_libadd(message: types.Message):
    """Bir qadamda: tayyor videoni (video yoki fayl) botga yuboring, izohiga:  /libadd <youtube_havola> [| Sarlavha | Muallif]"""
    if not await is_admin_user(message.bot, message.from_user.id):
        await message.reply("⛔ Bu buyruq faqat adminlar uchun. Telegram ID: "
                            f"<code>{message.from_user.id}</code> (Railway'da ADMIN_TELEGRAM_IDS ga qo'shing).", parse_mode=ParseMode.HTML)
        return
    media = message.video or message.document
    if not media:
        return
    body = (message.caption or "")[len("/libadd"):].strip()
    m = YOUTUBE_URL_REGEX.search(body)
    if not m:
        # havola izohda yo'q: qadamma-qadam rejimga o'tamiz, video allaqachon bor
        _libadd_state[message.from_user.id] = {"url": None, "media": (media.file_id, float(getattr(media, "duration", 0) or 0)), "ts": time.time()}
        await message.reply(_libadd_prompt(_libadd_state[message.from_user.id]), parse_mode=ParseMode.HTML)
        return
    url = m.group(1)
    rest = body.replace(url, " ")
    parts = [x.strip() for x in rest.split("|")]
    words = parts[0].lower().split()
    title = parts[1] if len(parts) > 1 else ""
    credit = parts[2] if len(parts) > 2 and parts[2] else None
    await _libadd_register(message, url, media.file_id, float(getattr(media, "duration", 0) or 0), words, title, credit)


def setup_handlers(d: Dispatcher):
    d.message.register(handle_libcancel_command, Command("bekor", "cancel"))
    d.message.register(handle_libadd_step, _libadd_active)
    d.message.register(handle_start_command, CommandStart())
    d.message.register(handle_plans_command, Command("tarif", "tariflar", "plans"))
    d.message.register(handle_profile_command, Command("profil", "profile"))
    d.message.register(handle_referral_command, Command("taklif", "referral"))
    d.message.register(handle_help_command, Command("yordam", "help"))
    d.message.register(handle_activate_command, Command("activate"))
    d.message.register(handle_id_command, Command("id"))
    d.message.register(handle_top_command, Command("top"))
    d.message.register(handle_history_command, Command("tarix", "videolarim"))
    d.callback_query.register(handle_history_callback, F.data == "history")
    d.callback_query.register(handle_top_callback, F.data == "show_top")
    d.message.register(handle_lib_command, Command("lib"))
    d.message.register(handle_xarajat_command, Command("xarajat"))
    d.message.register(handle_libset_command, Command("libset"))
    d.message.register(handle_libtuzat_command, Command("libtuzat"))
    d.callback_query.register(handle_library_callback, F.data.startswith("lib:"))
    d.message.register(handle_libadd, F.video | F.document, F.caption.regexp(r"(?i)^/libadd"))
    d.message.register(handle_libadd_command, Command("libadd"))
    d.callback_query.register(handle_libadm_callback, F.data == "libadm")
    d.callback_query.register(handle_libnew_callback, F.data == "libnew")
    d.callback_query.register(handle_libset_callback, F.data.startswith("libset:"))
    d.callback_query.register(handle_history_bonus_callback, F.data == "history_bonus")
    from backend import tg_payments
    tg_payments.register(d)
    d.callback_query.register(handle_login_callback, F.data.startswith("tgl:"))
    d.callback_query.register(handle_home_callback, F.data == "home")
    d.callback_query.register(handle_profile_callback, F.data == "profile")
    d.callback_query.register(handle_help_callback, F.data == "show_help")
    d.callback_query.register(handle_plans_callback, F.data == "show_plans")
    d.callback_query.register(handle_buy_callback, F.data.startswith("buy:"))
    d.callback_query.register(handle_voice_choice, F.data.startswith("v:"))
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
                types.BotCommand(command="top", description="Bonus darslar (limitdan ayirilmaydi)"),
                types.BotCommand(command="taklif", description="Do'st taklif qilish (+1 video)"),
                types.BotCommand(command="yordam", description="Qo'llanma"),
            ])
        except Exception as e:
            logger.warning(f"set_my_commands failed: {e}")
        logger.info(f"Starting Telegram bot polling (@{TELEGRAM_BOT_USERNAME})...")
        asyncio.create_task(_repair_admin_library())
        bot_task = asyncio.create_task(dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()))
    except Exception as e:
        logger.error(f"Failed to start Telegram bot: {e}")


async def stop_telegram_bot():
    global bot, bot_task
    if bot_task:
        bot_task.cancel()
    if bot:
        await bot.session.close()
        logger.info("Telegram bot session closed.")
