KONTENT PAKETI (har video uchun PDF + reel ssenariy + Telegram post + jadval qatori)

Bitta video:   kontent_paketi.bat   (oyna so'raydi: havolani qo'ying)
Ko'p video:    havolalar.txt ga har qatorga bitta YouTube havolasi yozing, so'ng:
               kontent_paketi.bat --list havolalar.txt
Yuklab bo'lmasa: matnni fayl qilib: kontent_paketi.bat --transcript matn.txt --url "https://youtu.be/XXXX"

Natija papkasi: Desktop\outputs\Tilmochbek\Kutubxona\<video_id>\
   xulosa.pdf, reel_ssenariy.md, tg_post.md, transkript.txt, meta.json
Boshqaruv jadvali: Desktop\outputs\Tilmochbek\Kutubxona\jadval.csv  (Excel yoki Google Sheets'ga tashlang)

KANALGA BIR TUGMADA:  kanalga_yubor.bat   (paketlar ro'yxati chiqadi, raqamini yozasiz; vergul bilan bir nechta)
   Paket papkalari videoning o'z nomi bilan saqlanadi. Yuborilganlari [yuborilgan ...] deb belgilanadi.
   cover_post.png + post matni + "Butun darsni o'zbekcha eshit" tugmasi, ostiga reply qilib xulosa.pdf.
   Avval:  kanalga_yubor.bat --sinov  (faqat o'zingizga yuboradi, kanalga emas).
   .env ga:  POST_CHANNEL_ID=@kanal_nomi  (yoki -100...)  va botni o'sha kanalga admin qiling.

TAVSIYA VIDEO (kanaldagi «Butun darsni o'zbekcha eshit» tugmasi)
   kontent_paketi.bat video havolasini olgach, videoni O'ZINGIZNING kompyuteringizda o'zbekchaga dublyaj qiladi
   (1-3 daqiqa), omborga yuklaydi va tasodifiy ID beradi. Shu ID tugma havolasiga (t.me/bot?start=t_<ID>) yoziladi.
   Odam tugmani bossa: bot "▶️ Videoni ko'rish" tugmasi bilan javob beradi -> sayt sahifasida ko'radi/yuklab oladi.
   Faqat tugmani bosganlarning «Tavsiyalar» (/tavsiya) va saytdagi tarixiga tushadi. Video omborda ABADIY turadi.
   Dublyajsiz faqat paket kerak bo'lsa:  kontent_paketi.bat <havola> --dublyajsiz
   Paket bor, lekin dublyaj yo'q bo'lsa:  kanalga_yubor.bat o'zi dublyaj qiladi (yoki: python kontent\dublyaj.py <havola>).
   Qayta dublyaj:  python kontent\dublyaj.py <havola> --qayta     Ovoz:  --ovoz female
   Kerak: .env da ADMIN_KEY (Railway'dagi bilan bir xil), GROQ_API_KEY, GEMINI_API_KEY.
   Server manzili: Railway (tilmochbek-production.up.railway.app); o'zgartirish uchun .env ga TAVSIYA_SERVER=https://...
   Ombor (Railway Bucket) faqat Railway'ga ulanadi; kompyuterda ombor kaliti kerak emas.
   Tavsiyani yashirish:  POST /api/admin/recommend/<ID>/active?on=0  (X-Admin-Key bilan).
