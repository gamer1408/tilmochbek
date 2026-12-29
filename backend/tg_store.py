"""Telegram ombor: yopiq guruhdagi videolar file_id orqali qayta yuklamasdan yuboriladi.

STORE_CHAT_ID = yopiq guruh ID (bot unda admin). Admin videoni YouTube havolasi bilan tashlaydi
(caption: havola, xohlasa "ayol", qolgan matn = video nomi). Bot o'zi tayyorlaganlarini ham shu yerga qo'shadi."""
import os
import re
import logging
from typing import Optional

from aiogram import types, F, Dispatcher
from aiogram.filters import Command

from backend import library, sheets, yt
from backend.db import get_db_context

logger = logging.getLogger("Tilmochbek-Store")


def chat_id() -> Optional[int]:
    v = os.getenv("STORE_CHAT_ID", "").strip()
    return int(v) if v.lstrip("-").isdigit() else None


def code(item_id: int) -> str:
    """Videoning unikal ID si."""
    return f"TB-{item_id:06d}"


async def find(url: str, voice: str):
    async with get_db_context() as db:
        item = await library.get_item(db, url, voice)
    return item if item and item.tg_file_id else None


async def send(bot, chat: int, file_id: str, **kw):
    """Toza nusxa: izohsiz va "forward" yozuvisiz. Fayl sifatida tashlangan video hujjat bo'lib ketadi."""
    try:
        return await bot.send_video(chat_id=chat, video=file_id, supports_streaming=True, **kw)
    except Exception:
        return await bot.send_document(chat_id=chat, document=file_id, **kw)


async def save_dub(bot, user, url: str, voice: str, title: str, duration: float, sent) -> None:
    """Bot yuborgan tayyor videoga ID beradi, bazaga va (sozlangan bo'lsa) ombor guruhiga yozadi."""
    try:
        file_id = sent.video.file_id if sent and sent.video else None
        if not file_id or not yt.video_id(url):
            return
        url = yt.canonical_url(url)
        async with get_db_context() as db:
            item = await library.save_after_dub(db, user.id, url, voice, title, duration, file_id)
        sheets.log("video_saqlandi", user.telegram_id, user.full_name, f"{code(item.id)} {url} {voice} {file_id}")
        if chat_id():
            await bot.send_video(chat_id(), video=file_id,
                                 caption=f"ID: {code(item.id)}\n{url}\n{voice}\n"
                                         f"Buyurtmachi: {user.telegram_id or user.id}\n{(title or '')[:200]}")
    except Exception as e:  # ombor xatosi mijozga ta'sir qilmaydi
        logger.warning(f"Omborga saqlanmadi: {e}")


async def handle_store_upload(message: types.Message):
    from backend import telegram_bot as tb
    anonymous_admin = message.sender_chat and message.sender_chat.id == message.chat.id
    if not anonymous_admin and not (message.from_user and await tb.is_admin_user(message.bot, message.from_user.id)):
        return
    media = message.video or message.document
    text = message.caption or ""
    vid = yt.video_id(text)
    if not media or not vid:
        await message.reply("⚠️ Saqlanmadi: videoni captionida YouTube havolasi bilan qayta tashlang.")
        return
    voice = "female" if re.search(r"\b(ayol|female)\b", text, re.I) else "male"
    rest = [ln.strip() for ln in text.splitlines()
            if ln.strip() and "youtu" not in ln and ln.strip().lower() not in ("ayol", "erkak", "male", "female")]
    title = rest[0] if rest else (getattr(media, "file_name", None) or "Video").rsplit(".", 1)[0]
    duration = float(getattr(media, "duration", 0) or 0)
    url = yt.canonical_url(f"https://youtu.be/{vid}")
    async with get_db_context() as db:
        item = await library.register_admin_item(db, url, voice, title, duration, "private", None, media.file_id)
        item_id = item.id
    sheets.log("video_saqlandi", getattr(message.from_user, "id", None), "admin", f"{code(item_id)} {url} {voice} {media.file_id}")
    await message.reply(f"✅ Saqlandi. ID: {code(item_id)} · ovoz: {'ayol' if voice == 'female' else 'erkak'}")


async def handle_chat_id(message: types.Message):
    """/chatid: ombor guruhining ID sini bilib olish (faqat admin)."""
    from backend import telegram_bot as tb
    anonymous_admin = message.sender_chat and message.sender_chat.id == message.chat.id
    if anonymous_admin or (message.from_user and await tb.is_admin_user(message.bot, message.from_user.id)):
        await message.reply(f"Chat ID: <code>{message.chat.id}</code>", parse_mode="HTML")


async def _ignore(message: types.Message):
    """Ombor guruhidagi boshqa xabarlarga bot javob bermaydi."""


def register(d: Dispatcher):
    d.message.register(handle_chat_id, Command("chatid"))
    cid = chat_id()
    if cid:
        d.message.register(handle_store_upload, F.chat.id == cid, F.video | F.document)
        d.message.register(_ignore, F.chat.id == cid)
