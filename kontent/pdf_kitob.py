# -*- coding: utf-8 -*-
"""Tilmochbek: kitobga o'xshash, 2 daqiqalik PDF xulosa (oq-qora, Times New Roman).

Tuzilma: sarlavha (xulosa: N daq) -> qora siyoh rasm -> epigraf -> 5-7 raqamlangan g'oya
-> "Bugun qilinadigan ish" -> (ixtiyoriy) 2-bet: "7 kunlik amaliyot" + yakun.
Foydalanish:
    kontent_paketi.py ichidan avtomatik chaqiriladi.
    Qo'lda:  python pdf_kitob.py <paket_papkasi> [--llm]
"""
import os, re, sys, json, html
from pathlib import Path

FONT = "'Times New Roman','Liberation Serif','Tinos',Times,serif"
STYLE = ("Hand-drawn black ink pen illustration, fine line engraving with light crosshatching, editorial book style, "
         "pure white background, strictly black and white (no color, no gray wash), centered single scene with generous white space, "
         "no text, no letters, no numbers, no logos, no watermark, no real people. Scene: ")


def typo(s: str) -> str:
    """O'zbek lotin: oʻ/gʻ uchun ‘ , tutuq uchun ’ ; to'g'ri qo'shtirnoqlar chiroyli qo'shtirnoqqa."""
    s = (s or "").replace("\u02bb", "\u2018").replace("\u02bc", "\u2019")
    s = re.sub(r"([oOgG])['`´]", "\\1\u2018", s)
    s = re.sub(r"(?<=\w)'(?=\w)", "\u2019", s)
    s = s.replace("'", "\u2019")
    s = re.sub(r'"([^"]+)"', "\u201c\\1\u201d", s)
    return s


def e(s) -> str:
    return html.escape(typo(str(s or "")).strip(), quote=False)


def _minutes(data: dict) -> int:
    words = 0
    for k in ("epigraf", "yakun", "bugun"):
        words += len(str(data.get(k, "")).split())
    for g in data.get("goyalar", []):
        words += len(str(g.get("sarlavha", "")).split()) + len(str(g.get("matn", "")).split())
    words += sum(len(str(x).split()) for x in data.get("amaliyot", []))
    return max(1, min(3, round(words / 190)))


def complete(data: dict) -> dict:
    """Yangi maydonlar bo'lmasa, eski kontentdan oqilona to'ldiradi (LLM'siz)."""
    d = dict(data)
    d.setdefault("epigraf", d.get("bir_jumla", ""))
    d.setdefault("yakun", "")
    steps = d.get("qadamlar") or []
    d.setdefault("bugun", steps[0] if steps else "")
    d.setdefault("amaliyot", steps[1:] if len(steps) >= 4 else [])
    d.setdefault("eslatma", "")
    d.setdefault("rasm_sahna", "")
    return d


def make_illustration(scene: str, out_png: Path):
    """Gemini (arzon rasm modeli, ~0.04$) bilan qora siyoh rasm. Bo'lmasa None (PDF rasmsiz ham chiroyli chiqadi)."""
    if os.getenv("PDF_RASM", "1") == "0" or not (scene or "").strip():
        return None
    out_png = Path(out_png)
    if out_png.exists() and out_png.stat().st_size > 5000:
        return out_png
    try:
        from backend.config import GEMINI_API_KEY
        from google import genai
        from google.genai import types
        if not GEMINI_API_KEY:
            return None
        client = genai.Client(api_key=GEMINI_API_KEY)
        model = os.getenv("PDF_RASM_MODEL", "gemini-2.5-flash-image")
        try:
            cfg = types.GenerateContentConfig(response_modalities=["IMAGE"], image_config=types.ImageConfig(aspect_ratio="1:1"))
        except Exception:
            cfg = types.GenerateContentConfig(response_modalities=["IMAGE"])
        resp = client.models.generate_content(model=model, contents=STYLE + scene.strip(), config=cfg)
        raw = None
        for part in resp.candidates[0].content.parts:
            if getattr(part, "inline_data", None) and part.inline_data.data:
                raw = part.inline_data.data
                break
        if not raw:
            return None
        import io
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(raw)).convert("L")
        im = ImageOps.autocontrast(im, cutoff=1)
        im.save(out_png)
        return out_png
    except Exception as ex:
        print(f"  (PDF rasmi yasalmadi, rasmsiz davom etamiz: {str(ex)[:100]})")
        return None


