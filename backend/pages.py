"""Server tomonda yig'iladigan sahifalar (sayt dizayni bilan bir xil qobiq): video ko'rish, 404, shartlar, maxfiylik, to'lov natijasi."""
import json
import html
from pathlib import Path
from typing import List, Dict, Any, Optional

from fastapi.responses import HTMLResponse

from backend.config import TELEGRAM_BOT_USERNAME

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
_SHELL: Optional[str] = None


def _shell() -> str:
    global _SHELL
    if _SHELL is None:
        _SHELL = (FRONTEND / "shell.html").read_text(encoding="utf-8")
    return _SHELL


def e(s: Any) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def render(title: str, main: str, status: int = 200, robots: str = "noindex,nofollow", script: str = "",
           top: Optional[str] = None) -> HTMLResponse:
    bot = TELEGRAM_BOT_USERNAME or "tilmoch_bek_bot"
    if top is None:
        top = (f'<a class="btn btn-sm" href="/">Yangi havola</a>'
               f'<a class="btn btn-primary btn-sm" href="https://t.me/{e(bot)}" target="_blank" rel="noopener">Botda ochish</a>')
    doc = (_shell().replace("{{TITLE}}", e(title)).replace("{{ROBOTS}}", robots).replace("{{TOPACTIONS}}", top)
           .replace("{{MAIN}}", main).replace("{{SCRIPT}}", script).replace("{{BOT}}", e(bot)))
    return HTMLResponse(doc, status_code=status, headers={"Cache-Control": "no-store"})


