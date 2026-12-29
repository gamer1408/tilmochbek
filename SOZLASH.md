# Yangi imkoniyatlarni yoqish

## 1. Ombor guruhi
1. Yopiq Telegram guruh oching va botni admin qiling.
2. Kodni joylagandan keyin guruhda `/chatid` yozing.
3. Railway → Variables: `STORE_CHAT_ID` = chiqqan raqam (minus belgisi bilan), keyin qayta deploy.
   Har bir videoga `TB-000001` ko'rinishida ID beriladi va guruhdagi captionga yoziladi.
4. Video qo'shish: guruhga videoni YouTube havolasi yozilgan caption bilan tashlang.
   Ayol ovozi bo'lsa `ayol` so'zini qo'shing. Boshqa qator video nomi bo'ladi.

## 2. Google Sheets jurnali
1. Yangi jadval → Kengaytmalar → Apps Script. `sheets/Code.gs` matnini qo'ying, `SECRET` ni o'zgartiring.
2. Deploy → New deployment → Web app. Execute as: Me. Who has access: Anyone.
3. Railway → Variables: `SHEETS_WEBHOOK_URL` = web app havolasi, `SHEETS_SECRET` = o'sha maxfiy so'z.

Sozlanmagan bo'lsa bot avvalgidek ishlayveradi.

## 3. Relay (noutbuk)
`relay/yuklovchi.py` yangilandi: noutbukda uni yopib qayta ishga tushiring.

## 4. 50 MB dan katta video
1. https://my.telegram.org → telefon raqamingiz bilan kiring → "API development tools" → ilova yarating.
2. Railway → Variables: `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` (bu ikkisini hech kimga bermang).
3. Ombor guruhi (1-band) ham sozlangan bo'lishi kerak.

## 5. Noutbuksiz yuklash (WARP, bepul, kafolatsiz)
1. Railway'da doimiy disk (Volume) `/app/storage` ga ulangan bo'lsin.
2. Variables: `WARP_ENABLE` = `1`. Buni yoqish Cloudflare WARP shartlariga rozilik bildiradi.
3. Deploy logida `WARP ishlayapti` yoki `WARP ulanmadi` yozuvini qidiring.
4. Ishlasa: noutbukda `yuklovchi.bat` ni yoping, 10 ta har xil video yuborib sinang.
   8 tasidan kami chiqsa, relayni qayta yoqing (hech narsani o'zgartirish shart emas).
