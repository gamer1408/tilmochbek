"""Qo'lda (karta) to'lov oqimi: tarif -> to'lov usuli -> chek rasmi -> kanalda admin tasdiqlaydi -> foydalanuvchiga natija.

Payment holatlari (provider="manual"): await (chek kutilmoqda) -> review (admin ko'rmoqda) -> paid | rejected | cancelled.
Tasdiqlash tugmalari kanaldagi xabarda; bosgan odam admin bo'lmasa, rad etiladi.
"""
import uuid
import logging
import datetime
from typing import Optional

from aiogram import types, F, Dispatcher
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton as Btn
from sqlalchemy import select, update

from backend.config import PAYMENT_CHANNEL_ID, ADMIN_TELEGRAM_IDS, PAYMENT_INFO, SUPPORT_CONTACT
from backend.db import get_db_context
from backend.models import User, Payment
from backend.pipeline.quota import PLANS, activate_plan, price_for, discount_active, reward_referrer_on_payment

logger = logging.getLogger("Tilmochbek-Payments")

REASONS = {"1": "summa tarif narxiga mos kelmadi", "2": "chek aniq emas yoki tushunarsiz",
           "3": "to'lov hisobimizga tushmagan"}


def _tb():
    from backend import telegram_bot as tb  # kech import: aylanma importdan qochish uchun
    return tb


def money(n) -> str:
    return f"{int(n):,}".replace(",", " ")


def _now_local() -> str:
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=5)).strftime("%d.%m %H:%M")


def _support_button() -> Optional[Btn]:
    s = (SUPPORT_CONTACT or "").strip()
    if s.startswith("@") and len(s) > 1:
        return Btn(text="💬 Admin bilan bog'lanish", url=f"https://t.me/{s[1:]}")
    if s.startswith("http"):
        return Btn(text="💬 Admin bilan bog'lanish", url=s)
    return None


def _nav_kb(*extra_rows) -> InlineKeyboardMarkup:
    rows = list(extra_rows) + [[Btn(text="👤 Profilim", callback_data="profile"), Btn(text="🏠 Bosh menyu", callback_data="home")]]
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ------------------------------------------------------------------ foydalanuvchi tomoni
async def show_manual(query: types.CallbackQuery, plan_key: str):
    """Karta rekvizitlari ekrani; chek kutuvchi to'lov yozuvini yaratadi."""
    tb = _tb()
    user = await tb.get_or_create_telegram_user(query.from_user)
    async with get_db_context() as db:
        rows = (await db.execute(select(Payment).where(
            Payment.user_id == user.id, Payment.provider == "manual", Payment.status == "await"))).scalars().all()
        pay = None
        for r in rows:  # bitta tarif uchun bitta kutuvchi yozuv, boshqalari bekor
            if r.plan == plan_key and pay is None:
                pay = r
            else:
                r.status = "cancelled"
        amount = price_for(user, plan_key)
        if pay is None:
            pay = Payment(id=uuid.uuid4().hex[:12], user_id=user.id, plan=plan_key,
                          amount=amount, status="await", provider="manual")
            db.add(pay)
        else:
            pay.amount = amount  # chegirma boshlangan/tugagan bo'lsa summa yangilanadi
        await db.commit()
    p = PLANS[plan_key]
    pct = discount_active(user)
    price_line = (f"<s>{money(p['price'])}</s> <b>{money(amount)} so'm</b> (−{pct}%)" if pct and amount != p['price']
                  else f"<b>{money(amount)} so'm</b>")
    text = (f"🧾 <b>{p['name']}</b> — {price_line}\n\n"
            f"💳 <b>To'lov rekvizitlari:</b>\n{tb.esc(PAYMENT_INFO)}\n\n"
            "1️⃣ Yuqoridagi summani o'tkazing\n"
            "2️⃣ To'lov chekini (screenshot) <b>shu chatga rasm qilib yuboring</b>\n"
            "3️⃣ Admin tekshiradi (odatda 5–30 daqiqa), tarif yoqiladi va sizga xabar keladi\n\n"
            f"⚠️ Aynan {money(amount)} so'm o'tkazing.")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [Btn(text="⬅️ Tariflarga qaytish", callback_data="show_plans")],
        [Btn(text="🏠 Bosh menyu", callback_data="home")]])
    await query.answer()
    await tb.safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_manual_callback(query: types.CallbackQuery):
    plan_key = (query.data or "").split(":", 1)[-1]
    if plan_key not in PLANS or plan_key == "free":
        await query.answer()
        return
    await show_manual(query, plan_key)