def _clock(sec: float) -> str:
    sec = max(0, int(sec or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def watch(title: str, src: str, dl: str, note: str, segments: List[Dict[str, Any]], tag: str,
          source_url: str = "", minutes: float = 0, srt: str = "") -> HTMLResponse:
    bot = TELEGRAM_BOT_USERNAME or "tilmoch_bek_bot"
    segs = [s for s in (segments or []) if (s.get("translated_text") or s.get("text"))]
    seg_html = "".join(
        f'<div class="seg" data-t="{float(s.get("start") or 0):.2f}"><time>{_clock(s.get("start"))}</time>'
        f'<p>{e(s.get("translated_text") or s.get("text"))}</p></div>' for s in segs)
    src_link = (f'<a class="xs faint" href="{e(source_url)}" target="_blank" rel="noopener">Asl manba: YouTube</a>'
                if source_url.startswith("http") else "")
    dur = f'<span class="tag">{max(1, round(minutes))} daqiqa</span>' if minutes else ""
    panel = (f'<aside class="tr-panel" aria-label="Tarjima matni"><div class="tr-head"><h2 class="sm" style="font-weight:700">Tarjima matni</h2>'
             f'<button id="trCopy" class="btn btn-sm" type="button">Nusxalash</button></div><div class="tr-body" id="tr">{seg_html}</div></aside>'
             if segs else "")
    main = f'''<div class="watch" style="{'' if segs else 'grid-template-columns:minmax(0,1fr);max-width:820px'}">
  <div>
    <div class="player"><video id="vid" controls playsinline preload="metadata" src="{e(src)}"></video></div>
    <div class="tags"><span class="tag">{e(tag)}</span>{dur}{src_link}</div>
    <h1>{e(title)}</h1>
    <div class="actions"><a class="btn btn-primary" href="{e(dl)}" download>Yuklab olish</a>
      {f'<a class="btn" href="{e(srt)}" download>Subtitr (.srt)</a>' if (srt and segs) else ''}
      <button class="btn" id="share" type="button">Havolani nusxalash</button></div>
    <p class="xs faint" style="margin-top:12px">{e(note)}</p>
    <div class="ctabox"><div><h2 class="h3">O'zingizning videongizni tarjima qilmoqchimisiz?</h2>
      <p class="sm muted">Birinchi darsingiz bepul. Parolsiz, Telegram orqali kirasiz.</p></div>
      <div class="actions" style="margin-top:0"><a class="btn" href="https://t.me/{e(bot)}" target="_blank" rel="noopener">Botda ochish</a>
      <a class="btn btn-primary" href="/">O'zingiz havola tashlang</a></div></div>
  </div>
  {panel}
</div>'''
    script = '''<script>
(function(){var v=document.getElementById("vid"),tr=document.getElementById("tr"),sh=document.getElementById("share");
function toast(m){var t=document.createElement("div");t.className="toast";t.setAttribute("role","status");t.textContent=m;document.body.appendChild(t);setTimeout(function(){t.remove()},3000)}
sh.onclick=function(){var u=location.href;if(navigator.share&&matchMedia("(pointer:coarse)").matches){navigator.share({title:document.title,url:u}).catch(function(){});return}
(navigator.clipboard?navigator.clipboard.writeText(u):Promise.reject()).then(function(){toast("Havola nusxalandi")},function(){toast(u)})};
if(!tr)return;var segs=[].slice.call(tr.querySelectorAll(".seg")),cur=null;
var cp=document.getElementById("trCopy");cp.onclick=function(){var t=segs.map(function(s){return s.querySelector("p").textContent}).join("\\n");
(navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).then(function(){toast("Tarjima matni nusxalandi")},function(){})};
segs.forEach(function(s){s.style.cursor="pointer";s.onclick=function(){v.currentTime=parseFloat(s.dataset.t)+0.01;v.play()}});
v.addEventListener("timeupdate",function(){var t=v.currentTime,n=null;for(var i=0;i<segs.length;i++){if(parseFloat(segs[i].dataset.t)<=t)n=segs[i];else break}
if(n!==cur){if(cur)cur.classList.remove("now");cur=n;if(n){n.classList.add("now");var top=n.offsetTop-tr.offsetTop-40;tr.scrollTo({top:top,behavior:"smooth"})}}});
})();</script>'''
    return render(f"{title} | Tilmochbek", main, script=script)


def message(status: int, kicker: str, title: str, text: str, actions: str, danger: bool = False) -> HTMLResponse:
    k = "danger-kicker" if danger else "kicker"
    main = (f'<div class="page"><div class="card" style="padding:32px"><p class="{k}">{e(kicker)}</p><h1>{e(title)}</h1>'
            f'<p class="muted">{text}</p><div class="actions">{actions}</div></div></div>')
    return render(f"{title} | Tilmochbek", main, status=status)


def gone() -> HTMLResponse:
    bot = TELEGRAM_BOT_USERNAME or "tilmoch_bek_bot"
    return message(410, "Video mavjud emas", "Video muddati o'tgan yoki o'chirilgan",
                   "Ko'rish havolasi eskirgan yoki video o'chirilgan. Asl YouTube havolasini qayta yuborsangiz, o'zbekcha tayyorlab beramiz.",
                   f'<a class="btn btn-primary" href="/">Yangi havola tashlash</a><a class="btn" href="https://t.me/{e(bot)}" target="_blank" rel="noopener">Botga o\'tish</a>',
                   danger=True)


def not_found() -> HTMLResponse:
    return message(404, "404 xatosi", "Sahifa topilmadi",
                   "Siz qidirayotgan manzil o'zgargan yoki mavjud emas. Bosh sahifaga qaytishingiz mumkin.",
                   '<a class="btn btn-primary" href="/">Bosh sahifa</a><a class="btn" href="/#top10">TOP-10 darslar</a>')


def payment_page(payment_id: str) -> HTMLResponse:
    main = f'''<div class="page"><div class="card" style="padding:32px" id="pay" data-id="{e(payment_id)}">
  <p class="kicker" id="pk">To'lov</p><h1 id="pt">To'lov tekshirilmoqda…</h1>
  <p class="muted" id="px">Click'dan javob kutilmoqda. Bu bir necha soniya oladi.</p>
  <div class="actions" id="pa"><a class="btn" href="/#tariflar">Tariflarga qaytish</a></div></div></div>'''
    script = '''<script>
(function(){var id=document.getElementById("pay").dataset.id,n=0,t=null;
function set(k,ti,tx,a,d){var pk=document.getElementById("pk");pk.textContent=k;pk.className=d?"danger-kicker":"kicker";
document.getElementById("pt").textContent=ti;document.getElementById("px").textContent=tx;document.getElementById("pa").innerHTML=a}
async function check(){n++;var h={};try{var j=localStorage.getItem("tilmochbek_jwt");if(j)h.Authorization="Bearer "+j}catch(e){}
try{var r=await fetch("/api/payments/"+encodeURIComponent(id)+"/status",{headers:h});var d=await r.json();
if(d.status==="paid"){set("Click natijasi","To'lov muvaffaqiyatli","Tarif faollashtirildi: "+(d.plan_name||"")+". Video limiti yangilandi.",'<a class="btn btn-primary" href="/">Dublyajni boshlash</a>');return}
if(d.status==="cancelled"||d.status==="rejected"){set("Click natijasi","To'lov bekor qilindi","Mablag' yechilmadi. Qayta urinib ko'rishingiz mumkin.",'<a class="btn btn-primary" href="/#tariflar">Qayta to\\'lash</a>',true);return}
}catch(e){}
if(n<20){t=setTimeout(check,3000)}else{set("To'lov","To'lov hali tasdiqlanmadi","Agar pul yechilgan bo'lsa, bir necha daqiqada tarif yoqiladi va botga xabar keladi.",'<a class="btn" href="/">Bosh sahifa</a>')}}
check();})();</script>'''
    return render("To'lov natijasi | Tilmochbek", main, script=script)


def terms() -> HTMLResponse:
    bot = TELEGRAM_BOT_USERNAME or "tilmoch_bek_bot"
    main = f'''<div class="page doc"><p class="kicker">Hujjat</p><h1>Foydalanish shartlari</h1>
<p>Tilmochbek xizmatidan (sayt va @{e(bot)} Telegram boti) foydalanish orqali siz quyidagi shartlarga rozilik bildirasiz.</p>
<h2>1. Xizmat</h2><p>Tilmochbek foydalanuvchi yuborgan YouTube havolasi yoki video fayl asosida sun'iy intellekt yordamida o'zbekcha ovozli tarjima va subtitr tayyorlaydi. Tarjima avtomatik bajariladi, shu sabab ayrim noaniqliklar bo'lishi mumkin.</p>
<h2>2. Hisob</h2><p>Kirish Telegram orqali amalga oshiriladi. Sayt va bot uchun bitta umumiy hisob va limit ishlatiladi.</p>
<h2>3. Tariflar va to'lov</h2><ol><li>Pullik tariflar (Haftalik, Oylik, VIP) Click yoki Telegram bot orqali to'lanadi.</li><li>Tarif to'lov tasdiqlangach yoqiladi va belgilangan muddat davomida amal qiladi.</li><li>Tarif muddati tugamasdan uzaytirilsa yoki boshqa pullik tarifga o'tilsa, qolgan videolar qo'shiladi. Muddat tugasa, ishlatilmagan videolar o'tmaydi. Bonus videolar alohida hisoblanadi.</li><li>Texnik xato tufayli tayyorlanmagan video limitingizdan ayirilmaydi.</li></ol>
<h2>4. Foydalanish</h2><p>Xizmat shaxsiy ta'lim va tanishish maqsadida ishlatiladi. Tayyor videolarni boshqa maqsadlarda tarqatish uchun javobgarlik foydalanuvchining zimmasida.</p>
<h2>5. Aloqa</h2><p>Savol va murojaatlar uchun: <a href="https://t.me/{e(bot)}" target="_blank" rel="noopener">@{e(bot)}</a>.</p></div>'''
    return render("Foydalanish shartlari | Tilmochbek", main, robots="index,follow")


def privacy() -> HTMLResponse:
    main = '''<div class="page doc"><p class="kicker">Hujjat</p><h1>Maxfiylik siyosati</h1>
<h2>Qanday ma'lumot saqlanadi</h2><ul><li>Telegram ID, ism va username: hisobingizni aniqlash uchun.</li><li>Siz yuborgan video havolalari va tayyor natijalar: «Videolarim» bo'limi uchun.</li><li>To'lovlar tarixi: tarifni yoqish va hisob-kitob uchun.</li><li>Botdagi harakatlaringiz (yuborilgan xabar va bosilgan tugmalar): xizmatni yaxshilash uchun, xizmat bazasida va yopiq Google jadvalida.</li><li>Izohlar: anonim yuborilsa ism va Telegram ID saqlanmaydi; ismingiz bilan yuborsangiz, izoh bilan birga saqlanadi.</li></ul>
<h2>Qanday ma'lumot saqlanmaydi</h2><ul><li>Parol: kirish faqat Telegram tasdig'i orqali, parol so'ralmaydi.</li><li>Bank karta ma'lumotlari: to'lovlar Click tizimi tomonida qayta ishlanadi.</li></ul>
<h2>Kim ko'radi</h2><p>Tayyor videolaringiz faqat sizning «Videolarim» bo'limingizda ko'rinadi. Ko'rish havolasini o'zingiz ulashsangiz, uni ochgan odam videoni ko'radi.</p>
<h2>O'chirish</h2><p>Hisobingiz va ma'lumotlaringizni o'chirish uchun Telegram bot orqali murojaat qiling.</p></div>'''
    return render("Maxfiylik siyosati | Tilmochbek", main, robots="index,follow")
