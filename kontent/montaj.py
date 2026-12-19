#!/usr/bin/env python3
"""Tilmochbek Reels montaj dvigateli: «Asl video / O'zbekcha» (Before/After) uslubi.

Ssenariy (spec.json) bo'yicha ishlaydi:
  1. Har bir sahna matnini ElevenLabs bilan ovozlaydi (so'z vaqtlari bilan), natija keshlanadi (qayta ishga tushirsangiz kredit ketmaydi)
  2. YouTube videodan sahnaga mos parchalarni kesadi (asl ovoz o'chiriladi)
  3. Chap kichik kartada asl video, o'ngda katta kartada vizual sahna + so'zma-so'z subtitr
  4. Oxirida Telegram kanalga obuna bo'lishga chaqiruvchi kadr
  5. Natija: Desktop\\outputs\\Tilmochbek\\reelslar\\<nom>.mp4

Ishlatish:
    python montaj.py spec.json                   to'liq reel
    python montaj.py spec.json --tema light      krem (kunduzgi) mavzu; standart: dark (qorong'i premium)
    python montaj.py spec.json --ovozsiz         ElevenLabs'siz sinov (kredit ketmaydi, ovoz jimjit)
    python montaj.py spec.json --sahna 2         faqat 2-sahnani qayta chizadi
    python montaj.py spec.json --fps 15          tezkor sinov
"""
import os, sys, json, math, re, base64, hashlib, shutil, subprocess, argparse, tempfile
import urllib.request, urllib.error
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pillow"])
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops

W, H = 1080, 1920
ASSETS = ROOT / "reels" / "assets"
F_X, F_S, F_M = (str(ASSETS / n) for n in ("Inter-ExtraBold.otf", "Inter-SemiBold.otf", "Inter-Medium.otf"))
F_I = str(ASSETS / "DMSerifDisplay-Italic.ttf")
F_R = str(ASSETS / "DMSerifDisplay-Regular.ttf")
RED = (239, 75, 56)
END_SEC = 3.5
PAD = 0.35
THEMES = {
    "dark": dict(bg1=(44, 41, 37), bg2=(23, 22, 20), card=(48, 45, 41), card2=(60, 56, 51), ink=(241, 235, 222), mute=(150, 144, 133), red=RED, shadow=(0, 0, 0)),
    "light": dict(bg1=(249, 246, 238), bg2=(231, 226, 212), card=(252, 250, 245), card2=(238, 233, 221), ink=(26, 24, 22), mute=(128, 123, 112), red=RED, shadow=(70, 55, 30)),
}
# kartalar joyi
CW, CHH = 700, 1160
AX, AY = 330, 360
BW, BH = 330, 560
BX, BY = 50, 640
VIZ_H = 810          # karta ichidagi vizual maydon balandligi (pastida subtitr)


# ---------------------------------------------------------------- yordamchilar
@lru_cache(maxsize=None)
def font(path, size):
    return ImageFont.truetype(path, int(size))


def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def pop(x):
    x = max(0.0, min(1.0, x))
    return 1 + 0.9 * math.sin(math.pi * x) * (1 - x) if x < 1 else 1.0


def lerp(a, b, k):
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(len(a)))


def find_tool(name):
    p = os.environ.get(name.upper() + "_PATH")
    if p and Path(p).exists():
        return p
    p = shutil.which(name)
    if p:
        return p
    for c in (rf"C:\ffmpeg\bin\{name}.exe", rf"C:\ffmpeg\{name}.exe"):
        if Path(c).exists():
            return c
    sys.exit(f"{name} topilmadi: ffmpeg o'rnatilganini tekshiring.")


def run(cmd, what):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    if r.returncode != 0:
        sys.exit(f"{what} bajarilmadi:\n{r.stderr[-800:]}")
    return r


def load_env():
    for p in (ROOT / ".env", HERE / ".env"):
        if p.exists():
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if ln and not ln.startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def get_key():
    load_env()
    k = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if k:
        return k
    cands = [os.environ.get("ELEVEN_KEY_FILE", ""), str(Path.home() / "Desktop" / "sources" / "brend" / "elevenlabs_key.txt"),
             str(Path.home() / "mnt" / "brend" / "elevenlabs_key.txt"), str(Path.home() / "OneDrive" / "Desktop" / "sources" / "brend" / "elevenlabs_key.txt")]
    for c in cands:
        if c and Path(c).exists():
            raw = Path(c).read_text(encoding="utf-8", errors="ignore").strip()
            m = re.search(r"(sk_[A-Za-z0-9_\-]{10,})", raw) or re.search(r"([A-Za-z0-9_\-]{30,})", raw)
            return (m.group(1) if m else raw.split("=")[-1]).strip()
    return ""


def out_dir():
    if os.environ.get("REEL_OUT"):
        return Path(os.environ["REEL_OUT"])
    for base in (Path.home() / "Desktop" / "outputs" / "Tilmochbek", Path.home() / "OneDrive" / "Desktop" / "outputs" / "Tilmochbek",
                 Path.home() / "mnt" / "outputs" / "Tilmochbek"):
        if base.exists():
            return base / "reelslar"
    return ROOT / "reelslar"