async def handle_retry_callback(query: types.CallbackQuery):
    pid = (query.data or "").split(":", 1)[-1]
    tb = _tb()
    user = await tb.get_or_create_telegram_user(query.from_user)
    async with get_db_context() as db:
        pay = (await db.execute(select(Payment).where(Payment.id == pid, Payment.user_id == user.id))).scalar_one_or_none()
        if not pay or pay.status not in ("rejected", "await"):
            await query.answer("Bu to'lov bo'yicha qayta yuborib bo'lmaydi.", show_alert=True)
            return
        pay.status = "await"
        pay.created_at = datetime.datetime.utcnow()
        plan = pay.plan
        await db.commit()
    await show_manual(query, plan)


def _caption(user: User, pay: Payment, extra: str = "") -> str:
    tb = _tb()
    uname = f" (@{tb.esc(user.telegram_username)})" if user.telegram_username else ""
    return (f"🧾 <b>Yangi to'lov</b>\n👤 {tb.esc(user.full_name)}{uname}\n🆔 TG: <code>{user.telegram_id}</code>\n"
            f"💎 Tarif: <b>{PLANS[pay.plan]['name']}</b>\n💰 Summa: <b>{money(pay.amount)} so'm</b>\n"
            f"🔖 To'lov: <code>{pay.id}</code>\n🕒 {_now_local()}{extra}")


def _review_kb(pid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        Btn(text="✅ Tasdiqlash", callback_data=f"pay:ok:{pid}"),
        Btn(text="❌ Rad etish", callback_data=f"pay:no:{pid}")]])


async def _post_for_review(message: types.Message, user: User, pay: Payment) -> bool:
    """Chekni kanalga (yo'q bo'lsa adminlarning shaxsiy chatiga) tasdiqlash tugmalari bilan yuboradi."""
    tb = _tb()
    targets = [PAYMENT_CHANNEL_ID] if PAYMENT_CHANNEL_ID else []
    fallback = list(ADMIN_TELEGRAM_IDS)
    cap, kb = _caption(user, pay), _review_kb(pay.id)
    for group in (targets, fallback):
        sent = False
        for chat in group:
            try:
                if message.photo:
                    await tb.bot.send_photo(chat, message.photo[-1].file_id, caption=cap, reply_markup=kb, parse_mode=ParseMode.HTML)
                else:
                    await tb.bot.send_document(chat, message.document.file_id, caption=cap, reply_markup=kb, parse_mode=ParseMode.HTML)
                sent = True
            except Exception as e:
                logger.warning(f"Chekni {chat} ga yuborib bo'lmadi: {e}")
        if sent:
            return True
    return False


