# -*- coding: utf-8 -*-
"""Dublyaj qilingan videodan eng kuchli 2-3 lavhani KESIB, Instagram Reels (1080x1920) yasaydi.

Har reel: tepada hook matni, o'rtada o'zbekcha dublyaj lavhasi (subtitr bilan), pastda kanalga taklif tasmasi,
oxirida 3.5 soniyalik «Butun darsni o'zbekcha eshit → Telegram kanal» kadri. Yonida ssenariy va Instagram izohi (.md).

Ishlatish:   reels_avto.bat                 (paketlar ro'yxati chiqadi, raqamini yozasiz)
             reels_avto.bat 2 --soni 3      (2-raqamli paketdan 3 ta reel)
Natija:      <paket papkasi>\\reels\\reel_1.mp4, reel_1.md, reel_2.mp4 ...
Dublyaj papkada bo'lmasa, avval o'zi dublyaj qiladi (bir marta; keyin saqlanadi).
Telegram kanal nomi birinchi ishga tushirishda so'raladi va kontent\\sozlama.json ga yoziladi (yoki .env: TG_KANAL=@nom).
"""
import os
import re
import sys
import json
import shutil
import argparse
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "reels"))
from backend import config  # noqa: E402,F401  (.env)
from PIL import Image, ImageDraw  # noqa: E402
import reels_yasash as ry  # noqa: E402
import kontent_paketi as kp  # noqa: E402
import kanalga  # noqa: E402
import dublyaj  # noqa: E402

SETTINGS = Path(__file__).resolve().parent / "sozlama.json"
END_SECONDS = 3.5
log = kp.log


# ----------------------------------------------------------------------------- sozlama
def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(st: dict):
    SETTINGS.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def norm_kanal(v: str) -> str:
    v = (v or "").strip()
    m = re.search(r"t\.me/([A-Za-z0-9_]{4,})", v)
    if m:
        return "@" + m.group(1)
    if re.fullmatch(r"@?[A-Za-z0-9_]{4,}", v):
        return "@" + v.lstrip("@")
    return ""


def get_kanal(st: dict) -> str:
    v = norm_kanal(os.getenv("TG_KANAL", "")) or norm_kanal(st.get("kanal", ""))
    if not v and sys.stdin.isatty():
        v = norm_kanal(input("Telegram kanalingiz nomi (masalan @tilmochbek_uz yoki t.me/tilmochbek_uz): "))
        if v:
            st["kanal"] = v
            save_settings(st)
    return v


# ----------------------------------------------------------------------------- lavha tanlash (LLM)
PROMPT = """Sen "Tilmochbek" (chet tilidagi videolarni o'zbekchaga dublyaj qiluvchi xizmat) uchun Instagram Reels muharririsan.
Quyida o'zbekchaga dublyaj qilingan videoning gaplari berilgan: [raqam] vaqt  UZ: o'zbekcha matn.
Vazifa: shu videodan __N__ ta ENG KUCHLI lavhani tanla. Lavha = ketma-ket gaplar (boshi..oxiri raqamlari).

LAVHA QOIDALARI:
- Har lavha 15-38 soniya, o'z-o'zicha tushunarli: oldingi gapga havola qilmasin ("u", "shu", "yuqorida" bilan boshlanmasin), fikr tugagan gapda tugasin.
- Eng qiziq, foydali yoki kutilmagan joylarni ol. Lavhalar videoning TURLI joylaridan va bir-biriga tegmasin.
- Salomlashuv, reklama, "obuna bo'ling" kabi joylarni olma.

MATN QOIDALARI (o'zbek lotin, "sen" shakli, qisqa, jonli; "mashhur", "shok", "eng zo'r" kabi bo'rttirma so'z yo'q; faqat videoda bor narsa, hech narsa to'qima; apostrof ' ):
- h1: hook 1-qator, <=18 belgi (masalan "Chegirma berish").
- h2: hook 2-qator, <=14 belgi, oxirida nuqta bilan (masalan "brendni o'ldiradi.").
- sub: 3-qator, qizil, <=28 belgi, qiziqtiruvchi savol yoki va'da (masalan "Nega? Videoda javob bor.").
- izoh: Instagram izohi, 2-4 qisqa gap, <=320 belgi. Oxirida kanalga taklif YOZMA (uni o'zim qo'shaman).
- heshteglar: 4-6 ta, kichik harf, #tilmochbek albatta.

FAQAT JSON qaytar (boshqa matn va ``` belgilarsiz):
{"lavhalar":[{"boshi":<raqam>,"oxiri":<raqam>,"h1":"","h2":"","sub":"","izoh":"","heshteglar":["#tilmochbek"],"nega":"nima uchun aynan shu joy (1 jumla)"}]}

VIDEO: __TITLE__ (kanal: __CHANNEL__)
GAPLAR:
__SEGS__
"""


