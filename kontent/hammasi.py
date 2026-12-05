#!/usr/bin/env python3
"""kontent.bat: havola -> paket + dublyaj -> tayyor post BOTDAN o'zingizga keladi.
Yoqsa botdagi «Kanalga yuborish» tugmasini bosasiz, yoqmasa «Yo'q»."""
import os, sys, json, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import kontent_paketi as kp  # noqa: E402
import kanalga  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    url = args[0] if args else input("YouTube havolasini qo'ying va Enter bosing: ").strip()
    if not url:
        return
    t0 = time.time()
    pack = Path(kp.build_pack(url, dub="--dublyajsiz" not in sys.argv))
    j = json.loads((pack / "meta.json").read_text(encoding="utf-8"))
    meta, data = j["meta"], j["kontent"]
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    admins = [x for x in os.getenv("ADMIN_TELEGRAM_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()]
    channel = os.getenv("POST_CHANNEL_ID", "").strip()
    print(f"\nPaket tayyor ({(time.time() - t0) / 60:.1f} daqiqa): {pack}")
    if not token or not admins or not channel:
        print("Botga yuborish uchun .env da TELEGRAM_BOT_TOKEN, ADMIN_TELEGRAM_IDS va POST_CHANNEL_ID bo'lishi kerak.")
        return
    if not meta.get("tavsiya_id"):
        print("DIQQAT: video dublyaj qilinmadi, tugma hozircha videoni darrov ochmaydi. Qayta urinish: kontent.bat <havola>")
    try:
        kanalga.send_preview(pack, meta, data, token, admins[0], channel, meta.get("tavsiya_id", ""))
    except RuntimeError as e:
        print("Botga yuborib bo'lmadi:", e)
        return
    print("\nTayyor! Telegramda botingizni oching: post kelgan. Yoqsa «✅ Kanalga yuborish» tugmasini bosing.")


if __name__ == "__main__":
    main()