# ---------------------------------------------------------------- ovoz (ElevenLabs)
def _post(path, key, body):
    req = urllib.request.Request("https://api.elevenlabs.io" + path, data=json.dumps(body).encode(),
                                 headers={"xi-api-key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def words_of(text):
    return [(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S+", text)]


def tts_text(text):
    """O'zbekcha tutuq belgilari: o' g' -> ʻ, qolgan ' -> ʼ"""
    return re.sub(r"(?<=[oOgG])['’ʼ]", "\u02bb", text).replace("'", "\u02bc")


def make_voice(key, voice, text, cache: Path, ffprobe, silent=False, vs=None):
    """-> (mp3 yoki wav yo'li, davomiylik, [(so'z, t0, t1)])"""
    ws = words_of(text)
    if silent or not key:
        d = max(1.6, 0.36 * len(ws) + 0.4)
        wav = cache / f"sil_{hashlib.sha1(text.encode()).hexdigest()[:10]}.wav"
        if not wav.exists():
            run([find_tool("ffmpeg"), "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{d:.2f}", str(wav)], "jim ovoz")
        step = d / max(1, len(ws))
        return wav, d, [(w[0], i * step, (i + 1) * step - 0.04) for i, w in enumerate(ws)]
    model_env = os.environ.get("ELEVENLABS_MODEL", "").strip()
    h = hashlib.sha1(f"m4|{voice}|{model_env}|{json.dumps(vs, sort_keys=True)}|{text}".encode()).hexdigest()[:14]
    mp3, js = cache / f"{h}.mp3", cache / f"{h}.json"
    if not (mp3.exists() and js.exists()):
        sent = tts_text(text)
        vs = vs or {"stability": 0.5, "similarity_boost": 0.85, "style": 0.2, "speed": 1.05}
        attempts = [(model_env, True), (model_env, False)] if model_env else [("eleven_v4", True), ("eleven_v3", False), ("eleven_multilingual_v2", False)]
        audio, align, err = None, None, ""
        for m, lang in attempts:
            body = {"text": sent, "model_id": m, "voice_settings": vs}
            if lang:
                body["language_code"] = "uz"
            for ep, ts in ((f"/v1/text-to-speech/{voice}/with-timestamps?output_format=mp3_44100_128", True),
                           (f"/v1/text-to-speech/{voice}?output_format=mp3_44100_128", False)):
                try:
                    raw = _post(ep, key, body)
                    if ts:
                        data = json.loads(raw)
                        audio = base64.b64decode(data["audio_base64"])
                        align = data.get("alignment") or data.get("normalized_alignment")
                    else:
                        audio = raw
                    break
                except urllib.error.HTTPError as e:
                    err = f"{m}: HTTP {e.code} {e.read()[:160]!r}"
                    print("  ovoz urinishi bo'lmadi:", err)
                except Exception as e:  # tarmoq
                    err = f"{m}: {type(e).__name__}"
                    print("  ovoz urinishi bo'lmadi:", err)
            if audio:
                break
        if not audio:
            sys.exit("ElevenLabs ovoz bermadi. " + err)
        mp3.write_bytes(audio)
        wt = None
        if align and align.get("characters"):
            ch, st, en = align["characters"], align["character_start_times_seconds"], align["character_end_times_seconds"]
            wt = []
            for w, a, b in words_of("".join(ch)):
                wt.append([w, st[a], en[b - 1]])
        js.write_text(json.dumps({"words": wt}), encoding="utf-8")
    d = float(run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(mp3)], "ffprobe").stdout.strip())
    wt = json.loads(js.read_text(encoding="utf-8")).get("words")
    if not wt or len(wt) != len(ws):
        tot = sum(len(w[0]) for w in ws) or 1
        acc, wt = 0.0, []
        for w in ws:
            a = acc / tot * d
            acc += len(w[0])
            wt.append([w[0], a, acc / tot * d])
    out = [(ws[i][0], float(wt[i][1]), float(wt[i][2])) for i in range(len(ws))]
    return mp3, d, out


# ---------------------------------------------------------------- manba video
GRADE = ("eq=contrast=1.08:saturation=1.1:gamma=0.97:brightness=0.01,"
         "colorbalance=rs=0.02:bs=-0.025:rh=0.02:bh=-0.02,unsharp=5:5:0.55:5:5:0.0")


def frames(ffmpeg, src, t0, dur, w, h, fps, cx=0.5, rect=None, contain=False):
    """src dan t0 dan dur soniya, w*h ga kesilgan kadrlar (PIL.Image).
    rect=[x,y,w,h] (0..1 ulushlar): avval shu to'g'ri to'rtburchak kesib olinadi. contain=True: butun kadr, orqasi xira fon."""
    pre = f"fps={fps},hqdn3d=1.0:1.0:3:3"
    if rect:
        pre += f",crop=iw*{rect[2]}:ih*{rect[3]}:iw*{rect[0]}:ih*{rect[1]}"
    if contain:
        fc = (f"[0:v]{pre},split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=28:4,eq=brightness=-0.28[bg];"
              f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,{GRADE}[o]")
        extra = ["-filter_complex", fc, "-map", "[o]"]
    else:
        vf = (f"{pre},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
              f"crop={w}:{h}:(iw-{w})*{cx}:(ih-{h})/2,{GRADE}")
        extra = ["-vf", vf]
    p = subprocess.Popen([ffmpeg, "-v", "error", "-ss", f"{t0:.2f}", "-t", f"{dur + 0.1:.2f}", "-i", str(src), "-an"] + extra +
                         ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n, last = w * h * 3, None
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            last = Image.frombytes("RGB", (w, h), buf)
            yield last
    finally:
        p.stdout.close()
        p.kill()
        p.wait()
    while True:
        yield last if last is not None else Image.new("RGB", (w, h), (30, 30, 30))


def parts_frames(ffmpeg, src, parts, dur, w, h, fps):
    """Bir sahna uchun bir nechta parcha ketma-ket. parcha: {"t":[a,b], "kesim":[x,y,w,h], "cx":0.5, "sigdir":bool, "uz":soniya}"""
    n = int(math.ceil(dur * fps))
    wts = [float(p.get("uz") or (p["t"][1] - p["t"][0])) for p in parts]
    tot = sum(wts)
    lens = [max(1, int(round(n * x / tot))) for x in wts]
    lens[-1] = max(1, n - sum(lens[:-1]))
    for p, ln in zip(parts, lens):
        g = frames(ffmpeg, src, float(p["t"][0]), ln / fps, w, h, fps, float(p.get("cx", 0.5)), p.get("kesim"), bool(p.get("sigdir")))
        for _ in range(ln):
            yield next(g)
    while True:
        yield Image.new("RGB", (w, h), (20, 20, 20))


# ---------------------------------------------------------------- chizish
def rr_mask(w, h, r, scale=2):
    m = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * scale - 1, h * scale - 1], r * scale, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def shadow_img(w, h, r, th, blur=34, alpha=120):
    pad = blur * 3
    s = Image.new("L", (w + pad * 2, h + pad * 2), 0)
    ImageDraw.Draw(s).rounded_rectangle([pad, pad, pad + w, pad + h], r, fill=alpha)
    s = s.filter(ImageFilter.GaussianBlur(blur))
    img = Image.new("RGBA", s.size, th["shadow"] + (0,))
    img.putalpha(s)
    return img, pad


def make_bg(th):
    base = Image.new("RGB", (W, H), th["bg2"])
    g = Image.radial_gradient("L").resize((W * 2, H * 2)).crop((W // 2, H // 2, W // 2 + W, H // 2 + H))
    light = Image.new("RGB", (W, H), th["bg1"])
    return Image.composite(base, light, g)


def txt(d, xy, s, f, fill, anchor="la"):
    d.text(xy, s, font=f, fill=fill, anchor=anchor)


def fit_font(path, s, size, maxw):
    while size > 24 and font(path, size).getlength(s) > maxw:
        size -= 2
    return font(path, size)


def arrow(d, a, b, col, w=6, head=22):
    d.line([a, b], fill=col, width=w)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    for s in (-0.5, 0.5):
        d.line([b, (b[0] - head * math.cos(ang + s), b[1] - head * math.sin(ang + s))], fill=col, width=w)


def pill(d, cx, cy, s, f, fill, ink, pad=(36, 22)):
    w = f.getlength(s) + pad[0] * 2
    h = f.size + pad[1] * 2
    d.rounded_rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], h / 2, fill=fill)
    d.text((cx, cy), s, font=f, fill=ink, anchor="mm")
    return w, h


# --- vizual sahnalar: draw(d, img, u(0..1), t, dur, p, th) card (CW x VIZ_H) ichida
def viz_sarlavha(d, u, t, dur, p, th):
    lines = p.get("satr") or ["..."]
    n = len(lines)
    y = 120 + (VIZ_H - 240 - n * 190) / 2 + 100
    for i, s in enumerate(lines):
        k = ease((u * dur - 0.12 * i) / 0.45)
        last = i == n - 1 and n > 1
        f = fit_font(F_I if last else F_X, s, 150 if not last else 160, CW - 80)
        col = th["red"] if last else th["ink"]
        dy = (1 - k) * 60
        if k > 0:
            d.text((CW / 2, y + i * 190 + dy), s, font=f, fill=col + (int(255 * k),), anchor="mm")
    k = ease((u * dur - 0.12 * n - 0.1) / 0.5)
    yy = y + n * 190 - 80
    d.rounded_rectangle([60, yy, 60 + (CW - 120) * k, yy + 10], 5, fill=th["red"])


def viz_raqam(d, u, t, dur, p, th):
    val = int(p.get("qiymat", 100))
    e = ease(t / max(0.8, dur * 0.7))
    cur = int(round(val * e))
    f = font(F_X, 230)
    s = str(cur)
    sc = pop(t / 0.4) if t < 0.4 else 1
    txt(d, (CW / 2, 150), s, font(F_X, int(230 * min(1.1, sc))), th["ink"], "mm")
    if p.get("izoh"):
        txt(d, (CW / 2, 290), p["izoh"], font(F_S, 40), th["mute"], "mm")
    N = int(p.get("nuqta", 100))
    cols = 10 if N >= 50 else 5
    rows = math.ceil(N / cols)
    gap = 44 if rows <= 10 else 36
    x0 = (CW - (cols - 1) * gap) / 2
    y0 = 350
    fill_n = N * e
    for i in range(N):
        cx, cy = x0 + (i % cols) * gap, y0 + (i // cols) * gap
        on = i < fill_n
        r = 14
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=th["red"] if on else th["card2"])


def viz_taqvim(d, u, t, dur, p, th):
    val = int(p.get("qiymat", 90))
    e = ease(t / max(0.8, dur * 0.8))
    cur = max(1, int(round(val * e)))
    txt(d, (CW / 2, 140), str(cur), font(F_X, 230), th["ink"], "mm")
    txt(d, (CW / 2, 290), p.get("izoh", "kun"), font(F_S, 46), th["mute"], "mm")
    cols = 15
    rows = math.ceil(val / cols)
    gap = 44
    x0 = (CW - (cols - 1) * gap) / 2
    y0 = 400
    for i in range(val):
        cx, cy = x0 + (i % cols) * gap, y0 + (i // cols) * gap
        r = 16
        if i < cur:
            d.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], 7, fill=th["red"])
        else:
            d.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], 7, fill=th["card2"])
    if p.get("ostida"):
        txt(d, (CW / 2, y0 + rows * gap + 60), p["ostida"], font(F_I, 62), th["red"], "mm")


