"""Sotuv voronkasi (brend kitobi, 4-bo'lim): TOP-10 sovg'a kutubxonasi, 3 savol va shaxsiy tarif tavsiyasi,
24 soatlik birinchi xarid bonusi, 1/3/7-kun kuzatuv xabarlari va admin uchun /feed Excel hisobot."""
import os
import re
import asyncio
import logging
import datetime
from pathlib import Path
from typing import Optional, List, Tuple, Dict

from aiogram import types
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from sqlalchemy import select, func

from backend import sheets
from backend.config import TEMP_DIR, ADMIN_TELEGRAM_IDS
from backend.db import get_db_context
from backend.models import User, DubJob, Payment, Recommendation, UserRecommendation, LinkEvent, PartnerWaitlist, ActionLog, Feedback
from backend.pipeline.quota import PLANS, price_for, effective_plan_key

logger = logging.getLogger("Tilmochbek-Funnel")

FIRST_OFFER_BONUS_VIDEOS = int(os.getenv("FIRST_OFFER_BONUS_VIDEOS", "3"))
FIRST_OFFER_HOURS = 24
FOLLOWUP_DAYS = {1: 1, 2: 3, 3: 7}          # bosqich -> ro'yxatdan o'tgandan keyingi kun
SOCIAL_PROOF_MIN = 10                        # bundan kam bo'lsa, raqam aytilmaydi
TZ = datetime.timedelta(hours=5)             # Toshkent

GOALS: Dict[str, Tuple[str, str]] = {
    "study": ("📚 O'qish", "o'qish uchun"),
    "work": ("💼 Ish va kasb", "ish va kasb uchun"),
    "biz": ("📈 Biznes", "biznes uchun"),
    "channel": ("🎓 Kanal yoki o'quvchilarim", "kanalingiz yoki o'quvchilaringiz uchun"),
}
VOLUMES: Dict[str, str] = {"1": "1–3 ta", "4": "4–10 ta", "10": "10–30 ta", "30": "30 tadan ko'p"}
TOPICS: Dict[str, str] = {
    "biz": "💰 Biznes va pul", "self": "🌱 Shaxsiy rivojlanish", "it": "🤖 IT va AI",
    "sci": "🔬 Ilm-fan", "other": "✨ Boshqa",
}
PLAN_PITCH = {
    "weekly": "Bir hafta, 10 ta dars. Bitta tushlik narxiga yangi soha bilan tanishasiz.",
    "monthly": "Har kuni bitta yangi bilim: bir oyda 35 ta dunyo darajasidagi dars, har biri 1 soatgacha.",
    "vip": "Kuniga 2 ta dars, 2 soatlik ma'ruzalar ham: kanal, o'quvchilar va jiddiy o'rganish uchun.",
}
GOAL_FINISH_LINE = {
    "study": "Tengdoshlaringiz til o'rganguncha, siz dunyoning eng kuchli universitetlari darslarini o'zbekcha ko'rasiz.",
    "work": "Kasbingiz bo'yicha dunyodagi eng yaxshi mutaxassislar darsini o'z tilingizda ko'ring va ertaga ishda qo'llang.",
    "biz": "Dunyo tadbirkorlari o'z jamoasiga o'rgatayotganini bugun kechqurun o'zbekcha ko'rasiz, ertaga biznesingizda qo'llaysiz.",
    "channel": "Kanalingiz va o'quvchilaringiz uchun har kuni sifatli o'zbekcha bilim, tarjimonga pul to'lamasdan.",
}
DEFAULT_FINISH_LINE = ("Ingliz tilini o'rganishga yillar ketadi. Dunyodagi eng yaxshi darslarning o'zini esa "
                       "bugunoq o'z tilingizda ko'rishingiz mumkin.")


def _tb():
    from backend import telegram_bot
    return telegram_bot


def utcnow() -> datetime.datetime:
    return datetime.datetime.utcnow()


def money(n: int) -> str:
    return f"{int(n):,}".replace(",", " ")


def recommend_plan(goal: Optional[str], volume: Optional[str]) -> str:
    if volume == "30" or (goal == "channel" and volume == "10"):
        return "vip"
    if volume in ("4", "10"):
        return "monthly"
    return "weekly"


def is_b2b(goal: Optional[str], volume: Optional[str]) -> bool:
    return goal == "channel" or volume == "30"


async def _paid_count(db, user_id: int) -> int:
    return int((await db.execute(select(func.count(Payment.id)).where(
        Payment.user_id == user_id, Payment.status == "paid"))).scalar() or 0)


def _offer_active(user: User) -> bool:
    return bool(user.first_offer_until and user.first_offer_until > utcnow())


def _plan_line(user: User, plan_key: str) -> str:
    p = PLANS[plan_key]
    return f"💎 <b>Sizga mos: {p['name']}, {money(price_for(user, plan_key))} so'm.</b>\n{PLAN_PITCH[plan_key]}"


def _buy_row(user: User, plan_key: str) -> List[InlineKeyboardButton]:
    p = PLANS[plan_key]
    return [InlineKeyboardButton(text=f"💳 {p['name']} — {money(price_for(user, plan_key))} so'm",
                                 callback_data=f"buy:{plan_key}")]


def _home_row() -> List[InlineKeyboardButton]:
    return [InlineKeyboardButton(text="🏠 Bosh menyu", callback_data="home")]


# ---------- TOP-10 sovg'a kutubxonasi (t.me/bot?start=top10) ----------

async def top10_rows(limit: int = 10) -> List[Recommendation]:
    """Eng ko'p ochilgan faol tavsiyalar (teng bo'lsa, yangisi oldin)."""
    n = func.count(UserRecommendation.id).label("n")
    async with get_db_context() as db:
        q = (select(Recommendation, n)
             .outerjoin(UserRecommendation, UserRecommendation.rec_id == Recommendation.id)
             .where(Recommendation.active == True)  # noqa: E712
             .group_by(Recommendation.id)
             .order_by(n.desc(), Recommendation.created_at.desc())
             .limit(limit))
        return [r[0] for r in (await db.execute(q)).all()]


