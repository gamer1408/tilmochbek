import os, sys, asyncio, shutil, subprocess, base64
from pathlib import Path
from playwright.async_api import async_playwright
HERE=Path(__file__).resolve().parent; ROOT=HERE.parent
def b64(p): return base64.b64encode(open(p,'rb').read()).decode()
MARK=b64(ROOT/'logo'/'tilmochbek_belgi.png'); S1=b64(ROOT/'assets'/'stroke1.png'); S2=b64(ROOT/'assets'/'stroke2.png')
FONTS=f"""@font-face{{font-family:IX;src:url(data:font/otf;base64,{b64(ROOT/'assets'/'Inter-ExtraBold.otf')});font-weight:800}}
@font-face{{font-family:IX;src:url(data:font/otf;base64,{b64(ROOT/'assets'/'Inter-SemiBold.otf')});font-weight:600}}
@font-face{{font-family:IX;src:url(data:font/otf;base64,{b64(ROOT/'assets'/'Inter-Medium.otf')});font-weight:500}}"""
CSS=FONTS+"""
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:540px;height:960px;overflow:hidden;background:#EEEAE0;font-family:IX,Inter,sans-serif;color:#121212;position:relative}
.a{position:absolute}.sc{position:absolute;inset:0;opacity:0}
.lbl{font-size:11px;letter-spacing:2.6px;font-weight:600;color:#8a857a;text-transform:uppercase}
.h{font-weight:800;letter-spacing:-1px;line-height:1.04;white-space:nowrap}
.ln{overflow:hidden}
.ln>span{display:inline-block;transform:translateY(110%)}
.red{color:#EF4B38}
.hair{height:1px;background:#12121230}
.st{position:absolute;background:url(data:image/png;base64,%S1%) center/100% 100% no-repeat;clip-path:inset(0 100% 0 0)}
.st2{background-image:url(data:image/png;base64,%S2%)}
.chip{display:inline-block;border:1px solid #12121240;border-radius:99px;padding:7px 14px;font-weight:600;font-size:13px;letter-spacing:.5px;color:#3b3a36}
"""
CSS=CSS.replace('%S1%',S1).replace('%S2%',S2)
def lines(items, size, top, left=34, gap=1.06, cls="h", id0="x"):
    out=""
    for i,(txt,color) in enumerate(items):
        out+=f'<div class="ln a" style="left:{left}px;top:{top+i*size*gap}px;height:{size*1.12}px;right:20px"><span class="{cls}" data-fit="{size}" id="{id0}{i}" style="font-size:{size}px;{("color:"+color) if color else ""}">{txt}</span></div>'
    return out