def viz_halqa(d, u, t, dur, p, th):
    items = p.get("elementlar") or ["HAJM", "MAHORAT", "NATIJA"]
    pts = [(CW / 2, 160), (CW - 190, 520), (190, 520)]
    f = font(F_X, 46)
    # strelkalar
    for i in range(3):
        a, b = pts[i], pts[(i + 1) % 3]
        k = ease((t - 0.35 * (i + 1)) / 0.4)
        if k > 0:
            v = (b[0] - a[0], b[1] - a[1])
            L = math.hypot(*v)
            ux, uy = v[0] / L, v[1] / L
            gp = 125 if (i == 0 or i == 2) else 120
            s0 = (a[0] + ux * gp, a[1] + uy * gp * 0.8)
            en = (a[0] + ux * (L - gp), a[1] + uy * (L - gp * 0.8))
            arrow(d, s0, (s0[0] + (en[0] - s0[0]) * k, s0[1] + (en[1] - s0[1]) * k), th["mute"], 7, 26)
    # yuguruvchi nuqta
    tt = (t * 0.45) % 1.0
    seg = int(tt * 3)
    a, b = pts[seg], pts[(seg + 1) % 3]
    f2 = tt * 3 - seg
    if t > 1.2:
        px, py = a[0] + (b[0] - a[0]) * f2, a[1] + (b[1] - a[1]) * f2
        d.ellipse([px - 16, py - 16, px + 16, py + 16], fill=th["red"])
    for i, s in enumerate(items[:3]):
        k = ease((t - 0.3 * i) / 0.4)
        if k <= 0:
            continue
        cx, cy = pts[i]
        ff = font(F_X, int(40 * (0.7 + 0.3 * k)))
        pill(d, cx, cy, s, ff, th["red"] if i == len(items) - 1 else th["ink"], th["card"] if i != len(items) - 1 else (255, 255, 255))
    txt(d, (CW / 2, 680), p.get("markaz", "doira"), font(F_I, 58), th["mute"], "mm")