async def top10_view() -> Tuple[str, InlineKeyboardMarkup]:
    rows = await top10_rows()
    if not rows:
        return ("🎁 <b>TOP-10 darslar</b>\n\nTanlov tayyorlanmoqda. Hozircha ko'rmoqchi bo'lgan YouTube havolangizni "
                "tashlang: bir necha daqiqada u o'zbek tilida gapiradi."), InlineKeyboardMarkup(inline_keyboard=[_home_row()])
    tb = _tb()
    lines = ["🎁 <b>TOP-10: eng ko'p ochilgan darslar</b>",
             "Hammasi allaqachon o'zbek tilida. Ochish tarif limitingizdan ayirilmaydi.\n"]
    buttons = []
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. {tb.esc(r.title[:70])} · {float(r.duration or 0) / 60:.0f} daq")
        buttons.append([InlineKeyboardButton(text=f"▶️ {i}. {r.title[:34]}", callback_data=f"top:{r.id}")])
    buttons.append(_home_row())
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def send_top10(message: types.Message):
    text, kb = await top10_view()
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_top10_command(message: types.Message):
    await _tb().get_or_create_telegram_user(message.from_user)
    await send_top10(message)


async def handle_top10_callback(query: types.CallbackQuery):
    text, kb = await top10_view()
    await query.answer()
    await _tb().safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


async def handle_top_item(query: types.CallbackQuery):
    rid = (query.data or "").split(":", 1)[-1]
    user = await _tb().get_or_create_telegram_user(query.from_user)
    await query.answer()
    await _tb()._send_recommendation(query.message, user, rid)


# ---------- birinchi videodan keyin: 3 savol va shaxsiy tarif ----------

def quiz_invite_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎯 Mos tarifni tanlash (3 savol)", callback_data="q:start")],
        [InlineKeyboardButton(text="🎁 TOP-10 darslar", callback_data="top10")]])


async def maybe_invite_quiz(chat_id: int, user_id: Optional[int]):
    """Bepul foydalanuvchi birinchi videosini olgach, bir marta 3 savolni taklif qiladi."""
    bot = _tb().bot
    if not bot or not user_id:
        return
    try:
        async with get_db_context() as db:
            u = await db.get(User, user_id)
            if not u or u.quiz_asked_at or u.quiz_at or effective_plan_key(u) != "free" or await _paid_count(db, u.id):
                return
            u.quiz_asked_at = utcnow()
            await db.commit()
        await asyncio.sleep(2)
        await bot.send_message(chat_id, "🎉 <b>Darsingiz o'zbek tilida tayyor!</b>\n\n"
                                        "Keyingi darslar uchun sizga mos tarifni tanlab beraymi? 3 ta savol, 20 soniya. 👇",
                               parse_mode=ParseMode.HTML, reply_markup=quiz_invite_kb())
    except Exception as e:
        logger.warning(f"quiz invite failed: {e}")


def _q1():
    rows = [[InlineKeyboardButton(text=GOALS[a][0], callback_data=f"q:g:{a}"),
             InlineKeyboardButton(text=GOALS[b][0], callback_data=f"q:g:{b}")] for a, b in (("study", "work"), ("biz", "channel"))]
    return "🎯 <b>1/3.</b> Videolarni nima uchun ko'rasiz?", InlineKeyboardMarkup(inline_keyboard=rows)


def _q2():
    rows = [[InlineKeyboardButton(text=VOLUMES[a], callback_data=f"q:v:{a}"),
             InlineKeyboardButton(text=VOLUMES[b], callback_data=f"q:v:{b}")] for a, b in (("1", "4"), ("10", "30"))]
    return "🎯 <b>2/3.</b> Oyiga nechta video ko'rmoqchisiz?", InlineKeyboardMarkup(inline_keyboard=rows)


def _q3():
    keys = list(TOPICS)
    rows = [[InlineKeyboardButton(text=TOPICS[k], callback_data=f"q:t:{k}") for k in keys[i:i + 2]] for i in range(0, len(keys), 2)]
    return "🎯 <b>3/3.</b> Qaysi mavzu sizga eng kerak?", InlineKeyboardMarkup(inline_keyboard=rows)


def quiz_result(user: User) -> Tuple[str, InlineKeyboardMarkup]:
    plan_key = recommend_plan(user.quiz_goal, user.quiz_volume)
    goal = GOALS.get(user.quiz_goal or "", ("", "o'zingiz uchun"))[1]
    vol = VOLUMES.get(user.quiz_volume or "", "bir necha")
    topic = TOPICS.get(user.quiz_topic or "", "").split(" ", 1)[-1].lower()
    text = (f"✅ <b>Rahmat! Sizga mos tarif tayyor.</b>\n\n"
            f"Siz {goal} oyiga {vol} video ko'rmoqchisiz" + (f", asosiy mavzu: {topic}" if topic else "") + ".\n\n"
            + _plan_line(user, plan_key))
    if _offer_active(user):
        text += (f"\n\n🎁 Faqat siz uchun: 24 soat ichida istalgan tarifni olsangiz, "
                 f"<b>+{FIRST_OFFER_BONUS_VIDEOS} video sovg'a</b>.")
    rows = [_buy_row(user, plan_key), [InlineKeyboardButton(text="💎 Boshqa tariflar", callback_data="show_plans")]]
    if is_b2b(user.quiz_goal, user.quiz_volume):
        rows.append([InlineKeyboardButton(text="📞 Tashkilot uchun paket: qo'ng'iroqqa yozilish", callback_data="q:call")])
    rows.append(_home_row())
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _notify_admins_call(user: User, tg_user: types.User):
    bot = _tb().bot
    if not bot:
        return
    esc = _tb().esc
    uname = f"@{tg_user.username}" if tg_user.username else "username yo'q"
    text = (f"📞 <b>Qo'ng'iroq so'rovi (tashkilot paketi)</b>\n"
            f"<a href=\"tg://user?id={tg_user.id}\">{esc(user.full_name)}</a> ({esc(uname)}, id {tg_user.id})\n"
            f"Maqsad: {esc(GOALS.get(user.quiz_goal or '', ('—',))[0])} · Hajm: {esc(VOLUMES.get(user.quiz_volume or '', '—'))} oyiga"
            f" · Mavzu: {esc(TOPICS.get(user.quiz_topic or '', '—'))}\n24 soat ichida yozing.")
    for aid in ADMIN_TELEGRAM_IDS:
        try:
            await bot.send_message(aid, text, parse_mode=ParseMode.HTML)
        except Exception:
            pass