async def handle_receipt(message: types.Message):
    """Foydalanuvchi chek rasmini (yoki PDF) yubordi."""
    tb = _tb()
    user = await tb.get_or_create_telegram_user(message.from_user)
    cutoff = datetime.datetime.utcnow() - datetime.timedelta(hours=48)
    async with get_db_context() as db:
        base = select(Payment).where(Payment.user_id == user.id, Payment.provider == "manual",
                                     Payment.created_at > cutoff).order_by(Payment.created_at.desc())
        pay = (await db.execute(base.where(Payment.status == "await"))).scalars().first()
        review = None if pay else (await db.execute(base.where(Payment.status == "review"))).scalars().first()
    if not pay:
        if review:
            await message.answer("⏳ Oldingi chekingiz hozir ko'rib chiqilmoqda. Natija shu yerga keladi.", reply_markup=_nav_kb())
        else:
            await message.answer("🧾 Chekni qabul qilish uchun avval tarifni tanlang:", reply_markup=tb.plans_keyboard())
        return
    if not await _post_for_review(message, user, pay):
        await message.answer("⚠️ Chekni adminga yetkazib bo'lmadi. Birozdan so'ng qayta yuboring"
                             + (f" yoki yozing: {tb.esc(SUPPORT_CONTACT)}" if SUPPORT_CONTACT else "") + ".",
                             parse_mode=ParseMode.HTML)
        return
    async with get_db_context() as db:
        await db.execute(update(Payment).where(Payment.id == pay.id, Payment.status == "await").values(status="review"))
        await db.commit()
    await message.answer(
        f"✅ <b>Chek adminga yuborildi.</b>\n💎 {PLANS[pay.plan]['name']} — {money(pay.amount)} so'm\n\n"
        "Admin tekshirishi bilan natijani shu yerga yuboraman (odatda 5–30 daqiqa). Kutayotganda videolarni tarjima qilishda "
        "joriy tarifingizdan foydalanishingiz mumkin.", parse_mode=ParseMode.HTML, reply_markup=_nav_kb())


# ------------------------------------------------------------------ admin tomoni
async def _is_admin(query: types.CallbackQuery) -> bool:
    uid = query.from_user.id
    if uid in ADMIN_TELEGRAM_IDS:
        return True
    if PAYMENT_CHANNEL_ID:
        try:
            m = await _tb().bot.get_chat_member(PAYMENT_CHANNEL_ID, uid)
            return str(getattr(m.status, "value", m.status)) in ("creator", "administrator")
        except Exception:
            return False
    return False


async def _mark(query: types.CallbackQuery, suffix: str):
    """Kanal xabariga qaror yozib, tugmalarni olib tashlaydi."""
    msg = query.message
    try:
        base = msg.html_text or ""
        if msg.photo or msg.document:
            await msg.edit_caption(caption=base + suffix, parse_mode=ParseMode.HTML, reply_markup=None)
        else:
            await msg.edit_text(base + suffix, parse_mode=ParseMode.HTML, reply_markup=None)
    except Exception as e:
        logger.warning(f"Kanal xabarini yangilab bo'lmadi: {e}")


def _admin_name(query: types.CallbackQuery) -> str:
    u = query.from_user
    return _tb().esc(u.full_name + (f" (@{u.username})" if u.username else ""))


