REEL SSENARIY QOIDALARI: kontent/REEL_QOIDALARI.md (hook -> kuchaytirish -> asosiy -> qayta hook -> qiymat -> CTA)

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

REELS AVTOMATIK (dublyaj qilingan videodan lavha kesib):  reels_avto.bat
   Paketlar ro'yxati chiqadi, raqamini yozasiz (Enter = 1). Har paketdan 3 ta reel (--soni 2 bilan kamaytirsa bo'ladi).
   1) Dublyaj papkada bo'lmasa, avval dublyaj qilinadi va paket papkasida SAQLANADI (dublyaj.mp4): qayta qilinmaydi.
   2) LLM videoning eng kuchli 15-38 soniyalik joylarini tanlaydi va hook matnini yozadi.
   3) Lavha kesiladi, o'zbekcha subtitr yoziladi, brend shablonida 1080x1920 reel yig'iladi,
      oxiriga 3.5 soniyalik «Butun darsni o'zbekcha eshit. Telegram kanalimizda @nom» kadri qo'shiladi.
   Natija:  <paket papkasi>\reels\reel_1.mp4 + reel_1.md (ssenariy, ovoz matni, Instagram izohi, kredit).
   Telegram kanal nomi birinchi marta so'raladi (kontent\sozlama.json). Almashtirish: .env ga TG_KANAL=@nom.
   Videoning tagida «Manba: kanal · YouTube» yozuvi chiqadi: o'chirmang. Muallif e'tiroz bildirsa reelni olib tashlang.

REELS MONTAJ («Asl video / O'zbekcha» uslubi)
- Ssenariy: Kutubxona\<paket>\reels\*.json (sahna matni, YouTube vaqtlari, vizual turi).
- reels_montaj.bat: hamma ssenariyni reelga aylantiradi (YouTube videoni yuklaydi, ElevenLabs ovozi, subtitr, obuna kadri).
- Natija: Desktop\outputs\Tilmochbek\reelslar\<nom>.mp4
- Krem mavzu: reels_montaj.bat --tema light   (standart: qorong'i premium)
- Ovoz keshlanadi: qayta ishga tushirsangiz ElevenLabs krediti ketmaydi.
