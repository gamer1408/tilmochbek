TILMOCHBEK REELS YASAGICH
=========================
1) Kesilgan (dublyaj qilingan) videongizni reels_yasash.bat ustiga SUDRAB TASHLANG
   (yoki bat'ni ikki marta bosib, videoni oynaga tashlang).
2) Savollarga javob bering (Enter = standart matn).
3) Video yonida  *_reels.mp4  paydo bo'ladi (1080x1920, 60 soniyagacha).

Terminaldan to'liq:
  python reels\reels_yasash.py "video.mp4" --h1 "Eng yaxshi darslar" --h2 "inglizcha." --sub "Siz esa tushunmayapsizmi?" --note "Izoh" --cta "Izohga DARS deb yozing" --num 01
Video tepada, matn pastda bo'lishi uchun:  --video-top
Uzunlikni cheklash:  --max 45

Talab: Python, ffmpeg (loyiha ichidagi bilan bir xil). Pillow birinchi ishga tushirishda o'zi o'rnatiladi.
Logo fayllari: reels\logo\  (belgi, yozuv bilan, qorong'i fon, avatar 1080)

1-REELS (to'liq):
  reel01_yigish.bat  ustiga dublyaj qilingan 10-20 soniyalik dars parchasini sudrab tashlang.
  Natija: *_REEL01.mp4  (animatsion boshi 29 s + sizning parcha + CTA 8 s = ~50 s).
  Parcha izohini o'zgartirish:  python reels\reel01_yigish.py "parcha.mp4" --manba "Manba: ... Litsenziya: CC BY"