async def handle_quiz(query: types.CallbackQuery):
    tb = _tb()
    parts = (query.data or "").split(":")
    step = parts[1] if len(parts) > 1 else ""
    val = parts[2] if len(parts) > 2 else ""
    user = await tb.get_or_create_telegram_user(query.from_user)
    if step == "start":
        text, kb = _q1()
    elif step == "g" and val in GOALS:
        async with get_db_context() as db:
            u = await db.get(User, user.id)
            u.quiz_goal = val
            await db.commit()
        text, kb = _q2()
    elif step == "v" and val in VOLUMES:
        async with get_db_context() as db:
            u = await db.get(User, user.id)
            u.quiz_volume = val
            await db.commit()
        text, kb = _q3()
    elif step == "t" and val in TOPICS:
        async with get_db_context() as db:
            u = await db.get(User, user.id)
            u.quiz_topic = val
            u.quiz_at = utcnow()
            if not await _paid_count(db, u.id) and not _offer_active(u):
                u.first_offer_until = utcnow() + datetime.timedelta(hours=FIRST_OFFER_HOURS)
            await db.commit()
            await db.refresh(u)
        text, kb = quiz_result(u)
    elif step == "call":
        async with get_db_context() as db:
            u = await db.get(User, user.id)
            first = u.call_requested_at is None
            if first:
                u.call_requested_at = utcnow()
                await db.commit()
        if first:
            await _notify_admins_call(u, query.from_user)
            await query.answer("✅ So'rov qabul qilindi")
        else:
            await query.answer("So'rovingiz allaqachon qabul qilingan", show_alert=True)
            return
        await tb.safe_edit(query.message,
                           "📞 <b>Rahmat! So'rovingiz qabul qilindi.</b>\n\nJamoamiz 24 soat ichida shu Telegram orqali "
                           "yozadi va tashkilotingiz uchun paket taklif qiladi.",
                           parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(inline_keyboard=[_home_row()]))
        return
    else:
        await query.answer()
        return
    await query.answer()
    await tb.safe_edit(query.message, text, parse_mode=ParseMode.HTML, reply_markup=kb)


# ---------- birinchi xarid bonusi (24 soat) ----------

async def apply_first_offer_bonus(user_id: int) -> int:
    """Birinchi to'lov 24 soatlik taklif muddatida bo'lsa, +N video qo'shadi. Qaytaradi: qo'shilgan videolar soni."""
    async with get_db_context() as db:
        u = await db.get(User, user_id)
        if not u or not _offer_active(u) or await _paid_count(db, u.id) != 1:
            return 0
        u.bonus_videos = int(u.bonus_videos or 0) + FIRST_OFFER_BONUS_VIDEOS
        u.first_offer_until = None
        u.followup_stage = 3
        await db.commit()
        return FIRST_OFFER_BONUS_VIDEOS