CSS = f"""

*{{box-sizing:border-box}}
html,body{{margin:0;padding:0}}
body{{font-family:{FONT};color:#111;font-size:10.8pt;line-height:1.4;-webkit-font-smoothing:antialiased}}
h1{{font-size:19pt;line-height:1.2;font-weight:700;text-align:center;margin:2mm 0 7mm}}
.fig{{text-align:center;margin:0 0 5mm}}
.fig img{{width:6.8cm;max-height:6.8cm;object-fit:contain;mix-blend-mode:multiply}}
.orn{{width:34mm;margin:2mm auto 9mm;border-top:1.2pt solid #111;border-bottom:.5pt solid #111;height:2.2pt}}
.epi{{font-weight:700;text-align:center;margin:0 6mm 6mm;font-size:11.2pt}}
.epi.big{{font-size:15pt;line-height:1.38;margin:2mm 4mm 12mm}}
.item{{margin:0 0 4mm;page-break-inside:avoid;break-inside:avoid}}
.item h3{{font-size:11.8pt;font-weight:700;margin:0 0 .7mm}}
.item p{{margin:0;text-align:justify;text-justify:inter-word}}
.item .t{{font-size:9pt;color:#666;white-space:nowrap}}
.bugun{{margin:6mm 0 0;font-weight:700;text-align:center;break-inside:avoid}}
.p2{{break-before:page}}
.p2 h2{{font-size:19pt;text-align:center;margin:6mm 0 9mm;font-weight:700}}
.p2 ol{{margin:0 auto;padding:0 0 0 7mm;width:78%}}
.p2 li{{margin:0 0 3.2mm;padding-left:1.5mm}}
.yakun{{text-align:center;font-weight:700;font-size:13pt;margin:12mm 8mm 0;line-height:1.35}}
.eslatma{{margin:9mm 0 0;font-size:8.8pt;color:#666;text-align:center}}
.manba{{margin:9mm 0 0;font-size:8.8pt;color:#666;text-align:center;break-inside:avoid}}
body.c1{{font-size:10.3pt;line-height:1.36}} body.c1 .fig img{{width:5.2cm;max-height:5.2cm}} body.c1 .item{{margin-bottom:3mm}} body.c1 h1{{margin-bottom:5mm}}
body.c2{{font-size:10pt;line-height:1.32}} body.c2 .fig{{display:none}} body.c2 .item{{margin-bottom:2.6mm}}
.manba a{{color:#666;text-decoration:none}}
"""


def build_html(data: dict, meta: dict, rasm=None, level: int = 0) -> str:
    d = complete(data)
    items = []
    for i, g in enumerate(d["goyalar"], 1):
        v = (g.get("vaqt") or "").strip()
        tv = f" <span class='t'>({e(v)})</span>" if v and v != "00:00" else ""
        items.append(f"<div class='item'><h3>{i}. {e(g.get('sarlavha'))}</h3><p>{e(g.get('matn'))}{tv}</p></div>")
    has = bool(rasm and Path(rasm).exists())
    fig = (f"<div class='fig'><img src='{Path(rasm).resolve().as_uri()}'></div>" if has else "<div class='orn'></div>")
    bugun = f"<p class='bugun'>Bugun qilinadigan ish: {e(d['bugun'])}</p>" if d.get("bugun") else ""
    p2 = ""
    am = [x for x in d.get("amaliyot", []) if str(x).strip()]
    if len(am) >= 3:
        lis = "".join(f"<li>{e(x)}</li>" for x in am)
        p2 = f"<div class='p2'><h2>{len(am)} kunlik amaliyot</h2><ol>{lis}</ol>"
        if d.get("yakun"):
            p2 += f"<p class='yakun'>{e(d['yakun'])}</p>"
        p2 += "</div>"
    elif d.get("yakun"):
        p2 = f"<p class='yakun'>{e(d['yakun'])}</p>"
    esl = f"<p class='eslatma'>Eslatma: {e(d['eslatma'])}</p>" if d.get("eslatma") else ""
    src = ""
    if meta.get("title"):
        u = meta.get("url", "")
        src = (f"<p class='manba'>Manba: {e(meta.get('title'))}" + (f" — {e(meta.get('channel'))}" if meta.get("channel") else "")
               + (f" · <a href='{html.escape(u)}'>{html.escape(u.replace('https://', ''))}</a>" if u else "") + "</p>")
    bot = os.getenv("TELEGRAM_BOT_USERNAME", "tilmoch_bek_bot") or "tilmoch_bek_bot"
    foot = ''
    title = f"{e(d['sarlavha'])} (xulosa: {_minutes(d)} daq)"
    return (f"<!doctype html><html lang='uz'><head><meta charset='utf-8'><title>{e(d['sarlavha'])}</title><style>{CSS}</style></head><body class='c{level}'>"
            f"<h1>{title}</h1>{fig}<p class='epi{'' if has else ' big'}'>“{e(d['epigraf']).strip('“”')}”</p>{''.join(items)}{bugun}{p2}{esl}{src}{foot}</body></html>")


