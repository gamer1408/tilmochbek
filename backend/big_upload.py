"""50 MB dan katta videoni bot nomidan MTProto orqali yuborish (2 GB gacha).
TELEGRAM_API_ID va TELEGRAM_API_HASH (my.telegram.org) berilmasa o'chiq turadi."""
import os
import json
import time
import shutil
import asyncio
import logging
import subprocess

from backend.config import TELEGRAM_BOT_TOKEN, STORAGE_DIR

logger = logging.getLogger("Tilmochbek-BigUpload")
LIMIT = 1950 * 1024 * 1024
_client = None
_lock = asyncio.Lock()


def enabled() -> bool:
    return os.getenv("TELEGRAM_API_ID", "").strip().isdigit() and bool(os.getenv("TELEGRAM_API_HASH", "").strip())


async def _get_client():
    global _client
    async with _lock:
        if _client is None or not _client.is_connected():
            from telethon import TelegramClient
            client = TelegramClient(str(STORAGE_DIR / "mtproto"), int(os.getenv("TELEGRAM_API_ID").strip()),
                                    os.getenv("TELEGRAM_API_HASH").strip(), receive_updates=False)
            await client.start(bot_token=TELEGRAM_BOT_TOKEN)
            _client = client
    return _client


def _size(path: str):
    try:
        out = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error", "-select_streams", "v:0",
                              "-show_entries", "stream=width,height", "-of", "json", path],
                             capture_output=True, text=True, timeout=30).stdout
        st = json.loads(out)["streams"][0]
        return int(st["width"]), int(st["height"])
    except Exception:
        return 1280, 720


async def send(bot, chat_id: int, path, duration: float, reply_markup=None) -> int:
    """Videoni izohsiz yuboradi, xabar ID sini qaytaradi."""
    from telethon.tl.types import InputPeerUser, DocumentAttributeVideo
    client = await _get_client()
    w, h = await asyncio.to_thread(_size, str(path))
    started = time.time()
    msg = await client.send_file(InputPeerUser(chat_id, 0), str(path), supports_streaming=True,
                                 attributes=[DocumentAttributeVideo(duration=int(duration or 0), w=w, h=h,
                                                                    supports_streaming=True)])
    logger.info(f"Telegramga yuklandi: {os.path.getsize(path) / 1048576:.0f} MB, {time.time() - started:.0f} s")
    if reply_markup:
        try:
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=msg.id, reply_markup=reply_markup)
        except Exception as e:
            logger.warning(f"tugma qo'shilmadi: {e}")
    return msg.id


async def bot_copy(bot, chat_id: int, message_id: int, store_id):
    """Ombor uchun Bot API file_id olish: xabar omborga forward qilinadi va darrov o'chiriladi."""
    if not store_id:
        return None
    try:
        fwd = await bot.forward_message(chat_id=store_id, from_chat_id=chat_id, message_id=message_id)
        await bot.delete_message(chat_id=store_id, message_id=fwd.message_id)
        return fwd
    except Exception as e:
        logger.warning(f"file_id olinmadi: {e}")
        return None
