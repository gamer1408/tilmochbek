# -*- coding: utf-8 -*-
"""Tayyor kontent paketini Telegram kanalga BIR TUGMADA joylaydi:
   rasm (cover_post.png) + post matni + «Butun darsni o'zbekcha eshit» tugmasi, ostiga reply qilib xulosa.pdf.

Ishlatish:   kanalga_yubor.bat            (eng oxirgi paket)
             kanalga_yubor.bat <video_id>  (aniq paket)
             kanalga_yubor.bat --sinov     (kanalga EMAS, faqat o'zingizga: ko'rib chiqish uchun)

Sozlama (.env):  TELEGRAM_BOT_TOKEN (bor), POST_CHANNEL_ID  (@kanal_nomi yoki -100...; bot kanalda admin bo'lishi kerak).
POST_CHANNEL_ID bo'lmasa yoki --sinov: post ADMIN_TELEGRAM_IDS dagi birinchi odamning botdagi chatiga yuboriladi
(keyin uni kanalga forward qilsangiz ham tugma saqlanadi)."""
import os
import sys
import json
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except Exception:
    pass

import requests
from kontent_paketi import OUT_ROOT, bot_link, tg_caption, plain, BUTTON_TEXT

API = "https://api.telegram.org/bot{token}/{method}"


def call(token, method, data=None, files=None):
    r = requests.post(API.format(token=token, method=method), data=data or {}, files=files, timeout=90)
    try:
        j = r.json()
    except Exception:
        raise RuntimeError(f"Telegram javobi tushunarsiz: HTTP {r.status_code}")
    if not j.get("ok"):
        raise RuntimeError(j.get("description", "noma'lum xato"))
    return j["result"]


def latest_pack() -> Path:
    packs = [p for p in OUT_ROOT.iterdir() if p.is_dir() and (p / "meta.json").exists()]
    if not packs:
        raise SystemExit(f"Paket topilmadi: {OUT_ROOT}. Avval kontent_paketi.bat ni ishlating.")
    return max(packs, key=lambda p: (p / "meta.json").stat().st_mtime)


def send_pack(pack: Path, token: str, chat) -> dict:
    j = json.loads((pack / "meta.json").read_text(encoding="utf-8"))
    meta, data = j["meta"], j["kontent"]
    caption = tg_caption(data, meta)
    kb = json.dumps({"inline_keyboard": [[{"text": BUTTON_TEXT, "url": bot_link(meta["video_id"], "kanal")}]]})
    cover = pack / "cover_post.png"
    if cover.exists():
        with open(cover, "rb") as f:
            msg = call(token, "sendPhoto", {"chat_id": chat, "caption": caption, "reply_markup": kb}, {"photo": f})
    else:
        msg = call(token, "sendMessage", {"chat_id": chat, "text": caption, "reply_markup": kb,
                                           "disable_web_page_preview": "true"})
    pdf = pack / "xulosa.pdf"
    if pdf.exists():
        with open(pdf, "rb") as f:
            call(token, "sendDocument", {"chat_id": chat, "reply_to_message_id": msg["message_id"],
                                          "caption": plain(data.get("pdf_reply", ""))[:1000]}, {"document": f})
    return msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video_id", nargs="?")
    ap.add_argument("--sinov", action="store_true", help="kanalga emas, faqat o'zingizga yuboradi")
    a = ap.parse_args()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(".env da TELEGRAM_BOT_TOKEN yo'q.")
    pack = (OUT_ROOT / a.video_id) if a.video_id else latest_pack()
    if not (pack / "meta.json").exists():
        raise SystemExit(f"Paket topilmadi: {pack}")
    admins = [x for x in os.getenv("ADMIN_TELEGRAM_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()]
    channel = os.getenv("POST_CHANNEL_ID", "").strip()
    target = admins[0] if (a.sinov or not channel) and admins else channel
    if not target:
        raise SystemExit("POST_CHANNEL_ID ham, ADMIN_TELEGRAM_IDS ham yo'q (.env).")
    where = "sizning botdagi chatingizga (sinov)" if target in admins else f"kanalga {target}"
    print(f"Paket: {pack.name} -> {where}")
    try:
        send_pack(pack, token, target)
    except RuntimeError as e:
        msg = str(e)
        hint = ""
        if "chat not found" in msg or "not enough rights" in msg or "Forbidden" in msg:
            hint = "\nBotni kanalga ADMIN qiling (xabar yuborish huquqi bilan) yoki avval botga /start bosing."
        raise SystemExit(f"Yuborilmadi: {msg}{hint}")
    print("Tayyor. Telegramni oching.")


if __name__ == "__main__":
    main()