def fmt(sec: float) -> str:
    sec = int(max(0, sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def start_t(segs, i):
    return max(0.0, float(segs[i]["start"]) - 0.1)


def end_t(segs, j):
    """Gap ovozi keyingi gap boshigacha davom etishi mumkin."""
    e = float(segs[j]["end"])
    if j + 1 < len(segs):
        return max(e, min(float(segs[j + 1]["start"]) - 0.05, e + 3.0))
    return e + 1.5


def pick_moments(segs, meta, n, attempts=3):
    lines = [f"[{i}] {fmt(s['start'])}  UZ: {s['translated_text'][:380]}" for i, s in enumerate(segs) if s.get("translated_text")]
    prompt = (PROMPT.replace("__N__", str(n)).replace("__TITLE__", meta.get("title") or "?")
              .replace("__CHANNEL__", meta.get("channel") or "?").replace("__SEGS__", "\n".join(lines)[:110000]))
    from backend.uz_fix import fix_deep
    last = None
    for a in range(attempts):
        try:
            raw = kp._extract_json(kp.call_llm(prompt, 0.4 if a == 0 else 0.2))
            raw, _ = fix_deep(raw)
            picks = valid_picks(raw, segs, n)
            if picks:
                return picks
            last = "yaroqli lavha topilmadi"
        except Exception as e:
            last = e
        log(f"  (lavha tanlash qayta urinadi: {str(last)[:100]})")
    raise RuntimeError(f"Lavhalar tanlanmadi: {last}")


def valid_picks(raw, segs, n):
    out, used = [], []
    for m in raw.get("lavhalar", []):
        try:
            i, j = int(m["boshi"]), int(m["oxiri"])
        except Exception:
            continue
        if not (0 <= i <= j < len(segs)):
            continue
        while j > i and end_t(segs, j) - start_t(segs, i) > 42:
            j -= 1
        while j + 1 < len(segs) and end_t(segs, j) - start_t(segs, i) < 14:
            j += 1
        if end_t(segs, j) - start_t(segs, i) < 10:
            continue
        if any(not (j < a or i > b) for a, b in used):
            continue
        used.append((i, j))
        out.append({"i": i, "j": j, "h1": str(m.get("h1", ""))[:24].strip() or "Videodan lavha",
                    "h2": str(m.get("h2", ""))[:18].strip() or "o'zbekcha.",
                    "sub": str(m.get("sub", ""))[:34].strip(), "izoh": str(m.get("izoh", "")).strip()[:400],
                    "tags": [t for t in (m.get("heshteglar") or []) if isinstance(t, str)][:6], "nega": str(m.get("nega", "")).strip()})
        if len(out) >= n:
            break
    return out


# ----------------------------------------------------------------------------- subtitr
def split_chunks(text: str, limit: int = 60):
    chunks, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if len(t) > limit and cur:
            chunks.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        chunks.append(cur)
    return chunks


def caption_events(segs, i, j, t0):
    ev = []
    for k in range(i, j + 1):
        s = segs[k]
        text = (s.get("translated_text") or "").strip()
        if not text:
            continue
        start = float(s["start"])
        nxt = float(segs[k + 1]["start"]) if k + 1 < len(segs) else float(s["end"]) + 3
        speech = max(0.5, float(s["end"]) - start, len(text) / 13.0)
        end = max(start + 0.8, min(nxt - 0.05, start + speech + 0.3))
        chunks = split_chunks(text)
        total = sum(len(c) for c in chunks) or 1
        t = start
        for c in chunks:
            d = (end - start) * len(c) / total
            ev.append((c, max(0.0, t - t0), max(0.1, t + d - t0)))
            t += d
    return ev


def caption_png(text: str, width: int, path: Path) -> int:
    size = max(30, int(width * 0.036))
    f = ry.font(ry.FONT_X, size)
    meas = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if meas.textlength(t, font=f) > width - 140 and cur:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    lh, pad = int(size * 1.28), 16
    tw = max(meas.textlength(l, font=f) for l in lines)
    h, w = lh * len(lines) + pad * 2, int(tw + pad * 3)
    im = Image.new("RGBA", (width, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x0 = (width - w) // 2
    d.rounded_rectangle((x0, 0, x0 + w, h), radius=14, fill=(14, 14, 14, 190))
    for n, l in enumerate(lines):
        d.text(((width - d.textlength(l, font=f)) / 2, pad + n * lh), l, font=f, fill=(255, 255, 255, 255))
    im.save(path)
    return h


# ----------------------------------------------------------------------------- ffmpeg
def run(cmd, what):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{what}: ffmpeg xatosi\n{r.stderr[-700:]}")


def probe_wh(ffprobe, p):
    o = subprocess.check_output([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                 "-of", "csv=p=0", str(p)], text=True).strip().split(",")
    return int(o[0]), int(o[1])


def make_clip(ffmpeg, ffprobe, src, t0, t1, events, out, tmp):
    w, _ = probe_wh(ffprobe, src)
    dur = t1 - t0
    cmd = [ffmpeg, "-y", "-ss", f"{t0:.3f}", "-t", f"{dur:.3f}", "-i", str(src)]
    fc, prev = [], "[0:v]"
    for n, (text, a, b) in enumerate(events, 1):
        png = tmp / f"cap{n}.png"
        ch = caption_png(text, w, png)
        cmd += ["-i", str(png)]
        fc.append(f"{prev}[{n}:v]overlay=x=0:y=H-h-{int(ch * 0.55) + 12}:enable='between(t,{a:.2f},{b:.2f})'[v{n}]")
        prev = f"[v{n}]"
    if fc:
        cmd += ["-filter_complex", ";".join(fc), "-map", prev]
    else:
        cmd += ["-map", "0:v"]
    cmd += ["-map", "0:a?", "-af", f"afade=t=in:st=0:d=0.12,afade=t=out:st={max(0.0, dur - 0.35):.2f}:d=0.35",
            "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", str(out)]
    run(cmd, "Lavha kesish")


def end_card(kanal: str, bot: str, path: Path):
    W, H, M = ry.W, ry.H, 68
    im = Image.new("RGBA", (W, H), ry.PAPER)
    d = ImageDraw.Draw(im)
    lf = ry.font(ry.FONT_S, 22)
    ry.spaced(d, (M, 88), "DUNYO O'ZBEKCHADA", lf, ry.GREY, 5)
    y = 560
    f1, s1 = ry.fit(d, "Butun darsni", ry.FONT_X, 130, W - 2 * M)
    d.text((M, y), "Butun darsni", font=f1, fill=ry.INK)
    y += int(s1 * 1.08)
    f2, s2 = ry.fit(d, "o'zbekcha eshit.", ry.FONT_X, 130, W - 2 * M)
    tw = d.textlength("o'zbekcha eshit.", font=f2)
    im.alpha_composite(ry.stroke_img(tw + 50, s2 * 0.62, 1), (M - 22, y + int(s2 * 0.40)))
    d = ImageDraw.Draw(im)
    d.text((M, y), "o'zbekcha eshit.", font=f2, fill=ry.INK)
    y += int(s2 * 1.35)
    f3, s3 = ry.fit(d, "Telegram kanalimizda", ry.FONT_X, 66, W - 2 * M)
    d.text((M, y), "Telegram kanalimizda", font=f3, fill=ry.RED)
    y += int(s3 * 1.5)
    if kanal:
        f4, s4 = ry.fit(d, kanal, ry.FONT_X, 96, W - 2 * M)
        d.text((M, y), kanal, font=f4, fill=ry.INK)
        y += int(s4 * 1.4)
        small = f"Yoki botga yozing: @{bot}"
    else:
        small = f"Havola profilda. Yoki botga yozing: @{bot}"
    d.text((M, y), small, font=ry.font(ry.FONT_M, 32), fill=(59, 58, 54))
    im.alpha_composite(ry.stroke_img(W + 40, 168, 2), (-20, 1440))
    d = ImageDraw.Draw(im)
    cf, _ = ry.fit(d, "Obuna bo'ling", ry.FONT_X, 64, W - 2 * M)
    d.text((M, 1440 + 52), "Obuna bo'ling", font=cf, fill=(255, 255, 255))
    mk = Image.open(ry.HERE / "logo" / "tilmochbek_belgi.png").convert("RGBA").resize((56, 56), Image.LANCZOS)
    im.alpha_composite(mk, (M, 1790))
    d = ImageDraw.Draw(im)
    d.text((M + 74, 1796), "tilmochbek", font=ry.font(ry.FONT_X, 40), fill=ry.INK)
    im.convert("RGB").save(path)


def assemble(ffmpeg, ffprobe, main, card_png, out, tmp):
    card = tmp / "card.mp4"
    run([ffmpeg, "-y", "-loop", "1", "-t", f"{END_SECONDS}", "-i", str(card_png), "-f", "lavfi", "-t", f"{END_SECONDS}",
         "-i", "anullsrc=r=48000:cl=stereo", "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-crf", "18",
         "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k", "-shortest", str(card)], "Oxirgi kadr")
    fc = ("[0:v]scale=1080:1920,setsar=1,fps=30,format=yuv420p[v0];[0:a]aresample=48000,aformat=channel_layouts=stereo[a0];"
          "[1:v]scale=1080:1920,setsar=1,fps=30,format=yuv420p[v1];[1:a]aresample=48000,aformat=channel_layouts=stereo[a1];"
          "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    run([ffmpeg, "-y", "-i", str(main), "-i", str(card), "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", str(out)], "Reelni yig'ish")


# ----------------------------------------------------------------------------- ssenariy
def build_md(n, pick, segs, meta, kanal, dur_clip, t0, t1, bot):
    text = " ".join((segs[k].get("translated_text") or "").strip() for k in range(pick["i"], pick["j"] + 1)).strip()
    total = dur_clip + END_SECONDS
    cta = f"Telegram {kanal}" if kanal else "Telegram kanalimiz (havola profilda)"
    tags = " ".join(pick["tags"] or ["#tilmochbek"])
    caption = f"{pick['izoh']}\n\nTo'liq darsni o'zbekcha eshiting: {cta}\n\n{tags}".strip()
    return f"""# Reel {n}: {pick['h1']} {pick['h2']}

Manba: {meta.get('title', '')} · {meta.get('channel', '')} — {meta.get('url', '')}
Litsenziya (YouTube): {meta.get('license') or 'belgilanmagan'} · Asl videodan lavha: {fmt(t0)}–{fmt(t1)} · Davomiylik: ~{total:.0f} soniya

## Sahnalar
| Soniya | Ko'rinish | Ovoz |
| --- | --- | --- |
| 0–{dur_clip:.0f} | Tepada hook: «{pick['h1']} {pick['h2']}» va «{pick['sub']}». O'rtada dublyaj lavhasi o'zbekcha subtitr bilan. Pastda tasma: kanalga taklif. | O'zbekcha dublyaj (Sardor/Madina) |
| {dur_clip:.0f}–{total:.0f} | Oxirgi kadr: «Butun darsni o'zbekcha eshit. Telegram kanalimizda {kanal or ''}» | Ovozsiz |

## Nega aynan shu joy
{pick['nega'] or '-'}

## Lavhadagi ovoz matni
{text}

## Instagram izohi (nusxa oling)
{caption}

## Eslatma
- Videoning tagida manba yozuvi bor ("Manba: {meta.get('channel', '')} · YouTube"): o'chirmang.
- Izohga "VIDEO" deb yozganlarga DM: Telegram kanal havolasi / @{bot}.
- Muallif e'tiroz bildirsa, reelni darrov olib tashlang. {kp.license_hint(meta.get('license', ''))}
"""


# ----------------------------------------------------------------------------- asosiy
def process_pack(pack: Path, meta: dict, data: dict, soni: int, kanal: str, st: dict, gender: str):
    log(f"\n== {data.get('sarlavha', pack.name)}")
    url = meta.get("url") or f"https://youtu.be/{meta['video_id']}"
    mp4, segs = dublyaj.local_dub(url, meta["video_id"], None, pack, gender)
    segs = [s for s in segs if s.get("end", 0) > s.get("start", 0)]
    if not segs:
        raise RuntimeError("Dublyaj gaplari bo'sh.")
    log("  Eng kuchli lavhalar tanlanmoqda (LLM)...")
    picks = pick_moments(segs, meta, soni)
    ffmpeg, ffprobe = ry.find_tool("ffmpeg"), ry.find_tool("ffprobe")
    outdir = pack / "reels"
    outdir.mkdir(exist_ok=True)
    start_n = 1 + max([int(m.group(1)) for f in outdir.glob("reel_*.mp4") if (m := re.fullmatch(r"reel_(\d+)\.mp4", f.name))] or [0])
    bot = os.getenv("TELEGRAM_BOT_USERNAME", "tilmoch_bek_bot").strip() or "tilmoch_bek_bot"
    made = []
    for k, pk in enumerate(picks):
        n = start_n + k
        st["reel_no"] = st.get("reel_no", 0) + 1
        tmp = Path(tempfile.mkdtemp(prefix="reelkes_"))
        try:
            t0, t1 = start_t(segs, pk["i"]), end_t(segs, pk["j"])
            log(f"  Reel {n}: {fmt(t0)}–{fmt(t1)}  «{pk['h1']} {pk['h2']}»")
            clip = tmp / "clip.mp4"
            make_clip(ffmpeg, ffprobe, mp4, t0, t1, caption_events(segs, pk["i"], pk["j"], t0), clip, tmp)
            main = tmp / "main.mp4"
            note = f"Manba: {meta.get('channel') or 'YouTube'} · YouTube. O'zbekcha dublyaj: Tilmochbek"
            cta = "To'liq dars Telegram kanalda"
            r = subprocess.run([sys.executable, str(ry.HERE / "reels_yasash.py"), str(clip), "--h1", pk["h1"], "--h2", pk["h2"],
                                "--sub", pk["sub"], "--note", note, "--cta", cta, "--num", f"{st['reel_no']:02d}",
                                "--max", "60", "--out", str(main)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if r.returncode != 0:
                raise RuntimeError("Shablon: " + (r.stderr or r.stdout)[-500:])
            card_png = tmp / "card.png"
            end_card(kanal, bot, card_png)
            out = outdir / f"reel_{n}.mp4"
            assemble(ffmpeg, ffprobe, main, card_png, out, tmp)
            (outdir / f"reel_{n}.md").write_text(build_md(n, pk, segs, meta, kanal, t1 - t0, t0, t1, bot), encoding="utf-8")
            made.append(out)
            log(f"    tayyor: {out}")
        except Exception as e:
            st["reel_no"] -= 1
            log(f"    Reel {n} yasalmadi: {str(e)[:400]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    save_settings(st)
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tanlov", nargs="?", help="raqam, video id yoki nom bo'lagi")
    ap.add_argument("--soni", type=int, default=3, help="nechta reel (standart 3)")
    ap.add_argument("--ovoz", default=os.getenv("TAVSIYA_OVOZ", "male"), choices=["male", "female"])
    a = ap.parse_args()
    packs = kanalga.list_packs()
    if not packs:
        raise SystemExit(f"Paket topilmadi: {kp.OUT_ROOT}. Avval kontent_paketi.bat ni ishlating.")
    if a.tanlov is None and sys.stdin.isatty():
        kanalga.show(packs)
        chosen = kanalga.pick(packs, input("Qaysi paketdan reel yasaymiz? (raqam, vergul bilan bir nechta; Enter = 1): "))
    else:
        chosen = kanalga.pick(packs, a.tanlov)
    if not chosen:
        raise SystemExit("Hech narsa tanlanmadi.")
    st = load_settings()
    kanal = get_kanal(st)
    if not kanal:
        log("ESLATMA: Telegram kanal nomi kiritilmadi: oxirgi kadrda «havola profilda» yoziladi.")
    total = 0
    for pack, meta, data in chosen:
        try:
            total += len(process_pack(pack, meta, data, max(1, min(a.soni, 5)), kanal, st, a.ovoz))
        except Exception as e:
            log(f"  Bajarilmadi: {str(e)[:400]}")
    log(f"\nTugadi: {total} ta reel. Papka: <paket>\\reels\\  (reel_N.mp4 + reel_N.md: ssenariy va izoh)")


if __name__ == "__main__":
    main()
