#!/usr/bin/env python3
"""Bitta buyruq: havola -> kontent paketi + dublyaj -> (so'rab) Telegram kanalga yuborish."""
import sys, json, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import kontent_paketi as kp  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    url = args[0] if args else input("YouTube havolasini qo'ying va Enter bosing: ").strip()
    if not url:
        return
    dub = "--dublyajsiz" not in sys.argv
    pack = kp.build_pack(url, dub=dub)
    meta = json.loads((Path(pack) / "meta.json").read_text(encoding="utf-8"))["meta"]
    vid = meta["video_id"]
    print(f"\nPaket tayyor: {pack}")
    ans = input("Kanalga yuboramizmi?  [Enter = yo'q, s = avval sinov (faqat o'zimga), h = ha, kanalga]: ").strip().lower()
    if ans not in ("s", "h"):
        print("Yuborilmadi. Keyinroq: kanalga_yubor.bat")
        return
    cmd = [sys.executable, str(HERE / "kanalga.py"), vid] + (["--sinov"] if ans == "s" else [])
    subprocess.call(cmd)
    if ans == "s":
        if input("Sinov yoqdimi? Endi kanalga yuboramizmi? (h = ha, Enter = yo'q): ").strip().lower() in ("h", "ha", "y"):
            subprocess.call([sys.executable, str(HERE / "kanalga.py"), vid])


if __name__ == "__main__":
    main()
