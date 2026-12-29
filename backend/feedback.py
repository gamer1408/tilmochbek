"""Foydalanuvchi izohlari: anonim yoki ism bilan, admin belgisi va bonus.

Anonim izohda telegram_id, ism va username umuman saqlanmaydi; izohga oid tugma va xabarlar
harakatlar jurnaliga ham yozilmaydi (sheets.middleware -> is_private_event)."""
import re
import time
import logging
import datetime

from aiogram import types, F, Dispatcher
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton as Btn
from sqlalchemy import select, update

from backend.config import ADMIN_TELEGRAM_IDS, PAYMENT_CHANNEL_ID
from backend.db import get_db_context
from backend.models import Feedback, User

logger = logging.getLogger("Tilmochbek-Feedback")

WAIT_S = 15 * 60
DAILY_LIMIT = 5
_LINK_ONLY = re.compile(r"(https?://)?((www|m)\.)?(youtube\.com|youtu\.be)/\S+", re.I)
STATUSES = {"yangi": "Yangi", "korildi": "Ko'rildi", "hal": "Hal qilindi"}
_pending: dict = {}   # tg_id -> (anonimmi, qachon); faqat xotirada
_recent: dict = {}    # tg_id -> yuborilgan vaqtlar (spamdan himoya); faqat xotirada

INTRO = ("🙏 <b>Izoh qoldirayotganingiz uchun tashakkur!</b>\n\n"
         "Fikringiz adminga yetib boradi: u xatoni tuzatib, takrorlanmasligiga harakat qiladi.\n\n"
         "🕶 <b>Anonim</b>: ismingiz va ID raqamingiz saqlanmaydi (shuning uchun bonus berib bo'lmaydi).\n"
         "👤 <b>Ismim bilan</b>: foydali izoh uchun admin bonus video berishi mumkin.\n\n"
         "Qanday yuborasiz?")


def button() -> Btn:
    return Btn(text="✍️ Izoh qoldirish", callback_data="fb:start")


def _choice_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [Btn(text="🕶 Anonim yozaman", callback_data="fb:anon")],
        [Btn(text="👤 Ismim bilan", callback_data="fb:named")],
        [Btn(text="✖️ Bekor qilish", callback_data="fb:cancel")]])


def _waiting(uid: int):
    hit = _pending.get(uid)
    if hit and time.time() - hit[1] > WAIT_S:
        _pending.pop(uid, None)
        return None
    return hit


def is_private_event(uid: int, event) -> bool:
    """Harakatlar jurnaliga yozilmasligi kerak bo'lgan hodisa. Boshqa buyruq yoki tugma kutishni bekor qiladi."""
    data = getattr(event, "data", None)
    if data is not None:
        if data.startswith("fb:"):
            return True
        _pending.pop(uid, None)
        return False
    text = getattr(event, "text", None) or ""
    if text.startswith("/"):
        _pending.pop(uid, None)
        return text.split()[0].split("@")[0] == "/izoh"
    if _LINK_ONLY.fullmatch(text.strip()):      # faqat havola: video so'rovi (matn ichidagi havola izohda qoladi)
        _pending.pop(uid, None)
        return False
    return _waiting(uid) is not None


def _is_comment(message: types.Message) -> bool:
    return bool(message.chat.type == "private" and message.from_user and _waiting(message.from_user.id)
                and not (message.text or "").startswith("/"))


async def handle_command(message: types.Message):
    await message.answer(INTRO, parse_mode=ParseMode.HTML, reply_markup=_choice_kb())


async def handle_callback(query: types.CallbackQuery):
    action = (query.data or "").split(":", 1)[-1]
    uid = query.from_user.id
    await query.answer()
    if action == "start":
        # yangi xabar: tugma video ostida ham turadi
        await query.message.answer(INTRO, parse_mode=ParseMode.HTML, reply_markup=_choice_kb())
    elif action in ("anon", "named"):
        _pending[uid] = (action == "anon", time.time())
        head = "🕶 Anonim izoh." if action == "anon" else "👤 Ismingiz bilan izoh."
        await query.message.edit_text(f"{head} Endi fikringizni bitta xabarda yozing.",
                                      reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                          [Btn(text="✖️ Bekor qilish", callback_data="fb:cancel")]]))
    else:
        _pending.pop(uid, None)
        await query.message.edit_text("Bekor qilindi.")


def _admin_text(item: Feedback) -> str:
    from backend.telegram_bot import esc
    who = "🕶 Anonim" if item.anonymous else (
        f"👤 <a href=\"tg://user?id={item.telegram_id}\">{esc(item.full_name or 'profil')}</a> "
        f"({'@' + esc(item.username) if item.username else 'username yo`q'}, id {item.telegram_id})")
    mark = f"\n\n📌 Holat: <b>{STATUSES.get(item.status, item.status)}</b>"
    if item.bonus:
        mark += f" · bonus +{item.bonus} video"
    return f"✍️ <b>Yangi izoh #{item.id}</b>\n{who}\n\n{esc(item.text[:3000])}{mark}"