def render(html_text: str, pdf_path: Path) -> bool:
    pdf_path = Path(pdf_path)
    hp = pdf_path.with_suffix(".html")
    hp.write_text(html_text, encoding="utf-8")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=os.getenv("CHROME") or None) if os.getenv("CHROME") else p.chromium.launch()
            pg = b.new_page()
            pg.goto(hp.as_uri())
            pg.wait_for_timeout(500)
            bot = os.getenv("TELEGRAM_BOT_USERNAME", "tilmoch_bek_bot") or "tilmoch_bek_bot"
            ft = ("<div style=\"width:100%;font-family:'Times New Roman','Liberation Serif',serif;font-size:8.5px;color:#777;text-align:center;\">"
                  f"Tilmochbek · @{bot} · butun videoni o\u2018zbekcha ovozda eshiting · <span class='pageNumber'></span>/<span class='totalPages'></span></div>")
            pg.pdf(path=str(pdf_path), format="A4", print_background=True, display_header_footer=True,
                   header_template="<div></div>", footer_template=ft,
                   margin={"top": "20mm", "bottom": "22mm", "left": "22mm", "right": "22mm"})
            b.close()
        hp.unlink(missing_ok=True)
        return True
    except Exception as ex:
        print(f"  (PDF yasab bo'lmadi: {str(ex)[:120]})")
        return False


LLM_QOSHIMCHA = """Quyida videoning qisqa xulosasi (g'oyalar) berilgan. Shunga asoslanib PDF uchun yetishmayotgan maydonlarni yoz.
Til: o'zbek lotin, "Siz" shakli (hech qachon "sen"), qisqa aniq gaplar, to'qima fakt qo'shma. FAQAT JSON qaytar:
{"epigraf": "videoning bosh fikri, bitta kuchli jumla (<=160 belgi)",
 "yakun": "yakuniy jumla (<=110 belgi)",
 "bugun": "bugun bajariladigan bitta aniq ish (<=140 belgi) yoki bo'sh",
 "amaliyot": ["5-7 ta qisqa buyruq qadam (amaliy bo'lmasa bo'sh ro'yxat)"],
 "eslatma": "faqat moliya/sog'liq/huquq bo'lsa 1 gap: ta'limiy xulosa, maslahat emas; aks holda bo'sh",
 "rasm_sahna": "ENGLISH, 1 sentence: one metaphorical black-and-white ink-drawing scene visualising the main idea; objects/symbols only, no text, no brands, no real people"}
SARLAVHA: __T__
G'OYALAR:
__G__
"""


def fill_with_llm(data: dict) -> dict:
    try:
        from kontent_paketi import call_llm, _extract_json
        g = "\n".join(f"- {x.get('sarlavha')}: {x.get('matn')}" for x in data.get("goyalar", []))
        extra = _extract_json(call_llm(LLM_QOSHIMCHA.replace("__T__", data.get("sarlavha", "")).replace("__G__", g), 0.4))
        d = dict(data)
        for k in ("epigraf", "yakun", "bugun", "amaliyot", "eslatma", "rasm_sahna"):
            if extra.get(k) not in (None, ""):
                d[k] = extra[k]
        return d
    except Exception as ex:
        print(f"  (LLM to'ldirishi o'xshamadi: {str(ex)[:100]})")
        return data


def _pages(pdf: Path) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", Path(pdf).read_bytes()))


def make_pdf(data: dict, meta: dict, rasm, pdf_path: Path) -> bool:
    """Sahifa soni oshib ketsa, avtomatik zichroq variantga o'tadi (maks 2 sahifa)."""
    d = complete(data)
    want = 2 if len([x for x in d.get("amaliyot", []) if str(x).strip()]) >= 3 else 1
    for level in (0, 1, 2):
        if not render(build_html(data, meta, rasm, level), pdf_path):
            return False
        try:
            n = _pages(pdf_path)
        except Exception:
            return True
        if n <= want or level == 2:
            return True
    return True


def build_for_dir(folder: Path, use_llm: bool = False) -> bool:
    folder = Path(folder)
    mj = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    data, meta = mj["kontent"], mj["meta"]
    if use_llm:
        data = fill_with_llm(data)
        mj["kontent"] = data
        (folder / "meta.json").write_text(json.dumps(mj, ensure_ascii=False, indent=2), encoding="utf-8")
    rasm = make_illustration(complete(data).get("rasm_sahna", ""), folder / "xulosa_rasm.png")
    return make_pdf(data, meta, rasm, folder / "xulosa.pdf")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    ok = build_for_dir(Path(sys.argv[1]), "--llm" in sys.argv)
    print("PDF tayyor" if ok else "PDF yasalmadi")
