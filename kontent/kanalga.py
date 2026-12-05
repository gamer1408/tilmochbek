# -*- coding: utf-8 -*-
"""Tayyor kontent paketini Telegram kanalga BIR TUGMADA joylaydi:
   rasm (cover_post.png) + post matni + «Butun darsni o'zbekcha eshit» tugmasi, ostiga reply qilib xulosa.pdf.

Ishlatish:   kanalga_yubor.bat              (paketlar ro'yxati chiqadi, raqamini yozasiz)
             kanalga_yubor.bat 2            (2-raqamli paket)
             kanalga_yubor.bat --sinov      (kanalga EMAS, faqat o'zingizga: ko'rib chiqish uchun)

Sozlama (.env):  TELEGRAM_BOT_TOKEN (bor), POST_CHANNEL_ID  (@kanal_nomi yoki -100...; bot kanalda admin bo'lishi kerak).
POST_CHANNEL_ID bo'lmasa yoki --sinov: post ADMIN_TELEGRAM_IDS dagi birinchi odamning botdagi chatiga yuboriladi
(keyin uni kanalga forward qilsangiz ham tugma saqlanadi)."""
import os
import sys
import json
import time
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
from kontent_paketi import OUT_ROOT, bot_link, tg_caption, plain, BUTTON_TEXT, build_tg_md
import dublyaj

API = "https://api.telegram.org/bot{token}/{method}"
SENT = ".yuborildi"


def call(token, method, data=None, files=None):
    try:
        r = requests.post(API.format(token=token, method=method), data=data or {}, files=files, timeout=90)
    except requests.RequestException:
        # xato matnida bot tokeni bo'ladi, shuning uchun uni chiqarmaymiz
        raise RuntimeError("Telegram'ga ulanib bo'lmadi (internet yoki VPN/DNS muammosi). Ulanishni tekshirib, qayta urining.") from None
    try:
        j = r.json()
    except Exception:
        raise RuntimeError(f"Telegram javobi tushunarsiz: HTTP {r.status_code}")
    if not j.get("ok"):
        raise RuntimeError(j.get("description", "noma'lum xato"))
    return j["result"]


def list_packs():
    """[(papka, meta, kontent)] yangisi birinchi. Faqat meta.json bor papkalar."""
    out = []
    if not OUT_ROOT.exists():
        return out
    for p in OUT_ROOT.iterdir():
        mj = p / "meta.json"
        if p.is_dir() and mj.exists():
            try:
                j = json.loads(mj.read_text(encoding="utf-8"))
                out.append((p, j["meta"], j["kontent"], mj.stat().st_mtime))
            except Exception:
                continue
    out.sort(key=lambda x: x[3], reverse=True)
    return [(p, m, k) for p, m, k, _ in out]


def show(packs):
    print("\nTayyor paketlar:\n")
    for i, (p, m, k) in enumerate(packs, 1):
        mark = ""
        if (p / SENT).exists():
            mark = "   [yuborilgan " + (p / SENT).read_text(encoding="utf-8").strip()[:16] + "]"
        print(f"  {i}. {k.get('sarlavha', p.name)}{mark}")
        print(f"     {p.name}")
    print()


def pick(packs, arg):
    """arg: raqam(lar) 'vergul bilan', video id yoki nom bo'lagi. Bo'sh = 1."""
    arg = (arg or "").strip()
    if not arg:
        return [packs[0]]
    chosen = []
    for part in [x.strip() for x in arg.split(",") if x.strip()]:
        if part.isdigit() and 1 <= int(part) <= len(packs):
            chosen.append(packs[int(part) - 1])
            continue
        low = part.lower()
        hit = next((x for x in packs if x[1].get("video_id") == part or low in x[0].name.lower()
                    or low in str(x[2].get("sarlavha", "")).lower()), None)
        if hit:
            chosen.append(hit)
        else:
            print(f"  '{part}' topilmadi, o'tkazib yuborildi.")
    return chosen


def resolve_rid(pack: Path, meta: dict, data: dict, sinov: bool) -> str:
    """Tugma uchun Tavsiya ID. Yo'q bo'lsa videoni shu zahoti dublyaj qilib omborga yuklaydi."""
    rid = meta.get("tavsiya_id") or ""
    if not rid:
        ex = dublyaj.find_existing(meta["video_id"])
        rid = ex["id"] if ex else ""
    if not rid and not sinov:
        print("  Bu video hali o'zbekchaga dublyaj qilinmagan. Hozir dublyaj qilaman (bir necha daqiqa)...")
        rid = dublyaj.ensure(meta.get("url") or f"https://youtu.be/{meta['video_id']}", meta["video_id"], meta, pack_dir=pack)
    if rid and rid != meta.get("tavsiya_id"):
        meta["tavsiya_id"] = rid
        (pack / "meta.json").write_text(json.dumps({"meta": meta, "kontent": data}, ensure_ascii=False, indent=2), encoding="utf-8")
        (pack / "tg_post.md").write_text(build_tg_md(data, meta), encoding="utf-8")
    return rid