async def handle_pay_callback(query: types.CallbackQuery):
    """pay:ok:<id> | pay:no:<id> | pay:r:<id>:<kod> | pay:back:<id>"""
    tb = _tb()
    if not await _is_admin(query):
        await query.answer("Faqat adminlar bu tugmani bosa oladi.", show_alert=True)
        return
    parts = (query.data or "").split(":")
    if len(parts) < 3:
        await query.answer()
        return
    action, pid = parts[1], parts[2]

    if action == "no":  # sabab tanlash
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [Btn(text=f"❌ {txt.capitalize()}", callback_data=f"pay:r:{pid}:{code}")] for code, txt in REASONS.items()
        ] + [[Btn(text="↩️ Orqaga", callback_data=f"pay:back:{pid}")]])
        await query.answer()
        try:
            await query.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass
        return
    if action == "back":
        await query.answer()
        try:
            await query.message.edit_reply_markup(reply_markup=_review_kb(pid))
        except Exception:
            pass
        return

    async with get_db_context() as db:
        pay = (await db.execute(select(Payment).where(Payment.id == pid))).scalar_one_or_none()
        if not pay:
            await query.answer("To'lov topilmadi.", show_alert=True)
            return
        user = (await db.execute(select(User).where(User.id == pay.user_id))).scalar_one_or_none()
        new_status = "paid" if action == "ok" else "rejected"
        # atomik: ikki admin bir vaqtda bossa, faqat birinchisi o'tadi
        res = await db.execute(update(Payment).where(Payment.id == pid, Payment.status == "review").values(
            status=new_status, paid_at=datetime.datetime.utcnow() if action == "ok" else None))
        if res.rowcount == 0:
            await db.commit()
            await query.answer("Bu to'lov allaqachon ko'rib chiqilgan.", show_alert=True)
            await _mark(query, "")
            return
        await db.commit()
        inviter = None
        if action == "ok" and user:
            user = await activate_plan(db, user, pay.plan)
            inviter = await reward_referrer_on_payment(db, user)
    if inviter:
        try:
            await tb.notify_referral_reward(inviter, user)
        except Exception as e:
            logger.warning(f"Referral reward notify failed: {e}")
    if action == "ok" and user:
        from backend import funnel
        await funnel.after_payment(user.id)

    who = _admin_name(query)
    plan_name = PLANS[pay.plan]["name"]
    if action == "ok":
        await query.answer("Tasdiqlandi ✅")
        await _mark(query, f"\n\n✅ <b>TASDIQLANDI</b> — {who}, {_now_local()}")
        logger.info(f"Manual payment {pid} tasdiqlandi: user {pay.user_id} -> {pay.plan}")
        if user and user.telegram_id:
            try:
                await tb.bot.send_message(
                    user.telegram_id,
                    f"✅ <b>To'lov tasdiqlandi!</b>\n💎 <b>{plan_name}</b> tarifi yoqildi — {user.plan_expires_at:%Y-%m-%d} gacha.\n\n"
                    "Endi YouTube havolasini shu yerga yuboring, dublyaj qilib beraman. 🎬",
                    parse_mode=ParseMode.HTML, reply_markup=_nav_kb())
            except Exception as e:
                logger.warning(f"Foydalanuvchiga xabar yuborilmadi: {e}")
                await query.message.answer(f"⚠️ Tarif yoqildi, lekin foydalanuvchiga xabar bormadi (TG {user.telegram_id}).")
        return

    reason = REASONS.get(parts[3] if len(parts) > 3 else "", "chek tasdiqlanmadi")
    await query.answer("Rad etildi")
    await _mark(query, f"\n\n❌ <b>RAD ETILDI</b> ({reason}) — {who}, {_now_local()}")
    logger.info(f"Manual payment {pid} rad etildi: {reason}")
    if user and user.telegram_id:
        rows = [[Btn(text="🔁 Chekni qayta yuborish", callback_data=f"retry:{pid}")]]
        sb = _support_button()
        if sb:
            rows.append([sb])
        rows.append([Btn(text="💎 Tariflar", callback_data="show_plans")])
        try:
            await tb.bot.send_message(
                user.telegram_id,
                f"❌ <b>To'lov tasdiqlanmadi</b>\nSabab: {reason}.\n\n<b>Nima qilish mumkin:</b>\n"
                "• To'g'ri summa va aniq chek bilan qayta yuboring\n"
                "• Pul yechilgan bo'lsa, admin bilan bog'laning",
                parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        except Exception as e:
            logger.warning(f"Foydalanuvchiga xabar yuborilmadi: {e}")


def register(d: Dispatcher):
    private = F.chat.type == "private"
    d.callback_query.register(handle_pay_callback, F.data.startswith("pay:"))
    d.callback_query.register(handle_manual_callback, F.data.startswith("manual:"))
    d.callback_query.register(handle_retry_callback, F.data.startswith("retry:"))
    d.message.register(handle_receipt, private, F.photo | (F.document & F.document.mime_type.in_({
        "application/pdf", "image/jpeg", "image/png", "image/webp"})))
