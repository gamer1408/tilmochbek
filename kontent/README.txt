KONTENT PAKETI (har video uchun PDF + reel ssenariy + Telegram post + jadval qatori)

Bitta video:   kontent_paketi.bat   (oyna so'raydi: havolani qo'ying)
Ko'p video:    havolalar.txt ga har qatorga bitta YouTube havolasi yozing, so'ng:
               kontent_paketi.bat --list havolalar.txt
Yuklab bo'lmasa: matnni fayl qilib: kontent_paketi.bat --transcript matn.txt --url "https://youtu.be/XXXX"

Natija papkasi: Desktop\outputs\Tilmochbek\Kutubxona\<video_id>\
   xulosa.pdf, reel_ssenariy.md, tg_post.md, transkript.txt, meta.json
Boshqaruv jadvali: Desktop\outputs\Tilmochbek\Kutubxona\jadval.csv  (Excel yoki Google Sheets'ga tashlang)

KANALGA BIR TUGMADA:  kanalga_yubor.bat   (eng oxirgi paket)   yoki   kanalga_yubor.bat <video_id>
   cover_post.png + post matni + "Butun darsni o'zbekcha eshit" tugmasi, ostiga reply qilib xulosa.pdf.
   Avval:  kanalga_yubor.bat --sinov  (faqat o'zingizga yuboradi, kanalga emas).
   .env ga:  POST_CHANNEL_ID=@kanal_nomi  (yoki -100...)  va botni o'sha kanalga admin qiling.

BONUS DARS QO'SHISH (admin; kanal admini ham bo'ladi):
   1) Eng oson: botda videoni dublyaj qiling, ostida "Bonus darsga qo'shish" tugmasi chiqadi, litsenziyani tanlang.
   2) Tayyor video bor bo'lsa: uni botga yuboring (video yoki fayl), izohiga:  /libadd <youtube_havola>
      (litsenziyani bot tugmalar bilan so'raydi; sarlavha va muallif YouTube'dan o'zi olinadi)
   3) Ro'yxat va ochish/yopish:  /lib      Litsenziya qo'lda:  /libset <id> <own|cc|permission|private>
   Foydalanuvchilar: "Bonus" tugmasi yoki /top; olgan darslari: Videolarim > Bonus darslarim.
   Bonus darslar tarjima limitidan ayirilmaydi.