async def after_payment(user_id: int):
    """To'lov tasdiqlangandan keyin chaqiriladi (Click va karta orqali)."""
    try:
        n = await apply_first_offer_bonus(user_id)
        if not n:
            return
        bot = _tb().bot
        async with get_db_context() as db:
            u = await db.get(User, user_id)
        if bot and u and u.telegram_id:
            await bot.send_message(u.telegram_id, f"🎁 <b>Sovg'a: +{n} video</b> hisobingizga qo'shildi. Yoqimli o'rganish!",
                                   parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.warning(f"first offer bonus failed: {e}")


# ---------- 1/3/7-kun kuzatuv xabarlari (faqat hali to'lamaganlarga, keyin jim turamiz) ----------

def followup_message(stage: int, user: User, recent_videos: int, has_videos: bool) -> Tuple[str, InlineKeyboardMarkup]:
    tb = _tb()
    if stage == 1:
        text = "📚 <b>Bugun nimani o'rganamiz?</b>\n\n"
        if recent_videos >= SOCIAL_PROOF_MIN:
            text += f"So'nggi 7 kunda Tilmochbek'da <b>{recent_videos} ta</b> video o'zbek tiliga o'girildi.\n"
        text += "Eng ko'p ochilgan darslar tayyor turibdi: ochish limitingizdan ayirilmaydi. 👇"
        if not has_videos:
            text += "\n\nYoki ko'rmoqchi bo'lgan YouTube havolangizni tashlang: birinchi video bepul."
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎁 TOP-10 darslar", callback_data="top10")], _home_row()])
        return text, kb
    if stage == 2:
        plan_key = recommend_plan(user.quiz_goal, user.quiz_volume) if user.quiz_at else "monthly"
        text = ("💡 <b>Siz uchun bir g'oya</b>\n\n" + GOAL_FINISH_LINE.get(user.quiz_goal or "", DEFAULT_FINISH_LINE)
                + "\n\n" + _plan_line(user, plan_key))
        rows = [_buy_row(user, plan_key)]
        if not user.quiz_at:
            rows.append([InlineKeyboardButton(text="🎯 Mos tarifni tanlash (3 savol)", callback_data="q:start")])
        rows.append([InlineKeyboardButton(text="💎 Barcha tariflar", callback_data="show_plans")])
        return text, InlineKeyboardMarkup(inline_keyboard=rows)
    plan_key = recommend_plan(user.quiz_goal, user.quiz_volume) if user.quiz_at else "monthly"
    text = ("🎁 <b>Siz uchun sovg'a</b>\n\n"
            f"Bugun istalgan tarifni olsangiz, hisobingizga <b>+{FIRST_OFFER_BONUS_VIDEOS} video</b> qo'shamiz. "
            f"Taklif 24 soat amal qiladi.\n\n" + _plan_line(user, plan_key))
    return text, tb.plans_keyboard()


async def followup_tick(now: Optional[datetime.datetime] = None) -> int:
    """Bir aylanish: muddati kelgan foydalanuvchiga eng so'nggi bosqich xabarini yuboradi. Qaytaradi: yuborilganlar soni."""
    tb = _tb()
    bot = tb.bot
    if not bot:
        return 0
    now = now or utcnow()
    sent = 0
    async with get_db_context() as db:
        users = (await db.execute(select(User).where(
            User.telegram_id.isnot(None), func.coalesce(User.followup_stage, 0) < 3,
            User.created_at <= now - datetime.timedelta(days=1)))).scalars().all()
        if not users:
            return 0
        paid_ids = set((await db.execute(select(Payment.user_id).where(Payment.status == "paid"))).scalars().all())
        done = dict((await db.execute(select(DubJob.user_id, func.count(DubJob.id)).where(
            DubJob.status == "completed").group_by(DubJob.user_id))).all())
        recent = int((await db.execute(select(func.count(DubJob.id)).where(
            DubJob.status == "completed", DubJob.created_at >= now - datetime.timedelta(days=7)))).scalar() or 0)
        for u in users:
            if u.id in paid_ids or effective_plan_key(u) != "free":
                u.followup_stage = 3
                await db.commit()
                continue
            age = now - u.created_at
            due = max((s for s, d in FOLLOWUP_DAYS.items() if age >= datetime.timedelta(days=d)), default=0)
            if due <= int(u.followup_stage or 0):
                continue
            u.followup_stage = due
            if due == 3 and not _offer_active(u):
                u.first_offer_until = now + datetime.timedelta(hours=FIRST_OFFER_HOURS)
            await db.commit()
            text, kb = followup_message(due, u, recent, bool(done.get(u.id)))
            try:
                await bot.send_message(u.telegram_id, text, parse_mode=ParseMode.HTML, reply_markup=kb)
                sent += 1
            except Exception as e:  # bloklagan foydalanuvchi: bosqich baribir yozildi, qayta urinmaymiz
                logger.info(f"followup {due} not sent to {u.telegram_id}: {e}")
            await asyncio.sleep(0.05)
    return sent


async def free_renew_tick(now: Optional[datetime.datetime] = None) -> int:
    """Bepul limiti qayta ochilganlarga bir marta eslatma. Faqat Toshkent vaqti 10:00-20:00 da."""
    tb = _tb()
    bot = tb.bot
    now = now or utcnow()
    if not bot or not 10 <= (now + TZ).hour < 20:
        return 0
    week = datetime.timedelta(days=PLANS["free"]["days"])
    sent = 0
    async with get_db_context() as db:
        last = (await db.execute(select(DubJob.user_id, func.max(DubJob.created_at)).where(
            DubJob.status == "completed").group_by(DubJob.user_id))).all()
        due = {uid: t for uid, t in last if uid and t and week <= now - t <= datetime.timedelta(days=30)}
        if not due:
            return 0
        users = (await db.execute(select(User).where(User.id.in_(list(due)), User.telegram_id.isnot(None)))).scalars().all()
        for u in users:
            if effective_plan_key(u) != "free" or (u.free_notice_at and u.free_notice_at > due[u.id]):
                continue
            u.free_notice_at = now
            await db.commit()
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🎁 TOP-10 darslar", callback_data="top10")], _home_row()])
            try:
                await bot.send_message(
                    u.telegram_id, "🎁 <b>Bepul videongiz yangilandi!</b>\n\nYana 1 ta videoni (30 daqiqagacha) "
                    "o'zbekcha ko'rishingiz mumkin. YouTube havolasini yuboring.", parse_mode=ParseMode.HTML, reply_markup=kb)
                sent += 1
            except Exception as e:  # botni bloklagan: qayta urinmaymiz
                logger.info(f"free renew notice not sent to {u.telegram_id}: {e}")
            if sent >= 100:  # qolganlari keyingi aylanishda
                break
            await asyncio.sleep(0.05)
    return sent


async def followup_loop(interval_s: int = 1800):
    await asyncio.sleep(90)
    while True:
        try:
            n = await followup_tick()
            if n:
                logger.info(f"Follow-up messages sent: {n}")
        except Exception as e:
            logger.error(f"followup_loop error: {e}")
        try:
            await free_renew_tick()
        except Exception as e:
            logger.error(f"free_renew error: {e}")
        await asyncio.sleep(interval_s)


# ---------- havolalar jurnali: har bir yuborilgan video havolasi va uning taqdiri ----------

ABANDON_MINUTES = 10
LINK_STATUS = {
    "received": "Ovoz tanlanmadi (tashlab ketilgan)",
    "limit": "Limit tugagan: boshlanmadi",
    "busy": "Oldingi video tugamagan: boshlanmadi",
    "cached": "Tayyor (avval tayyorlangan)",
    "started": "Jarayonda",
    "completed": "Tayyor",
    "failed": "Xato",
}


async def log_link(user: Optional[User], url: str, source: str, status: str = "received",
                   job_id: Optional[str] = None, error: Optional[str] = None) -> Optional[int]:
    """Yangi havola yozuvi. Xato bo'lsa ham asosiy ishni to'xtatmaydi. Qaytaradi: yozuv ID."""
    try:
        key, _ = video_key(url)
        async with get_db_context() as db:
            ev = LinkEvent(user_id=getattr(user, "id", None), telegram_id=getattr(user, "telegram_id", None),
                           url=(url or "")[:1000], video_key=key[:120], source=source[:16], status=status,
                           job_id=job_id, error=(error or "")[:500] or None)
            db.add(ev)
            await db.commit()
            sheets.log(f"havola:{status}", ev.telegram_id, getattr(user, "full_name", ""), f"{source} {url}")
            return ev.id
    except Exception as e:
        logger.warning(f"log_link failed: {e}")
        return None


async def update_link(link_id: Optional[int], status: Optional[str] = None, job_id: Optional[str] = None,
                      error: Optional[str] = None):
    if not link_id:
        return
    try:
        async with get_db_context() as db:
            ev = await db.get(LinkEvent, link_id)
            if not ev:
                return
            if status:
                ev.status = status
            if job_id:
                ev.job_id = job_id
            if error:
                ev.error = error[:500]
            ev.updated_at = utcnow()
            await db.commit()
            if status:
                sheets.log(f"natija:{status}", ev.telegram_id, "", f"{ev.url} {error or ''}")
    except Exception as e:
        logger.warning(f"update_link failed: {e}")


def link_outcome(ev: LinkEvent, job: Optional[DubJob], now: Optional[datetime.datetime] = None) -> Tuple[str, str]:
    """(holat kodi, o'zbekcha izoh) — DubJob natijasi bilan birga."""
    now = now or utcnow()
    st = ev.status or "received"
    if st == "started":
        if job is not None and job.status == "completed":
            st = "completed"
        elif job is not None and job.status == "failed":
            st = "failed"
    if st == "received" and ev.created_at and now - ev.created_at < datetime.timedelta(minutes=ABANDON_MINUTES):
        return "waiting", "Ovoz tanlanishi kutilmoqda"
    label = LINK_STATUS.get(st, st)
    err = (job.error if job is not None and job.error else ev.error) or ""
    if st == "failed" and err:
        label += ": " + err[:120]
    return st, label


# ---------- /feed: barcha so'ralgan videolar va statistika (Excel) ----------

_YT_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([\w\-]{6,20})")


def video_key(url: str) -> Tuple[str, str]:
    """(kalit, toza havola). Fayl yuklangan bo'lsa: ("fayl", "")."""
    url = url or ""
    m = _YT_ID.search(url)
    if m:
        return m.group(1), f"https://youtu.be/{m.group(1)}"
    if url.startswith("http"):
        return url[:120], url
    return "fayl", ""


def _fmt(dt: Optional[datetime.datetime], with_time: bool = True) -> str:
    if not dt:
        return ""
    return (dt + TZ).strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")


def _label(d: Dict[str, Tuple[str, str]], k: Optional[str]) -> str:
    v = d.get(k or "")
    return (v[0] if isinstance(v, tuple) else v).split(" ", 1)[-1] if v else ""


def _src(u) -> str:
    """Foydalanuvchi qayerdan kelgan (eski foydalanuvchilarda belgi yo'q)."""
    return (getattr(u, "signup_source", None) or "") or ("sayt" if not u.telegram_id else "noma'lum")


def _counts(values: List[str]) -> str:
    c: Dict[str, int] = {}
    for v in values:
        if v:
            c[v] = c.get(v, 0) + 1
    return ", ".join(f"{k}: {n}" for k, n in sorted(c.items(), key=lambda x: -x[1]))


def _safe(v):
    if not isinstance(v, str):
        return v
    v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)[:32000]
    return "'" + v if v[:1] in ("=", "+", "-", "@") and not re.fullmatch(r"@\w+", v) else v


