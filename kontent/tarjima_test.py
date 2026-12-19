"""Tarjima modellarini solishtirish testi: kutubxonadagi tayyor videolarning inglizcha gaplarini
bir nechta Gemini modeli bilan qayta tarjima qiladi, vaqt, token, narx va xatolarni o'lchaydi.
Natija: storage/tarjima_test/  (har video uchun .json va yonma-yon .md)"""
import json, os, re, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = Path(os.getenv("KUTUBXONA", r"C:\Users\Dell\Desktop\outputs\Tilmochbek\Kutubxona"))
OUT = ROOT / "storage" / "tarjima_test"
VIDEOS = ["If You're Serious About 2027, Start These 7 Habits Now",
          "Steve Jobs' 2005 Stanford Commencement Address",
          "Give Me 21 Minutes and I'll Make You Disgustingly Good at Making Money"]
VARIANTS = [  # nom, model, parallel
    ("flash35", "gemini-3.5-flash", 4),
    ("lite31", "gemini-3.1-flash-lite", 4),
    ("lite35", "gemini-3.5-flash-lite", 4),
    ("lite31_ketma_ket", "gemini-3.1-flash-lite", 1),
]


def worker(video, variant, model, par):
    os.environ.update(GEMINI_MODEL=model, TRANSLATE_PARALLEL=str(par), TRANSLATE_ORDER="gemini")
    sys.path.insert(0, str(ROOT))
    from backend import gemini_models as gm
    gm.PREFERRED[:] = []                    # faqat shu model: boshqasiga jim o'tib ketmasin
    gm.discover = lambda client: []
    import backend.pipeline.translator as T
    segs = json.load(open(LIB / video / "dublyaj_segments.json", encoding="utf-8"))
    sents = [{"id": i, "text": s["text"], "start": s["start"], "end": s["end"]} for i, s in enumerate(segs)]
    budgets = [p["max_chars"] for p in T._make_payload(sents)]
    uf = ROOT / "storage" / "usage.jsonl"
    n0 = len(uf.read_text(encoding="utf-8").splitlines()) if uf.exists() else 0
    t0 = time.time(); err = ""
    try:
        items = list(T._translate_chain(sents, "uz"))
    except Exception as e:
        items, err = [], repr(e)[:300]
    dt = time.time() - t0
    rows = [json.loads(l) for l in (uf.read_text(encoding="utf-8").splitlines()[n0:] if uf.exists() else [])]
    res = {"video": video, "variant": variant, "model": model, "parallel": par, "seconds": round(dt, 1), "error": err,
           "usage": rows, "items": [{"id": s["id"], "en": s["text"], "max_chars": b,
                                      "uz": (items[i].get("translated_text", "") if i < len(items) else ""),
                                      "mt_free": bool(items[i].get("mt_free")) if i < len(items) else False}
                                     for i, (s, b) in enumerate(zip(sents, budgets))]}
    OUT.mkdir(parents=True, exist_ok=True)
    json.dump(res, open(OUT / f"{slug(video)}__{variant}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s)[:40].strip("_")


PRICE = {"gemini-3.5-flash": (1.5, 9.0), "gemini-3.1-flash-lite": (0.25, 1.5), "gemini-3.5-flash-lite": (None, None)}


def checks(res):
    sys.path.insert(0, str(ROOT))
    from backend.pipeline.tts_text import looks_english
    it = res["items"]
    empty = sum(1 for x in it if x["en"].strip() and not x["uz"].strip())
    eng = sum(1 for x in it if x["uz"] and looks_english(x["uz"]))
    cyr = sum(1 for x in it if re.search("[\u0400-\u04FF]", x["uz"]))
    digits = sum(1 for x in it if re.search(r"\d", x["uz"]))
    over = sum(1 for x in it if len(x["uz"]) > x["max_chars"])
    free = sum(1 for x in it if x["mt_free"])
    ok_calls = [u for u in res["usage"] if u.get("ok")]
    tin = sum(u["in"] for u in res["usage"]); tout = sum(u["out"] + u.get("think", 0) for u in res["usage"])
    pi, po = PRICE.get(res["model"], (None, None))
    usd = round((tin * pi + tout * po) / 1e6, 4) if pi else None
    models = sorted({u.get("model") for u in res["usage"]})
    return dict(gaplar=len(it), bosh=empty, inglizcha=eng, kirill=cyr, raqam=digits, sigmadi=over, bepul_tarjimon=free,
                soniya=res["seconds"], chaqiruv=len(res["usage"]), ok=len(ok_calls), token_in=tin, token_out=tout,
                usd=usd, model_ishlatildi=models, xato=res["error"],
                uz_belgi=sum(len(x["uz"]) for x in it), en_belgi=sum(len(x["en"]) for x in it))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--worker":
        return worker(*sys.argv[2:5], int(sys.argv[5]))
    want = [a for a in sys.argv[1:] if not a.startswith("-")]
    if want:
        VARIANTS[:] = [x for x in VARIANTS if x[0] in want]
    vids = [v for v in VIDEOS if (LIB / v / "dublyaj_segments.json").exists()]
    print(f"{len(vids)} ta video, {len(VARIANTS)} ta variant. Boshlandi...\n")
    summary = {}
    OUT.mkdir(parents=True, exist_ok=True)
    log = open(OUT / "log.txt", "a", encoding="utf-8")
    for v in vids:
        for name, model, par in VARIANTS:
            print(f"  {v[:40]:40s}  {name:18s} ...", end="", flush=True)
            subprocess.run([sys.executable, __file__, "--worker", v, name, model, str(par)],
                           cwd=str(ROOT), stdout=log, stderr=log)
            f = OUT / f"{slug(v)}__{name}.json"
            c = checks(json.load(open(f, encoding="utf-8"))) if f.exists() else {"xato": "natija yo'q"}
            summary.setdefault(v, {})[name] = c
            print(f" {c.get('soniya','?')} s, bo'sh={c.get('bosh','?')}, xato={c.get('xato') or 'yo`q'}")
        # yonma-yon jadval
        data = {n: json.load(open(OUT / f"{slug(v)}__{n}.json", encoding="utf-8")) for n, _, _ in VARIANTS
                if (OUT / f"{slug(v)}__{n}.json").exists()}
        old = json.load(open(LIB / v / "dublyaj_segments.json", encoding="utf-8"))
        lines = [f"# {v}\n"]
        for i, s in enumerate(old):
            lines.append(f"## {i}\nEN: {s['text']}\n\nESKI: {s.get('translated_text','')}\n")
            for n in data:
                if n.endswith("ketma_ket") or (want and n not in want):
                    continue
                lines.append(f"{n.upper()}: {data[n]['items'][i]['uz'] if i < len(data[n]['items']) else ''}\n")
        (OUT / f"{slug(v)}__yonma_yon.md").write_text("\n".join(lines), encoding="utf-8")
    json.dump(summary, open(OUT / ("xulosa_" + "_".join(want) + ".json" if want else "xulosa.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\nTayyor. Natija: storage\\tarjima_test\\xulosa.json")


if __name__ == "__main__":
    main()