def viz_rad(d, u, t, dur, p, th):
    bad, good = p.get("yomon", "Haftada 1 marta"), p.get("yaxshi", "Har kuni")
    f1 = fit_font(F_X, bad, 80, CW - 100)
    k1 = ease(t / 0.4)
    y1 = 240
    txt(d, (CW / 2, y1 + (1 - k1) * 40), bad, f1, lerp(th["mute"], th["ink"], 1 - ease((t - 1.0) / 0.5) * 0.7) if k1 >= 1 else th["ink"], "mm")
    ks = ease((t - 0.8) / 0.5)
    if ks > 0:
        w = f1.getlength(bad) + 30
        d.line([(CW / 2 - w / 2, y1 + 4), (CW / 2 - w / 2 + w * ks, y1 + 4 - 8 * ks)], fill=th["red"], width=12)
    kg = ease((t - 1.5) / 0.5)
    if kg > 0:
        f2 = fit_font(F_X, good, 120, CW - 260)
        y2 = 540 + (1 - kg) * 50
        r = 46
        tw = f2.getlength(good)
        x0 = (CW - (2 * r + 30 + tw)) / 2
        d.ellipse([x0, y2 - r, x0 + 2 * r, y2 + r], fill=th["red"])
        cx0 = x0 + r
        d.line([(cx0 - 18, y2), (cx0 - 4, y2 + 15), (cx0 + 20, y2 - 15)], fill=(255, 255, 255), width=9)
        d.text((x0 + 2 * r + 30, y2), good, font=f2, fill=th["ink"], anchor="lm")