async def build_feed_xlsx() -> Tuple[str, Dict[str, int]]:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment

    await sheets.flush_actions()
    async with get_db_context() as db:
        users = {u.id: u for u in (await db.execute(select(User))).scalars().all()}
        all_pays = (await db.execute(select(Payment).order_by(Payment.created_at))).scalars().all()
        partners = {w.telegram_id: w for w in (await db.execute(select(PartnerWaitlist))).scalars().all()}
        actions = (await db.execute(select(ActionLog).order_by(ActionLog.created_at.desc()).limit(100000))).scalars().all()
        jobs = (await db.execute(select(DubJob).order_by(DubJob.created_at.desc()))).scalars().all()
        pays = (await db.execute(select(Payment).where(Payment.status == "paid"))).scalars().all()
        recs = (await db.execute(select(Recommendation))).scalars().all()
        links = (await db.execute(select(LinkEvent).order_by(LinkEvent.created_at.desc()))).scalars().all()
        rec_opens = dict((await db.execute(select(UserRecommendation.rec_id, func.count(UserRecommendation.id))
                                           .group_by(UserRecommendation.rec_id))).all())

    paid_by_user: Dict[int, List[int]] = {}
    for p in pays:
        paid_by_user.setdefault(p.user_id, []).append(int(p.amount or 0))

    def uname(u: Optional[User]) -> str:
        return f"@{u.telegram_username}" if u and u.telegram_username else ""

    def ulink(u: Optional[User]) -> str:
        if not u or not u.telegram_id:
            return ""
        return f"https://t.me/{u.telegram_username}" if u.telegram_username else f"tg://user?id={u.telegram_id}"

    # Videolar bo'yicha yig'ish
    vids: Dict[str, Dict] = {}
    for j in jobs:
        key, link = video_key(j.youtube_url)
        if key == "fayl":
            continue
        v = vids.setdefault(key, {"link": link, "title": "", "dur": 0.0, "n": 0, "ok": 0, "fail": 0, "users": set(),
                                  "first": None, "last": None, "male": 0, "female": 0, "goals": [], "topics": [], "plans": []})
        v["n"] += 1
        v["ok"] += j.status == "completed"
        v["fail"] += j.status == "failed"
        if j.video_title and j.video_title != "YouTube Video":
            v["title"] = v["title"] or j.video_title
        v["dur"] = max(v["dur"], float(j.video_duration or 0))
        v["male" if (j.voice_gender or "male") == "male" else "female"] += 1
        v["first"] = min(filter(None, [v["first"], j.created_at]), default=None)
        v["last"] = max(filter(None, [v["last"], j.created_at]), default=None)
        if j.user_id and j.user_id not in v["users"]:
            v["users"].add(j.user_id)
            u = users.get(j.user_id)
            if u:
                v["goals"].append(_label(GOALS, u.quiz_goal))
                v["topics"].append(_label(TOPICS, u.quiz_topic))
                v["plans"].append("to'lagan" if u.id in paid_by_user else "bepul")

    # Havolalar jurnali: har bir yuborilgan havola va natijasi
    job_by_id = {j.id: j for j in jobs}
    now = utcnow()
    link_rows, link_stats = [], {}
    for ev in links:
        job = job_by_id.get(ev.job_id) if ev.job_id else None
        code, label = link_outcome(ev, job, now)
        link_stats[code] = link_stats.get(code, 0) + 1
        u = users.get(ev.user_id)
        key, link = video_key(ev.url)
        if key != "fayl":
            v = vids.setdefault(key, {"link": link, "title": "", "dur": 0.0, "n": 0, "ok": 0, "fail": 0, "users": set(),
                                      "first": None, "last": None, "male": 0, "female": 0, "goals": [], "topics": [], "plans": []})
            v["sent"] = v.get("sent", 0) + 1
            v["abandoned"] = v.get("abandoned", 0) + (code == "received")
            v["blocked"] = v.get("blocked", 0) + (code in ("limit", "busy"))
            v["first"] = min(filter(None, [v["first"], ev.created_at]), default=None)
            v["last"] = max(filter(None, [v["last"], ev.created_at]), default=None)
        link_rows.append([_fmt(ev.created_at), u.full_name if u else "", uname(u), ulink(u), ev.telegram_id or "",
                          link or ev.url, (job.video_title if job else "") or "", ev.source or "", label,
                          round(float(job.video_duration or 0) / 60, 1) if job else "",
                          (u.plan or "free") if u else ""])

    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="121212")
    link_font = Font(color="1F5FBF", underline="single")

    def sheet(ws, head, rows, widths, link_cols=()):
        ws.append(head)
        for c in ws[1]:
            c.font, c.fill = head_font, head_fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
        for r in rows:
            r = [_safe(v) for v in r]
            ws.append(r)
            for col in link_cols:
                val = r[col - 1]
                if isinstance(val, str) and (val.startswith("http") or val.startswith("tg://")):
                    cell = ws.cell(row=ws.max_row, column=col)
                    cell.hyperlink, cell.font = val, link_font
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
        ws.freeze_panes = "A2"
        if rows:
            ws.auto_filter.ref = ws.dimensions

    # 1. Xulosa
    total_users = len(users)
    paying = len(paid_by_user)
    ok_jobs = sum(1 for j in jobs if j.status == "completed")
    summary = [
        ["Foydalanuvchilar", total_users],
        ["To'lagan foydalanuvchilar", paying],
        ["To'lovlar soni", len(pays)],
        ["Tushum, so'm", sum(sum(v) for v in paid_by_user.values())],
        ["Barcha so'rovlar (tarjima urinishlari)", len(jobs)],
        ["Muvaffaqiyatli tarjimalar", ok_jobs],
        ["Xato bilan tugaganlar", sum(1 for j in jobs if j.status == "failed")],
        ["Noyob YouTube videolar", len(vids)],
        ["Fayl yuklab tarjima qilinganlar", sum(1 for j in jobs if video_key(j.youtube_url)[0] == "fayl")],
        ["Tarjima qilingan daqiqalar", round(sum(float(j.video_duration or 0) for j in jobs if j.status == "completed") / 60)],
        ["3 savolga javob berganlar", sum(1 for u in users.values() if u.quiz_at)],
        ["Maqsad bo'yicha", _counts([_label(GOALS, u.quiz_goal) for u in users.values()])],
        ["Hajm bo'yicha (oyiga)", _counts([VOLUMES.get(u.quiz_volume or "", "") for u in users.values()])],
        ["Mavzu bo'yicha", _counts([_label(TOPICS, u.quiz_topic) for u in users.values()])],
        ["Qo'ng'iroq so'raganlar", sum(1 for u in users.values() if u.call_requested_at)],
        ["Manba bo'yicha (ro'yxatdan o'tganlar)", _counts([_src(u) for u in users.values()])],
        ["Manba bo'yicha (to'laganlar)", _counts([_src(users[uid]) for uid in paid_by_user if uid in users])],
        ["Yuborilgan havolalar (jami)", len(links)],
        ["  shundan tayyor bo'lgan", link_stats.get("completed", 0) + link_stats.get("cached", 0)],
        ["  shundan xato bilan tugagan", link_stats.get("failed", 0)],
        ["  shundan tashlab ketilgan (ovoz tanlanmadi)", link_stats.get("received", 0)],
        ["  shundan limit yoki band sababli boshlanmagan", link_stats.get("limit", 0) + link_stats.get("busy", 0)],
        ["  hozir jarayonda yoki kutilmoqda", link_stats.get("started", 0) + link_stats.get("waiting", 0)],
        ["Hisobot vaqti (Toshkent)", _fmt(utcnow())],
    ]
    ws = wb.active
    ws.title = "Xulosa"
    sheet(ws, ["Ko'rsatkich", "Qiymat"], summary, [40, 60])

    # 2. Videolar
    vrows = []
    for key, v in sorted(vids.items(), key=lambda kv: (-max(kv[1]["n"], kv[1].get("sent", 0)), -len(kv[1]["users"]))):
        vrows.append([v["link"], v["title"], round(v["dur"] / 60, 1), v.get("sent", 0), v.get("abandoned", 0), v.get("blocked", 0),
                      v["n"], len(v["users"]), v["ok"], v["fail"],
                      v["male"], v["female"], _fmt(v["first"]), _fmt(v["last"]),
                      _counts(v["plans"]), _counts(v["goals"]), _counts(v["topics"])])
    sheet(wb.create_sheet("Videolar"),
          ["YouTube havola", "Nomi", "Davomiylik, daq", "Havola yuborilgan", "Tashlab ketilgan", "Limit/band",
           "Tarjima boshlangan", "Noyob foydalanuvchilar", "Muvaffaqiyatli", "Xato", "Erkak ovoz", "Ayol ovoz",
           "Birinchi marta", "Oxirgi marta", "Kimlar: to'lagan/bepul", "Kimlar: maqsad", "Kimlar: mavzu"],
          vrows, [32, 44, 10, 10, 10, 9, 10, 10, 10, 8, 8, 8, 16, 16, 20, 30, 30], link_cols=(1,))

    # Havolalar: har bir yuborilgan havola (bot, kanal tugmasi, sayt, fayl) va uning taqdiri
    sheet(wb.create_sheet("Havolalar"),
          ["Vaqt (Toshkent)", "Ism", "Username", "Yozish havolasi", "Telegram ID", "Havola", "Video nomi", "Manba",
           "Natija", "Daqiqa", "Tarif"],
          link_rows, [16, 22, 16, 28, 14, 32, 40, 8, 40, 8, 9], link_cols=(4, 6))

    # 3. So'rovlar (har bir urinish: kim, qachon, nima)
    jrows = []
    for j in jobs:
        u = users.get(j.user_id)
        key, link = video_key(j.youtube_url)
        jrows.append([_fmt(j.created_at), u.full_name if u else "", uname(u), ulink(u), u.telegram_id if u else "",
                      (u.plan or "free") if u else "", link or "fayl", j.video_title or "", round(float(j.video_duration or 0) / 60, 1),
                      "erkak" if (j.voice_gender or "male") == "male" else "ayol", j.status or "",
                      (j.error or "")[:120], _label(GOALS, u.quiz_goal) if u else "", _label(TOPICS, u.quiz_topic) if u else ""])
    sheet(wb.create_sheet("So'rovlar"),
          ["Vaqt (Toshkent)", "Ism", "Username", "Yozish havolasi", "Telegram ID", "Tarif", "YouTube havola", "Video nomi",
           "Daqiqa", "Ovoz", "Holat", "Xato", "Maqsad", "Mavzu"],
          jrows, [16, 22, 16, 28, 14, 9, 30, 40, 8, 7, 10, 30, 16, 18], link_cols=(4, 7))

    # 4. Foydalanuvchilar: har bir odamning butun tarixi bitta qatorda
    per_user: Dict[int, List[DubJob]] = {}
    for j in jobs:
        if j.user_id:
            per_user.setdefault(j.user_id, []).append(j)
    pays_by_user: Dict[int, list] = {}
    for p in all_pays:
        pays_by_user.setdefault(p.user_id, []).append(p)
    links_by_user: Dict[int, list] = {}
    for ev in reversed(links):
        links_by_user.setdefault(ev.user_id, []).append(ev)
    acts_by_tg: Dict[int, list] = {}
    for act in reversed(actions):
        acts_by_tg.setdefault(act.telegram_id, []).append(act)
    invited: Dict[int, int] = {}
    for u in users.values():
        if u.referred_by:
            invited[u.referred_by] = invited.get(u.referred_by, 0) + 1

    urows = []
    for u in sorted(users.values(), key=lambda x: x.created_at or datetime.datetime.min, reverse=True):
        uj = per_user.get(u.id, [])
        ok = [j for j in uj if j.status == "completed"]
        ref = users.get(u.referred_by) if u.referred_by else None
        ps = pays_by_user.get(u.id, [])
        paid = [p for p in ps if p.status == "paid"]
        ul = links_by_user.get(u.id, [])
        acts = acts_by_tg.get(u.telegram_id, [])
        partner = partners.get(u.telegram_id)
        history = []
        for ev in ul:
            job = job_by_id.get(ev.job_id) if ev.job_id else None
            history.append(f"{_fmt(ev.created_at)} | {ev.url} | {link_outcome(ev, job, now)[1]}")
        steps = [f"{_fmt(x.created_at)} {x.kind}: {x.detail}" for x in acts]
        seen = [t for t in [u.created_at] + [x.created_at for x in acts] + [ev.created_at for ev in ul]
                + [j.created_at for j in uj] if t]
        urows.append([
            u.id, u.full_name, uname(u), ulink(u), u.telegram_id or "", _fmt(u.created_at), _src(u),
            _fmt(max(seen, default=None)),
            _fmt(u.quiz_asked_at), _label(GOALS, u.quiz_goal), VOLUMES.get(u.quiz_volume or "", ""),
            _label(TOPICS, u.quiz_topic), _fmt(u.quiz_at),
            _fmt(ps[0].created_at) if ps else "", _fmt(min((p.paid_at for p in paid if p.paid_at), default=None)),
            len(ps), len(paid), sum(int(p.amount or 0) for p in paid),
            "\n".join(f"{_fmt(p.created_at)} | {p.plan} | {p.amount} | {p.status}" for p in ps),
            u.plan or "free", _fmt(u.plan_expires_at),
            _fmt(partner.created_at) if partner else "", _fmt(u.call_requested_at),
            (ref.full_name if ref else ""), invited.get(u.id, 0),
            len(ul), len(uj), len(ok), sum(1 for j in uj if j.status == "failed"),
            sum(1 for ev in ul if ev.status == "limit"),
            round(sum(float(j.video_duration or 0) for j in ok) / 60),
            "\n".join(history[-200:]), sum(1 for x in acts if x.kind == "tugma"),
            sum(1 for x in acts if x.kind == "xabar"), "\n".join(steps[-300:]),
        ])
    sheet(wb.create_sheet("Foydalanuvchilar"),
          ["ID", "Ism", "Username", "Yozish havolasi", "Telegram ID", "Birinchi kirgan", "Manba", "Oxirgi faollik",
           "3 savol taklif qilingan", "1-savol: maqsad", "2-savol: hajm (oyiga)", "3-savol: mavzu", "Savollarga javob bergan vaqt",
           "To'lovni boshlagan", "Birinchi to'lov tasdiqlangan", "To'lov urinishlari", "Tasdiqlangan to'lovlar", "To'lagan, so'm",
           "To'lovlar tarixi", "Tarif", "Tarif tugashi", "Hamkorlikka yozilgan", "Qo'ng'iroq so'ragan",
           "Kim taklif qilgan", "Nechta odam olib kelgan", "Yuborgan havolalari", "Tarjima boshlangan", "Muvaffaqiyatli",
           "Xato", "Limitga urilgan", "Daqiqa", "So'rovlar tarixi", "Tugma bosgan", "Xabar yozgan", "Harakatlar tarixi"],
          urows, [6, 22, 16, 28, 14, 16, 12, 16, 16, 24, 14, 20, 16, 16, 16, 10, 10, 11, 40, 9, 16, 16, 16, 20, 10,
                  10, 10, 10, 8, 10, 8, 70, 9, 9, 50], link_cols=(4,))

    # Har bir xabar va tugma bosilishi, alohida qatorda (eng yangisi tepada)
    by_tg = {u.telegram_id: u for u in users.values() if u.telegram_id}
    sheet(wb.create_sheet("Harakatlar"), ["Vaqt (Toshkent)", "Ism", "Username", "Telegram ID", "Turi", "Nima qildi"],
          [[_fmt(x.created_at), by_tg[x.telegram_id].full_name if x.telegram_id in by_tg else "",
            uname(by_tg.get(x.telegram_id)), x.telegram_id, x.kind, x.detail] for x in actions],
          [16, 22, 16, 14, 8, 70])

    # Izohlar (anonim bo'lsa kimligi yo'q), eng yangisi tepada
    async with get_db_context() as db:
        notes = (await db.execute(select(Feedback).order_by(Feedback.id.desc()))).scalars().all()
    states = {"yangi": "Yangi", "korildi": "Ko'rildi", "hal": "Hal qilindi"}
    sheet(wb.create_sheet("Izohlar"),
          ["№", "Vaqt (Toshkent)", "Turi", "Ism", "Username", "Telegram ID", "Izoh", "Belgilanganmi", "Holat",
           "Kim belgiladi", "Belgilangan vaqt", "Bonus video"],
          [[n.id, _fmt(n.created_at), "anonim" if n.anonymous else "ismli", n.full_name or "",
            f"@{n.username}" if n.username else "", n.telegram_id or "", n.text,
            "ha" if n.marked_at else "yo'q", states.get(n.status, n.status), n.marked_by or "",
            _fmt(n.marked_at) if n.marked_at else "", n.bonus or 0] for n in notes],
          [6, 16, 9, 22, 16, 14, 70, 13, 12, 20, 16, 9])

    # 5. Tavsiyalar ochilishi
    rrows = [[r.title, f"https://youtu.be/{r.video_key}" if r.video_key else "", round(float(r.duration or 0) / 60, 1),
              int(rec_opens.get(r.id, 0)), "faol" if r.active else "o'chirilgan", _fmt(r.created_at, False)]
             for r in sorted(recs, key=lambda r: -int(rec_opens.get(r.id, 0)))]
    sheet(wb.create_sheet("Tavsiyalar"), ["Nomi", "YouTube havola", "Daqiqa", "Ochilgan", "Holat", "Qo'shilgan"],
          rrows, [44, 30, 8, 9, 11, 12], link_cols=(2,))

    path = str(Path(TEMP_DIR) / f"tilmochbek_feed_{utcnow() + TZ:%Y-%m-%d_%H-%M}.xlsx")
    wb.save(path)
    return path, {"users": total_users, "paying": paying, "jobs": len(jobs), "ok": ok_jobs, "videos": len(vids)}