COMMON=f"""
<div class=a id=top style="left:34px;right:34px;top:44px;display:flex;justify-content:space-between"><span class=lbl>Dunyo o'zbekchada &nbsp;—&nbsp; 01</span><span class=lbl>AI dublyaj</span></div>
<div class=a style="left:34px;right:34px;bottom:30px;display:flex;align-items:center;gap:9px"><img src="data:image/png;base64,{MARK}" width=26 height=26><span style="font-weight:800;font-size:19px;letter-spacing:-.3px">tilmochbek</span><span class=lbl style="margin-left:auto">Bilim ko'prigi</span></div>
"""
# ---------- PART A (0-29s) ----------
A_SC = f"""
<div class=sc id=s1>
  <div class=a id=l1 style="left:34px;top:250px"><span class=lbl style="color:#EF4B38">Tasavvur qiling</span></div>
  {lines([("Dunyoning eng yaxshi",""),("darsi telefoningizda.","")],41,292,id0="a")}
  {lines([("Lekin siz uni",'#EF4B38')],41,420,id0="b")}
  <div class=a style="left:34px;top:466px;height:60px;width:420px"><div class="st" id=st1 style="left:-12px;top:20px;width:380px;height:38px"></div>
  <div class="ln a" style="left:0;top:0;height:50px;right:0"><span class=h id=b1 data-fit=41 style="font-size:41px">tushunmaysiz.</span></div></div>
</div>
<div class=sc id=s2>
  <div class=a id=l2 style="left:34px;top:230px"><span class=lbl style="color:#EF4B38">Oxirigacha ko'ring</span></div>
  {lines([("3 ta bepul",""),("dars manbasi",""),],62,270,id0="c")}
  <div class=a id=chips style="left:34px;top:430px;display:flex;gap:8px;flex-wrap:wrap;width:470px"><span class=chip>01 MIT</span><span class=chip>02 Khan Academy</span><span class=chip>03 CS50</span></div>
  <div class=a id=l2b style="left:34px;top:500px;width:430px;font-size:21px;line-height:1.35;font-weight:500;color:#3b3a36">+ ularni o'zbekcha tinglashning eng oson yo'li.</div>
  <div class=a id=l2c style="left:34px;top:640px;right:34px"><div class=hair></div></div>
</div>
""" 
def item(idn,num,name,desc,dom,color_word=None):
    return f"""<div class=sc id={idn}>
  <div class=a id={idn}n style="left:30px;top:150px;font-weight:800;font-size:200px;letter-spacing:-8px;color:#12121210;line-height:1">{num}</div>
  <div class=a style="left:34px;top:300px;height:70px;width:480px"><div class="st" id={idn}st style="left:-10px;top:36px;width:{color_word or 300}px;height:34px"></div>
    <div class="ln a" style="left:0;top:0;right:0;height:70px"><span class=h id={idn}t data-fit=48 style="font-size:48px">{name}</span></div></div>
  <div class=a id={idn}d style="left:34px;top:400px;width:440px;font-size:24px;line-height:1.38;font-weight:500;color:#3b3a36">{desc}</div>
  <div class=a id={idn}c style="left:34px;top:520px"><span class=chip>{dom}</span></div>
</div>"""
A_SC+=item("i1","01","MIT OpenCourseWare","MIT darslari ochiq va bepul: konspektlar, videolar, topshiriqlar.","ocw.mit.edu",250)
A_SC+=item("i2","02","Khan Academy","Matematika, fizika, iqtisod bo'yicha bepul darslar.","khanacademy.org",160)
A_SC+=item("i3","03","Harvard CS50","YouTube'da bepul: dasturlashni noldan o'rgatadi.","cs50.harvard.edu",240)
A_SC+=f"""<div class=sc id=s6>
  {lines([("Lekin bularning",""),("hammasida",""),],50,230,id0="d")}
  <div class=a style="left:34px;top:344px;height:70px;width:480px"><div class="st st2" id=st6 style="left:-10px;top:30px;width:330px;height:38px"></div>
  <div class="ln a" style="left:0;top:0;right:0;height:64px"><span class=h id=d2 data-fit=50 style="font-size:50px">bitta muammo bor.</span></div></div>
  {lines([("Ular inglizcha.",'#EF4B38')],34,470,id0="e")}
  <div class=a id=d4 style="left:34px;top:540px;font-size:22px;font-weight:500;color:#3b3a36;width:430px;line-height:1.35">Yechimi 2 daqiqa. Hozir ko'rsataman.</div>
</div>"""
A_JS="""
const clamp=(x,a=0,b=1)=>Math.min(b,Math.max(a,x));
const ease=x=>1-Math.pow(1-clamp(x),3);
const seg=(t,a,d)=>clamp((t-a)/d);
const $=id=>document.getElementById(id);
document.fonts.ready.then(()=>{document.querySelectorAll('[data-fit]').forEach(el=>{let s=+el.dataset.fit;while(el.offsetWidth>470&&s>20){s-=1;el.style.fontSize=s+'px'}});[['st1','b1'],['i1st','i1t'],['i2st','i2t'],['i3st','i3t'],['st6','d2'],['cst','f1']].forEach(([a,b])=>{const A=document.getElementById(a),B=document.getElementById(b);if(A&&B){A.style.width=(B.offsetWidth+26)+'px';A.style.left='-12px'}});});
const up=(id,p)=>{const e=$(id);if(e){e.style.transform=`translateY(${(1-ease(p))*110}%)`}};
const fadeUp=(id,p,d=18)=>{const e=$(id);e.style.opacity=ease(p);e.style.transform=`translateY(${(1-ease(p))*d}px)`};
const stk=(id,p)=>{$(id).style.clipPath=`inset(0 ${(1-ease(p))*100}% 0 0)`};
const SCN=[['s1',0,3.7],['s2',3.7,8.7],['i1',8.7,13.7],['i2',13.7,18.7],['i3',18.7,23.7],['s6',23.7,29]];
function render(t){
 for(const [id,a,b] of SCN){const e=$(id);let o=0;if(t>=a&&t<b){o=Math.min(1,(t-a)/0.01)*(t>b-0.3?clamp((b-t)/0.3):1);}e.style.opacity=o;e.style.display=(t>=a-0.01&&t<b)?'block':'none';}
 let T=t;
 // s1
 let q=t-0; fadeUp('l1',seg(q,0.1,.4),10);up('a0',seg(q,0.35,.5));up('a1',seg(q,0.6,.5));up('b0',seg(q,1.8,.45));up('b1',seg(q,2.1,.5));stk('st1',seg(q,2.4,.55));
 // s2
 q=t-3.7; fadeUp('l2',seg(q,0.1,.4),10);up('c0',seg(q,0.3,.5));up('c1',seg(q,0.55,.5));fadeUp('chips',seg(q,1.4,.5));fadeUp('l2b',seg(q,2.2,.5));$('l2c').style.opacity=ease(seg(q,2.9,.4));
 // items
 [['i1',8.7],['i2',13.7],['i3',18.7]].forEach(([id,a])=>{q=t-a;fadeUp(id+'n',seg(q,0,.6),30);up(id+'t',seg(q,0.25,.5));stk(id+'st',seg(q,0.7,.55));fadeUp(id+'d',seg(q,1.0,.5));fadeUp(id+'c',seg(q,1.6,.5),10);});
 // s6
 q=t-23.7; up('d0',seg(q,0.2,.5));up('d1',seg(q,0.45,.5));up('d2',seg(q,0.8,.5));stk('st6',seg(q,1.2,.6));up('e0',seg(q,2.4,.5));fadeUp('d4',seg(q,3.4,.5),12);
}
"""
# ---------- PART C (CTA, 8s) ----------
C_SC=f"""<div class=sc id=c1 style="opacity:1">
  <div class=a id=cl style="left:34px;top:240px"><span class=lbl style="color:#EF4B38">Siz-chi?</span></div>
  {lines([("Qaysi darsni",""),],56,280,id0="f")}
  <div class=a style="left:34px;top:340px;height:78px;width:480px"><div class="st" id=cst style="left:-10px;top:36px;width:330px;height:40px"></div>
  <div class="ln a" style="left:0;top:0;right:0;height:72px"><span class=h id=f1 data-fit=56 style="font-size:56px">o'zbekcha</span></div></div>
  {lines([("tinglamoqchisiz?","")],56,412,id0="g")}
  <div class=a id=cs style="left:34px;top:540px;font-size:21px;color:#3b3a36;font-weight:500;width:430px;line-height:1.38">Birinchi video bepul. Havolani botga yuborasiz, 1–2 daqiqada tayyor.</div>
  <div class=a id=band style="left:0;right:0;top:700px;height:100px;clip-path:inset(0 100% 0 0)"><div class=a style="left:-10px;right:-10px;top:0;height:100px;background:url(data:image/png;base64,{S2}) center/100% 100% no-repeat"></div>
   <div class=a style="left:34px;top:30px;font-weight:800;font-size:30px;color:#fff;letter-spacing:-.4px" id=ct>Izohga DARS deb yozing</div></div>
  <div class=a id=cn style="left:34px;top:830px;font-size:13px;color:#8a857a;letter-spacing:.5px">Natija: botga havola yuboriladi. Spam yo'q.</div>
</div>"""
C_JS="""
const clamp=(x,a=0,b=1)=>Math.min(b,Math.max(a,x));const ease=x=>1-Math.pow(1-clamp(x),3);const seg=(t,a,d)=>clamp((t-a)/d);const $=id=>document.getElementById(id);
document.fonts.ready.then(()=>{document.querySelectorAll('[data-fit]').forEach(el=>{let s=+el.dataset.fit;while(el.offsetWidth>470&&s>20){s-=1;el.style.fontSize=s+'px'}});[['st1','b1'],['i1st','i1t'],['i2st','i2t'],['i3st','i3t'],['st6','d2'],['cst','f1']].forEach(([a,b])=>{const A=document.getElementById(a),B=document.getElementById(b);if(A&&B){A.style.width=(B.offsetWidth+26)+'px';A.style.left='-12px'}});});
const up=(id,p)=>{$(id).style.transform=`translateY(${(1-ease(p))*110}%)`};
const fadeUp=(id,p,d=18)=>{const e=$(id);e.style.opacity=ease(p);e.style.transform=`translateY(${(1-ease(p))*d}px)`};
function render(t){
 fadeUp('cl',seg(t,0.1,.4),10);up('f0',seg(t,0.3,.5));up('f1',seg(t,0.55,.5));
 $('cst').style.clipPath=`inset(0 ${(1-ease(seg(t,0.9,.6)))*100}% 0 0)`;up('g0',seg(t,0.8,.5));fadeUp('cs',seg(t,1.8,.5),12);
 $('band').style.clipPath=`inset(0 ${(1-ease(seg(t,3.0,.7)))*100}% 0 0)`;$('ct').style.opacity=ease(seg(t,3.5,.4));fadeUp('cn',seg(t,4.2,.5),8);
}
"""
def html(sc,js): return f"<!doctype html><meta charset=utf-8><style>{CSS}</style><body>{COMMON}{sc}<script>{js}</script></body>"
PARTS={'A':(29.0,html(A_SC,A_JS)),'C':(8.0,html(C_SC,C_JS))}
async def main(which, out, stills):
    FPS=30
    async with async_playwright() as p:
        br=await p.chromium.launch()
        for name in which:
            dur,h=PARTS[name]
            ctx=await br.new_context(viewport={'width':540,'height':960},device_scale_factor=2);pg=await ctx.new_page()
            await pg.set_content(h);await pg.wait_for_timeout(600)
            if stills:
                for k,t in enumerate(stills[name]):
                    await pg.evaluate(f"render({t})");await pg.wait_for_timeout(50);await pg.screenshot(path=f"{out}/still_{name}_{k}.png")
                continue
            fd=Path(out)/f"fr_{name}";fd.mkdir(exist_ok=True)
            for i in range(int(dur*FPS)):
                await pg.evaluate(f"render({i/FPS})");await pg.screenshot(path=str(fd/f"{i:05d}.jpg"),type='jpeg',quality=92)
            subprocess.run(["ffmpeg","-y","-loglevel","error","-framerate",str(FPS),"-i",str(fd/"%05d.jpg"),"-c:v","libx264","-pix_fmt","yuv420p","-crf","17","-preset","veryfast","-movflags","+faststart",f"{out}/reel01_{name}.mp4"],check=True)
            shutil.rmtree(fd);print('done',name)
        await br.close()
if __name__=="__main__":
    mode=sys.argv[1]; out=sys.argv[2]
    if mode=="stills":
        asyncio.run(main(['A','C'],out,{'A':[3.4,6.8,11.5,16.5,21.5,27.5],'C':[2.5,6.5]}))
    else:
        asyncio.run(main(sys.argv[3:],out,None))