def viz_royxat(d, u, t, dur, p, th):
    items = p.get("elementlar") or []
    n = len(items)
    gap = min(170, (VIZ_H - 160) // max(1, n))
    y0 = 120 + ((VIZ_H - 160) - gap * n) / 2
    for i, s in enumerate(items):
        k = ease((t - 0.4 * i) / 0.45)
        if k <= 0:
            continue
        cy = y0 + i * gap + gap / 2
        x = 70 - (1 - k) * 120
        d.ellipse([x, cy - 36, x + 72, cy + 36], fill=th["red"])
        txt(d, (x + 36, cy), str(i + 1), font(F_X, 40), (255, 255, 255), "mm")
        f = fit_font(F_X, s, 54, CW - 210)
        txt(d, (x + 100, cy), s, f, th["ink"], "lm")


def viz_osish(d, u, t, dur, p, th):
    items = p.get("elementlar") or []
    n = len(items)
    gap = min(215, (VIZ_H - 80) // max(1, n))
    y0 = 50 + (VIZ_H - 50 - gap * n) / 2
    mx = max(float(x.get("qiymat", 1)) for x in items) or 1
    for i, it in enumerate(items):
        k = ease((t - 0.55 * i) / 0.5)
        if k <= 0:
            continue
        last = i == n - 1
        y = y0 + i * gap + (1 - k) * 40
        col = th["red"] if last else th["ink"]
        d.text((60, y), it.get("belgi", ""), font=font(F_S, 38), fill=th["mute"], anchor="la")
        val = float(it.get("qiymat", 0)) * ease((t - 0.55 * i) / 0.9)
        s = f"{int(val):,}".replace(",", " ") + " " + it.get("birlik", "$")
        d.text((60, y + 46), s, font=fit_font(F_X, s, 84, CW - 120), fill=col, anchor="la")
        w = (CW - 120) * (float(it.get("qiymat", 1)) / mx) ** 0.35 * ease((t - 0.55 * i) / 0.9)
        d.rounded_rectangle([60, y + 150, CW - 60, y + 164], 7, fill=th["card2"])
        d.rounded_rectangle([60, y + 150, 60 + max(14, w), y + 164], 7, fill=th["red"] if last else th["mute"])
        if it.get("izoh"):
            d.text((CW - 60, y + 4), it["izoh"], font=font(F_I, 38), fill=th["mute"], anchor="ra")


VIZ = {"sarlavha": viz_sarlavha, "raqam": viz_raqam, "taqvim": viz_taqvim, "halqa": viz_halqa, "rad": viz_rad, "royxat": viz_royxat, "osish": viz_osish}


# --- subtitr
def chunks(words, maxc=17, maxw=3):
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and (len(" ".join(x[0] for x in cur + [w])) > maxc or len(cur) >= maxw):
            out.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?]$", w[0]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def draw_caption(d, t, words, th, y_center, cw=CW, onvideo=False):
    ch = None
    for c in chunks(words):
        if t >= c[0][1] - 0.05:
            ch = c
        else:
            break
    if ch is None:
        return
    sizes = [(F_X, 84), (F_I, 96)]
    fonts = [font(*sizes[i % 2]) for i in range(len(ch))]
    texts = [w[0] for w in ch]
    # sig'masa shriftni kichraytirish
    while True:
        total = sum(f.getlength(s) for f, s in zip(fonts, texts)) + 22 * (len(ch) - 1)
        if total <= cw - 70 or fonts[0].size <= 40:
            break
        fonts = [font(f.path if hasattr(f, "path") else F_X, f.size - 4) for f in fonts]
    x = (cw - total) / 2
    for i, (f, w) in enumerate(zip(fonts, ch)):
        if t >= w[1] - 0.02:
            cur = t < w[2] + 0.05 and (i == len(ch) - 1 or t < ch[i + 1][1])
            col = th["red"] if cur else (th["ink"] if not onvideo else (255, 255, 255))
            k = ease((t - w[1]) / 0.18)
            d.text((x, y_center + (1 - k) * 18), w[0], font=f, fill=col, anchor="lm")
        x += f.getlength(w[0]) + 22


# ---------------------------------------------------------------- sahna chizish
class Layout:
    def __init__(self, th, kanal, credit):
        self.th = th
        self.bg = make_bg(th)
        self.am = rr_mask(CW, CHHEIGHT, 46)
        self.bm = rr_mask(BW, BH, 34)
        self.ash, self.apad = shadow_img(CW, CHHEIGHT, 46, th, 38, 130)
        self.bsh, self.bpad = shadow_img(BW, BH, 34, th, 26, 110)
        self.kanal, self.credit = kanal, credit

    def base(self, bimg, aimg, t, gt, total, intro=1.0):
        th = self.th
        im = self.bg.copy().convert("RGBA")
        by = BY + int(7 * math.sin(2 * math.pi * t / 3.2))
        ay = AY - int(7 * math.sin(2 * math.pi * t / 3.2))
        im.alpha_composite(self.bsh, (BX - self.bpad, by - self.bpad + 14))
        im.paste(bimg, (BX, by), self.bm)
        a, mask, ax = aimg, self.am, AX
        if intro < 1:
            sc = 0.9 + 0.1 * ease(intro)
            w2, h2 = int(CW * sc), int(CHHEIGHT * sc)
            a = aimg.resize((w2, h2), Image.BILINEAR)
            mask = self.am.resize((w2, h2), Image.BILINEAR)
            ax, ay = AX + (CW - w2) // 2, ay + (CHHEIGHT - h2) // 2
        im.alpha_composite(self.ash, (ax - self.apad, ay - self.apad + 22))
        im.paste(a, (ax, ay), mask)
        d = ImageDraw.Draw(im)
        # sarlavhalar
        d.ellipse([AX + 4, AY - 62, AX + 26, AY - 40], fill=th["red"])
        txt(d, (AX + 40, AY - 51), "O'zbekcha", font(F_X, 46), th["ink"], "lm")
        txt(d, (BX + 4, by - 36), "Asl video", font(F_S, 34), th["mute"], "lm")
        # brend
        d.ellipse([60, 138, 82, 160], fill=th["red"])
        txt(d, (96, 149), "Tilmochbek", font(F_X, 50), th["ink"], "lm")
        # pastki qism
        txt(d, (W / 2, 1640), self.kanal, font(F_X, 46), th["ink"], "mm")
        if self.credit:
            txt(d, (W / 2, 1700), self.credit, font(F_M, 30), th["mute"], "mm")
        # progress
        d.rounded_rectangle([60, 1800, W - 60, 1808], 4, fill=th["card2"])
        d.rounded_rectangle([60, 1800, 60 + (W - 120) * min(1, gt / total), 1808], 4, fill=th["red"])
        return im.convert("RGB")


CHHEIGHT = CHH


def end_frame(lay, t, kanal):
    th = lay.th
    im = lay.bg.copy()
    d = ImageDraw.Draw(im)

    def a(t0, dur=0.5):
        return ease((t - t0) / dur)
    k = a(0.0)
    d.ellipse([W / 2 - 220, 330, W / 2 - 198, 352], fill=th["red"])
    txt(d, (W / 2 - 180, 341), "Tilmochbek", font(F_X, 58), th["ink"], "lm")
    y = 640
    for i, (s, f, col) in enumerate((("Butun darsni", font(F_X, 130), th["ink"]), ("o'zbekcha eshit.", font(F_I, 140), th["red"]))):
        kk = a(0.2 + 0.2 * i)
        lay2 = Image.new("RGBA", (W, 220), (0, 0, 0, 0))
        ImageDraw.Draw(lay2).text((W / 2, 110), s, font=fit_font(f.path, s, f.size, W - 100), fill=col + (int(255 * kk),), anchor="mm")
        im.paste(lay2, (0, int(y + i * 190 - 110 + (1 - kk) * 50)), lay2)
    kk = a(0.9)
    if kk > 0:
        lay2 = Image.new("RGBA", (W, 260), (0, 0, 0, 0))
        dd = ImageDraw.Draw(lay2)
        al = int(255 * kk)
        dd.text((W / 2, 40), "Telegram kanalimizda", font=font(F_S, 52), fill=th["mute"] + (al,), anchor="mm")
        w = font(F_X, 84).getlength(kanal) + 90
        dd.rounded_rectangle([W / 2 - w / 2, 110, W / 2 + w / 2, 230], 60, fill=th["card2"] + (al,))
        dd.text((W / 2, 170), kanal, font=font(F_X, 84), fill=th["ink"] + (al,), anchor="mm")
        im.paste(lay2, (0, 1000), lay2)
    kk = a(1.4)
    if kk > 0:
        sc = 1 + 0.04 * math.sin(t * 6)
        f = font(F_X, int(70 * sc))
        w, h = f.getlength("Obuna bo'ling") + 150, 70 * 2
        lay2 = Image.new("RGBA", (W, 260), (0, 0, 0, 0))
        dd = ImageDraw.Draw(lay2)
        dd.rounded_rectangle([W / 2 - w / 2, 70, W / 2 + w / 2, 70 + h], h / 2, fill=th["red"] + (int(255 * kk),))
        dd.text((W / 2, 70 + h / 2), "Obuna bo'ling", font=f, fill=(255, 255, 255, int(255 * kk)), anchor="mm")
        im.paste(lay2, (0, 1330), lay2)
    return im


_VIG = []


def vignette():
    if not _VIG:
        g = Image.radial_gradient("L").resize((CW * 2, CHHEIGHT * 2)).crop((CW // 2, CHHEIGHT // 2, CW // 2 + CW, CHHEIGHT // 2 + CHHEIGHT))
        g = g.point(lambda v: max(0, v - 120) * 1.0)
        v = Image.new("RGBA", (CW, CHHEIGHT), (0, 0, 0, 0))
        v.putalpha(g)
        _VIG.append(v)
    return _VIG[0]


def render_scene(lay, sc, idx, total_n, t_start, total, fps, ffmpeg, src, out_mp4, th):
    dur = sc["dur"]
    n = int(math.ceil(dur * fps))
    enc = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
                            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(out_mp4)],
                           stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    clip = sc.get("klip") or [0, dur]
    t0 = float(clip[0])
    cx = float(sc.get("cx", 0.5))
    bgen = frames(ffmpeg, src, t0, dur, BW, BH, fps, cx)
    viz = sc.get("viz") or {"tur": "klip"}
    is_clip = viz.get("tur") == "klip"
    if is_clip and sc.get("parchalar"):
        agen = parts_frames(ffmpeg, src, sc["parchalar"], dur, CW, CHHEIGHT, fps)
    else:
        agen = frames(ffmpeg, src, t0, dur, CW, CHHEIGHT, fps, cx) if is_clip else None
    words = sc["words"]
    try:
        for i in range(n):
            t = i / fps
            bimg = next(bgen)
            if is_clip:
                af = next(agen)
                z = 1 + 0.06 * (t / dur)
                if z > 1:
                    w2, h2 = int(CW * z), int(CHHEIGHT * z)
                    af = af.resize((w2, h2), Image.BILINEAR).crop(((w2 - CW) // 2, (h2 - CHHEIGHT) // 2, (w2 - CW) // 2 + CW, (h2 - CHHEIGHT) // 2 + CHHEIGHT))
                aimg = af.convert("RGBA")
                aimg.alpha_composite(vignette())
                sc_ = Image.new("L", (1, CHHEIGHT), 0)
                for y in range(CHHEIGHT):
                    sc_.putpixel((0, y), int(max(0, (y - 640) / 520) * 200))
                scrim = Image.new("RGBA", (CW, CHHEIGHT), (0, 0, 0, 0))
                scrim.putalpha(sc_.resize((CW, CHHEIGHT)))
                aimg.alpha_composite(scrim)
                d = ImageDraw.Draw(aimg)
                draw_caption(d, t, words, th, 985, onvideo=True)
            else:
                aimg = Image.new("RGBA", (CW, CHHEIGHT), th["card"] + (255,))
                d = ImageDraw.Draw(aimg)
                fn = VIZ.get(viz.get("tur"), viz_sarlavha)
                vimg = Image.new("RGBA", (CW, VIZ_H), (0, 0, 0, 0))
                vd = ImageDraw.Draw(vimg)
                fn(vd, t / dur, t, dur, viz, th)
                aimg.alpha_composite(vimg, (0, 0))
                d = ImageDraw.Draw(aimg)
                d.line([(70, VIZ_H + 20), (CW - 70, VIZ_H + 20)], fill=th["card2"], width=3)
                draw_caption(d, t, words, th, 985)
            fr = lay.base(bimg.convert("RGBA"), aimg, t_start + t, t_start + t, total, intro=t / 0.28 if t < 0.28 else 1.0)
            enc.stdin.write(fr.tobytes())
    finally:
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="replace")
        enc.wait()
    if enc.returncode != 0:
        sys.exit("kodlashda xato: " + err[-500:])



# ---------------------------------------------------------------- «faqat o'zbekcha» (to'liq ekran) rejimi
class SD:
    """ImageDraw o'rami: virtual (kichik) koordinatalarni S marta kattalashtirib chizadi."""
    def __init__(self, img, S):
        self.d, self.S = ImageDraw.Draw(img), S

    def _p(self, xy):
        if isinstance(xy[0], (tuple, list)):
            return [(a * self.S, b * self.S) for a, b in xy]
        return [v * self.S for v in xy]

    def text(self, xy, s, font=None, fill=None, anchor=None, **kw):
        f = ImageFont.truetype(font.path, int(font.size * self.S)) if font is not None else None
        self.d.text(self._p(xy), s, font=f, fill=fill, anchor=anchor)

    def line(self, xy, fill=None, width=1, **kw):
        self.d.line(self._p(xy), fill=fill, width=max(1, int(width * self.S)))

    def ellipse(self, xy, fill=None, **kw):
        self.d.ellipse(self._p(xy), fill=fill)

    def rounded_rectangle(self, xy, radius=0, fill=None, **kw):
        self.d.rounded_rectangle(self._p(xy), radius * self.S, fill=fill)


SOLO_S = 1.5
SOLO_CARD = (40, 190, 1000, 1160)   # real px: x, y, w, h


def render_scene_solo(lay, sc, idx, total_n, t_start, total, fps, ffmpeg, src, out_mp4, th):
    global CW, VIZ_H
    S = SOLO_S
    X, Y, WW, HH = SOLO_CARD
    CW, VIZ_H = int(WW / S), int(HH / S)
    dur = sc["dur"]
    n = int(math.ceil(dur * fps))
    enc = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
                            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(out_mp4)],
                           stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    mask = rr_mask(WW, HH, 60)
    sh, pad = shadow_img(WW, HH, 60, th, 40, 120)
    viz = sc.get("viz") or {"tur": "klip"}
    is_clip = viz.get("tur") == "klip"
    clip = sc.get("klip") or [0, dur]
    agen = None
    if is_clip:
        parts = sc.get("parchalar") or [{"t": [clip[0], clip[0] + dur]}]
        parts = [dict(p, sigdir=True) if p.get("kesim") and p["kesim"][2] / p["kesim"][3] * 1.778 < 0.62 else p for p in parts]
        agen = parts_frames(ffmpeg, src, parts, dur, WW, HH, fps)
    words = sc["words"]
    try:
        for i in range(n):
            t = i / fps
            im = lay.bg.copy().convert("RGBA")
            ky = Y - int(6 * math.sin(2 * math.pi * t / 3.2))
            im.alpha_composite(sh, (X - pad, ky - pad + 22))
            if is_clip:
                card = next(agen).convert("RGBA")
            else:
                card = Image.new("RGBA", (WW, HH), th["card"] + (255,))
                fn = VIZ.get(viz.get("tur"), viz_sarlavha)
                fn(SD(card, S), t / dur, t, dur, viz, th)
            im.paste(card, (X, ky), mask)
            sd = SD(im, S)
            gt = t_start + t
            im2 = ImageDraw.Draw(im)
            # yuqori qism: progress, brend
            im2.rounded_rectangle([60, 70, W - 60, 78], 4, fill=th["card2"])
            im2.rounded_rectangle([60, 70, 60 + (W - 120) * min(1, gt / total), 78], 4, fill=th["red"])
            im2.ellipse([60, 118, 82, 140], fill=th["red"])
            im2.text((96, 129), "Tilmochbek  ·  O'zbekcha", font=font(F_X, 44), fill=th["ink"], anchor="lm")
            # subtitr kartadan pastda
            draw_caption(sd, t, words, th, 1465 / S, cw=W / S, onvideo=False)
            # pastki yozuvlar
            if lay.credit:
                im2.text((W / 2, 1650), lay.credit, font=font(F_M, 28), fill=th["mute"], anchor="mm")
            enc.stdin.write(im.convert("RGB").tobytes())
    finally:
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="replace")
        enc.wait()
    if enc.returncode != 0:
        sys.exit("kodlashda xato: " + err[-500:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec", nargs="?", default="")
    ap.add_argument("--hammasi", action="store_true", help="Kutubxona\\*\\reels\\*.json dagi hamma ssenariyni (chiqishi yo'qlarini) yasaydi")
    ap.add_argument("--tema", choices=list(THEMES))
    ap.add_argument("--ovozsiz", action="store_true")
    ap.add_argument("--sahna", type=int, default=0)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--chiqish", default="")
    ap.add_argument("--faqat-ovoz", action="store_true", help="faqat ovozni yozib keshlaydi (video yuklamaydi)")
    ap.add_argument("--manba", default="", help="tayyor video fayl (yuklamasdan)")
    ap.add_argument("--faqat-yuklash", action="store_true", help="faqat asl videoni paket papkasiga yuklaydi (manba.mp4)")
    ap.add_argument("--yolgiz", action="store_true", help="faqat «O'zbekcha» kartasi, butun ekranda (Asl video kartasi yo'q)")
    ap.add_argument("--toza", action="store_true", help="oraliq sahna fayllarini qayta chizish")
    a = ap.parse_args()
    if a.hammasi:
        base = out_dir().parent / "Kutubxona"
        specs = sorted(base.glob("*/reels/*.json"))
        if not specs:
            sys.exit(f"Ssenariy topilmadi: {base}\\*\\reels\\*.json")
        for sp in specs:
            sj = json.loads(sp.read_text(encoding="utf-8"))
            nm = (sj.get("nom") or sp.stem) + ("_ozbekcha" if (a.yolgiz or sj.get("rejim") == "yolgiz") else "")
            if a.faqat_yuklash and (sp.parent.parent / "manba.mp4").exists():
                print(f"Video bor: {sp.parent.parent.name}")
                continue
            if not a.faqat_yuklash and (out_dir() / f"{nm}.mp4").exists() and not a.toza:
                print(f"Tayyor, o'tkazib yuborildi: {nm}")
                continue
            print("=" * 60, "\n", sp.parent.parent.name, "/", sp.name)
            cmd = [sys.executable, str(Path(__file__).resolve()), str(sp), "--fps", str(a.fps)]
            if a.tema:
                cmd += ["--tema", a.tema]
            if a.ovozsiz:
                cmd.append("--ovozsiz")
            if a.faqat_yuklash:
                cmd.append("--faqat-yuklash")
            r = subprocess.run(cmd)
            if r.returncode != 0:
                print("  ! bajarilmadi:", sp.name)
        return
    if not a.spec:
        ap.error("ssenariy fayli yoki --hammasi kerak")
    spec_p = Path(a.spec).resolve()
    spec = json.loads(spec_p.read_text(encoding="utf-8"))
    if spec.get("rejim") == "yolgiz":
        a.yolgiz = True
    th = THEMES[a.tema or spec.get("tema", "dark")]
    name = spec.get("nom") or spec_p.stem
    work = spec_p.parent / f"_{spec_p.stem}_ish"
    work.mkdir(exist_ok=True)
    cache = work / "ovoz"
    cache.mkdir(exist_ok=True)
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    # manba
    src = a.manba or spec.get("manba") or ""
    pack_dir = spec_p.parent.parent
    for cand in (pack_dir / "manba.mp4", work / "manba.mp4"):
        if (not src or not Path(src).exists()) and cand.exists():
            src = str(cand)
    if not a.faqat_ovoz and (not src or not Path(src).exists()):
        src = str(pack_dir / "manba.mp4")
        if not Path(src).exists():
            url = spec.get("url")
            if not url:
                sys.exit("Spec'da 'manba' (fayl) yoki 'url' bo'lishi kerak.")
            sys.path.insert(0, str(ROOT / "kontent"))
            import dublyaj
            print("YouTube videoni yuklayapman...")
            got = dublyaj.download_video(url, work)
            if Path(got) != Path(src):
                shutil.copy(got, src)
    if a.faqat_yuklash:
        print("Asl video tayyor:", src, f"({Path(src).stat().st_size/1e6:.0f} MB)")
        return
    key = "" if a.ovozsiz else get_key()
    if not a.ovozsiz and not key:
        sys.exit("ElevenLabs kaliti topilmadi (.env da ELEVENLABS_API_KEY yoki sources\\brend\\elevenlabs_key.txt).")
    voice = spec.get("ovoz_id") or os.environ.get("ELEVENLABS_VOICE_ID") or "PeOPTWWFZPTZROSwEKoV"
    scenes = spec["sahnalar"]
    t = 0.0
    wavs = []
    for i, sc in enumerate(scenes):
        print(f"[{i+1}/{len(scenes)}] ovoz: {sc['matn'][:60]}")
        mp3, d, w = make_voice(key, voice, sc["matn"], cache, ffprobe, silent=a.ovozsiz, vs=spec.get("ovoz_sozlama"))
        sc["audio"], sc["words"], sc["dur"] = mp3, w, d + PAD
        sc["t0"] = t
        t += sc["dur"]
    end_sec = END_SEC
    end_audio = None
    if spec.get("oxir_matn"):
        print("oxirgi kadr ovozi")
        end_audio, ed, ew = make_voice(key, voice, spec["oxir_matn"], cache, ffprobe, silent=a.ovozsiz, vs=spec.get("ovoz_sozlama"))
        end_sec = max(END_SEC, ed + 1.0)
    total = t + end_sec
    if a.faqat_ovoz:
        print(f"Ovoz tayyor: {t:.1f}s + oxirgi kadr {end_sec:.1f}s = {total:.1f}s")
        return
    kanal = spec.get("kanal") or "@tilmochbek"
    lay = Layout(th, kanal, spec.get("credit", ""))
    segs = []
    for i, sc in enumerate(scenes):
        seg = work / f"sahna_{i+1:02d}_{a.fps}_{'l' if th is THEMES['light'] else 'd'}{'s' if a.yolgiz else ''}.mp4"
        segs.append(seg)
        if a.sahna and a.sahna != i + 1:
            continue
        if seg.exists() and not a.toza and not a.sahna:
            print(f"[{i+1}] tayyor (o'tkazib yuborildi)")
            continue
        print(f"[{i+1}/{len(scenes)}] chizyapman ({sc['dur']:.1f}s)")
        (render_scene_solo if a.yolgiz else render_scene)(lay, sc, i, len(scenes), sc["t0"], total, a.fps, ffmpeg, src, seg, th)
    if a.sahna:
        print("Sahna tayyor:", segs[a.sahna - 1])
        return
    endseg = work / f"oxir_{int(end_sec*10)}_{a.fps}_{'l' if th is THEMES['light'] else 'd'}.mp4"
    if not endseg.exists() or a.toza:
        enc = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(a.fps), "-i", "-",
                                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(endseg)], stdin=subprocess.PIPE)
        for i in range(int(end_sec * a.fps)):
            enc.stdin.write(end_frame(lay, i / a.fps, kanal).tobytes())
        enc.stdin.close()
        enc.wait()
    # video ro'yxati
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in segs + [endseg]), encoding="utf-8")
    vid = work / "video_jim.mp4"
    run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(vid)], "video birlashtirish")
    # audio
    parts = []
    for i, sc in enumerate(scenes):
        w = work / f"a_{i+1:02d}.wav"
        run([ffmpeg, "-y", "-v", "error", "-i", str(sc["audio"]), "-af", f"apad=pad_dur={PAD}", "-t", f"{sc['dur']:.3f}", "-ar", "44100", "-ac", "2", str(w)], "audio")
        parts.append(w)
    tail = work / "a_end.wav"
    if end_audio:
        run([ffmpeg, "-y", "-v", "error", "-i", str(end_audio), "-af", f"adelay=400|400,apad=pad_dur={end_sec}", "-t", f"{end_sec:.3f}", "-ar", "44100", "-ac", "2", str(tail)], "audio oxiri")
    else:
        run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", str(end_sec), str(tail)], "audio oxiri")
    al = work / "alist.txt"
    al.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts + [tail]), encoding="utf-8")
    full = work / "audio.wav"
    run([ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(al), "-c", "copy", str(full)], "audio birlashtirish")
    od = Path(a.chiqish) if a.chiqish else out_dir()
    od.mkdir(parents=True, exist_ok=True)
    out = od / f"{name}{'_ozbekcha' if a.yolgiz else ''}.mp4"
    run([ffmpeg, "-y", "-v", "error", "-i", str(vid), "-i", str(full), "-c:v", "copy", "-af", "highpass=f=70,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120:makeup=2,loudnorm=I=-16:TP=-1.5:LRA=9",
         "-c:a", "aac", "-b:a", "256k", "-ar", "44100", "-shortest", "-movflags", "+faststart", str(out)], "yakuniy yig'ish")
    print("TAYYOR:", out)


if __name__ == "__main__":
    main()
