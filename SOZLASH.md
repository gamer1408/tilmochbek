# Yangi imkoniyatlarni yoqish

## 1. Ombor guruhi
1. Yopiq Telegram guruh oching va botni admin qiling.
2. Kodni joylagandan keyin guruhda `/chatid` yozing.
3. Railway → Variables: `STORE_CHAT_ID` = chiqqan raqam (minus belgisi bilan), keyin qayta deploy.
   Har bir videoga `TB-000001` ko'rinishida ID beriladi va guruhdagi captionga yoziladi.
4. Video qo'shish: guruhga videoni YouTube havolasi yozilgan caption bilan tashlang.
   Ayol ovozi bo'lsa `ayol` so'zini qo'shing. Boshqa qator video nomi bo'ladi.

## 2. Google Sheets va yashirin dashboard
1. https://sheets.new → Kengaytmalar → Apps Script. Ichini o'chirib, `sheets/Code.gs` matnini qo'ying, `SECRET` ni o'zingiz o'ylagan uzun so'zga almashtiring, saqlang.
2. Deploy → New deployment → Web app. Execute as: **Me**. Who has access: **Anyone**. Bu havola faqat bot yozishi uchun.
3. Railway → Variables: `SHEETS_WEBHOOK_URL` = shu havola, `SHEETS_SECRET` = o'sha so'z.
4. Yana Deploy → **New deployment** → Web app. Execute as: **Me**. Who has access: **Only myself**. Bu havola sizning dashboard saytingiz: telefon va noutbukda xatcho'p qilib qo'ying, hech kimga bermang.

Ma'lumot har 10 daqiqada yangilanadi. Sozlanmagan bo'lsa bot avvalgidek ishlayveradi.

## 3. Relay (noutbuk)
`relay/yuklovchi.py` yangilandi: noutbukda uni yopib qayta ishga tushiring.

## 4. 50 MB dan katta video
1. https://my.telegram.org → telefon raqamingiz bilan kiring → "API development tools" → ilova yarating.
2. Railway → Variables: `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` (bu ikkisini hech kimga bermang).
3. Ombor guruhi (1-band) ham sozlangan bo'lishi kerak.