def _admin_kb(item: Feedback) -> InlineKeyboardMarkup:
    rows = []
    if item.status == "yangi":
        rows.append([Btn(text="👀 Ko'rildi", callback_data=f"fbm:korildi:{item.id}")])
    if item.status != "hal":
        rows.append([Btn(text="✅ Hal qilindi", callback_data=f"fbm:hal:{item.id}")])
    if not item.anonymous and not item.bonus:
        rows.append([Btn(text="🎁 +1 bonus video", callback_data=f"fbm:bonus:{item.id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _notify_admins(bot, item: Feedback) -> None:
    sent = False
    for chat in list(ADMIN_TELEGRAM_IDS):
        try:
            await bot.send_message(chat, _admin_text(item), parse_mode=ParseMode.HTML, reply_markup=_admin_kb(item))
            sent = True
        except Exception as e:
            logger.warning(f"izoh adminga yetmadi: {type(e).__name__}")
    if not sent and PAYMENT_CHANNEL_ID:
        try:
            await bot.send_message(PAYMENT_CHANNEL_ID, _admin_text(item), parse_mode=ParseMode.HTML,
                                   reply_markup=_admin_kb(item))
        except Exception as e:
            logger.warning(f"izoh kanalga yetmadi: {type(e).__name__}")


async def handle_text(message: types.Message):
    uid = message.from_user.id
    anonymous = _pending[uid][0]
    text = (message.text or "").strip()
    if not text:
        await message.answer("Hozircha faqat matn qabul qilinadi. Fikringizni yozib yuboring.")
        return
    now = time.time()
    recent = [t for t in _recent.get(uid, []) if now - t < 86400]
    _pending.pop(uid, None)
    if len(recent) >= DAILY_LIMIT:
        await message.answer("Bugungi izohlar soni to'ldi. Ertaga yana yozing 🙏")
        return
    async with get_db_context() as db:
        item = Feedback(anonymous=anonymous, text=text[:4000], status="yangi", bonus=0,
                        telegram_id=None if anonymous else uid,
                        username=None if anonymous else message.from_user.username,
                        full_name=None if anonymous else message.from_user.full_name)
        db.add(item)
        await db.commit()
        await db.refresh(item)
    _recent[uid] = recent + [now]
    await message.answer("✅ Rahmat! Izohingiz saqlandi va adminga yuborildi.")
    await _notify_admins(message.bot, item)


async def handle_mark(query: types.CallbackQuery):
    """Admin: izohni belgilash yoki bonus berish."""
    from backend.telegram_bot import is_admin_user, safe_edit
    if not await is_admin_user(query.bot, query.from_user.id):
        await query.answer("Faqat adminlar uchun.", show_alert=True)
        return
    try:
        _, action, raw = query.data.split(":")
        fid = int(raw)
    except ValueError:
        await query.answer()
        return
    admin = query.from_user.full_name
    now = datetime.datetime.utcnow()
    bonus_to = None
    async with get_db_context() as db:
        item = await db.get(Feedback, fid)
        if not item:
            await query.answer("Izoh topilmadi.", show_alert=True)
            return
        if action == "bonus":
            user = None
            if item.telegram_id:
                user = (await db.execute(select(User).where(User.telegram_id == item.telegram_id))).scalar_one_or_none()
            if not user:
                await query.answer("Foydalanuvchi topilmadi.", show_alert=True)
                return
            # atomik: ikki admin bossa ham bonus bir marta beriladi
            res = await db.execute(update(Feedback).where(Feedback.id == fid, Feedback.bonus == 0).values(
                bonus=1, marked_by=admin, marked_at=now))
            if res.rowcount:
                user.bonus_videos = (user.bonus_videos or 0) + 1
                bonus_to = item.telegram_id
        elif action in ("korildi", "hal"):
            item.status, item.marked_by, item.marked_at = action, admin, now
        await db.commit()
        await db.refresh(item)
    await query.answer("Saqlandi")
    await safe_edit(query.message, _admin_text(item), parse_mode=ParseMode.HTML, reply_markup=_admin_kb(item))
    if bonus_to:
        try:
            await query.bot.send_message(bonus_to, "🎁 Foydali izohingiz uchun rahmat! Hisobingizga +1 ta bepul video qo'shildi.")
        except Exception as e:
            logger.info(f"bonus xabari yuborilmadi: {type(e).__name__}")


def register(d: Dispatcher) -> None:
    d.message.register(handle_command, Command("izoh"))
    d.message.register(handle_text, _is_comment)
    d.callback_query.register(handle_callback, F.data.startswith("fb:"))
    d.callback_query.register(handle_mark, F.data.startswith("fbm:"))