BONUS_MAX = 20


async def handle_bonus_admin(message: types.Message):
    """Admin: /bonus <telegram_id yoki @username> [soni] [sabab] - bepul video qo'shadi (stories, tanlov va h.k.)."""
    tb = _tb()
    if not await tb.is_admin_user(message.bot, message.from_user.id):
        return
    args = (message.text or "").split()[1:]
    if not args:
        await message.answer("Foydalanish: /bonus <telegram_id yoki @username> [soni=1] [sabab]\n"
                             "Masalan: /bonus @ali 1 stories")
        return
    who = args[0].lstrip("@")
    n = int(args[1]) if len(args) > 1 and args[1].isdigit() else 1
    n = max(1, min(BONUS_MAX, n))
    reason = " ".join(args[2:] if len(args) > 1 and args[1].isdigit() else args[1:]).strip().lower()
    async with get_db_context() as db:
        q = select(User).where(User.telegram_id == int(who)) if who.isdigit() else \
            select(User).where(func.lower(User.telegram_username) == who.lower())
        user = (await db.execute(q)).scalars().first()
        if not user:
            await message.answer("Foydalanuvchi topilmadi (u avval botda /start bosishi kerak).")
            return
        user.bonus_videos = (user.bonus_videos or 0) + n
        await db.commit()
        tg_id, name, total = user.telegram_id, user.full_name, user.bonus_videos
    await message.answer(f"✅ {name}: +{n} video qo'shildi (bonus jami: {total}).")
    if tg_id:
        why = ("Stories'da bizni belgilaganingiz uchun rahmat!" if reason.startswith("stor")
               else "Sizga sovg'a!")
        try:
            await message.bot.send_message(tg_id, f"🎁 {why} Hisobingizga <b>+{n} ta bepul video</b> qo'shildi.\n"
                                                  "YouTube havolani yuboring, darrov boshlaymiz.", parse_mode="HTML")
        except Exception as e:
            logger.info(f"bonus xabari yuborilmadi: {e}")