def send_pack(pack: Path, meta: dict, data: dict, token: str, chat, rid: str = "") -> dict:
    send_pack.last_pdf_id = 0
    caption = tg_caption(data, meta)
    kb = json.dumps({"inline_keyboard": [[{"text": BUTTON_TEXT, "url": bot_link(meta["video_id"], "kanal", rid)}]]})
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
            dm = call(token, "sendDocument", {"chat_id": chat, "reply_to_message_id": msg["message_id"],
                                              "caption": plain(data.get("pdf_reply", ""))[:1000]}, {"document": f})
            send_pack.last_pdf_id = dm.get("message_id", 0)
    return msg


def send_preview(pack: Path, meta: dict, data: dict, token: str, admin_chat, channel: str, rid: str = "") -> None:
    """Postni AVVAL o'zingizga (botdan) yuboradi. Pastida tugma: «Kanalga yuborish» / «Yo'q».
    Tugma bosilsa Railway'dagi bot shu xabarlarni kanalga ko'chiradi (fayllar qayta yuklanmaydi)."""
    msg = send_pack(pack, meta, data, token, admin_chat, rid)
    pdf_id = 0
    # send_pack PDF ni reply qilib yuboradi; uning id sini topish uchun alohida qayd etamiz
    pdf_id = getattr(send_pack, "last_pdf_id", 0)
    cb = f"pub:{pdf_id}:{channel}"
    if len(cb.encode()) > 64:
        raise RuntimeError("POST_CHANNEL_ID juda uzun (tugma uchun 64 belgidan oshmasin).")
    kb = json.dumps({"inline_keyboard": [[{"text": "✅ Kanalga yuborish", "callback_data": cb},
                                          {"text": "❌ Yo'q", "callback_data": "pubx"}]]})
    call(token, "sendMessage", {"chat_id": admin_chat, "reply_to_message_id": msg["message_id"],
                                "text": f"Yuqoridagi post kanalga ({channel}) shunday chiqadi. Yoqdimi?", "reply_markup": kb})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tanlov", nargs="?", help="raqam, video id yoki nom bo'lagi")
    ap.add_argument("--sinov", action="store_true", help="kanalga emas, faqat o'zingizga yuboradi")
    a = ap.parse_args()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(".env da TELEGRAM_BOT_TOKEN yo'q.")
    packs = list_packs()
    if not packs:
        raise SystemExit(f"Paket topilmadi: {OUT_ROOT}. Avval kontent_paketi.bat ni ishlating.")
    if a.tanlov is None and sys.stdin.isatty():
        show(packs)
        chosen = pick(packs, input("Qaysi birini yuboramiz? (raqam, bir nechta bo'lsa vergul bilan; Enter = 1): "))
    else:
        chosen = pick(packs, a.tanlov)
    if not chosen:
        raise SystemExit("Hech narsa tanlanmadi.")

    admins = [x for x in os.getenv("ADMIN_TELEGRAM_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()]
    channel = os.getenv("POST_CHANNEL_ID", "").strip()
    target = admins[0] if (a.sinov or not channel) and admins else channel
    if not target:
        raise SystemExit("POST_CHANNEL_ID ham, ADMIN_TELEGRAM_IDS ham yo'q (.env).")
    where = "sizning botdagi chatingizga (sinov)" if target in admins else f"kanalga {target}"

    for pack, meta, data in chosen:
        print(f"\n> {data.get('sarlavha', pack.name)}  ->  {where}")
        rid = resolve_rid(pack, meta, data, a.sinov)
        if not rid:
            print("  DIQQAT: video dublyaj qilinmadi, tugma hozircha ishlamaydi (odam botda o'z limitidan dublyaj qiladi).")
            if sys.stdin.isatty() and not a.sinov:
                if input("  Baribir kanalga yuborilsinmi? (h/y): ").strip().lower() not in ("h", "ha", "y", "yes"):
                    print("  O'tkazib yuborildi.")
                    continue
        else:
            print(f"  Tayyor dublyaj bor (ID {rid}): tugma darrov videoni ochadi.")
        try:
            send_pack(pack, meta, data, token, target, rid)
        except RuntimeError as e:
            msg = str(e)
            hint = ""
            if "chat not found" in msg or "not enough rights" in msg or "Forbidden" in msg:
                hint = "\n  Botni kanalga ADMIN qiling (xabar yuborish huquqi bilan) yoki avval botga /start bosing."
            print(f"  Yuborilmadi: {msg}{hint}")
            continue
        if not a.sinov:
            (pack / SENT).write_text(time.strftime("%d.%m.%Y %H:%M"), encoding="utf-8")
        print("  Tayyor.")
    print("\nTelegramni oching.")


if __name__ == "__main__":
    main()