async def handle_feed_admin(message: types.Message):
    """Admin: /feed - barcha so'ralgan videolar, kim va qachon, necha marta, qanday foydalanuvchilar (Excel)."""
    tb = _tb()
    if not await tb.is_admin_user(message.bot, message.from_user.id):
        return
    path, s = await build_feed_xlsx()
    try:
        await message.answer_document(
            FSInputFile(path),
            caption=(f"📊 Tilmochbek hisobot\nFoydalanuvchilar: {s['users']} (to'lagan: {s['paying']})\n"
                     f"So'rovlar: {s['jobs']} (muvaffaqiyatli: {s['ok']})\nNoyob videolar: {s['videos']}\n\n"
                     "Varaqlar: Xulosa · Videolar · Havolalar · So'rovlar · Foydalanuvchilar · Harakatlar · Izohlar · Tavsiyalar"))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def register(d):
    from aiogram import F
    from aiogram.filters import Command
    d.message.register(handle_top10_command, Command("top", "top10"))
    d.message.register(handle_feed_admin, Command("feed"))
    d.message.register(handle_bonus_admin, Command("bonus"))
    d.callback_query.register(handle_top10_callback, F.data == "top10")
    d.callback_query.register(handle_top_item, F.data.startswith("top:"))
    d.callback_query.register(handle_quiz, F.data.startswith("q:"))
