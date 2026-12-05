"""Cover rasm yasash (Telegram post va Instagram reel muqovasi).
Uslub: qog'oz teksturali krem fon, qalin serif sarlavha, qizil urg'u, o'zbekcha geometrik naqsh (sakkiz qirrali yulduz).
Faqat bizning shriftlar, ranglar va logotip: uchinchi tomon kadrlari ishlatilmaydi."""
import math
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageChops, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "reels" / "assets"
F_HEAD = ASSETS / "DMSerifDisplay-Regular.ttf"
F_HEAD_I = ASSETS / "DMSerifDisplay-Italic.ttf"
F_BOLD = ASSETS / "Inter-ExtraBold.otf"
F_SEMI = ASSETS / "Inter-SemiBold.otf"
LOGO = ROOT / "reels" / "logo" / "tilmochbek_logo_toliq_yorug.png"

PAPER = (239, 233, 219)      # muzqaymoq (ice-cream) krem
PAPER_HI = (247, 243, 233)
INK = (20, 20, 20)
RED = (232, 67, 46)
MUTE = (120, 112, 98)


def _font(path, size):
    try:
        return ImageFont.truetype(str(path), size)
    except Exception:
        return ImageFont.load_default()


# ------------------------------------------------------------------ qog'oz
def _paper(W, H, seed=7):
    rnd = random.Random(seed)
    im = Image.new("RGB", (W, H), PAPER)
    # past chastotali notekislik (qog'oz dog'lari)
    blot = Image.effect_noise((max(8, W // 24), max(8, H // 24)), 5).resize((W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(14))
    im = ImageChops.add(im, Image.merge("RGB", (blot, blot, blot)), scale=1, offset=-128)
    # mayda don
    grain = Image.effect_noise((W, H), 5)
    im = ImageChops.add(im, Image.merge("RGB", (grain, grain, grain)), scale=1, offset=-128)
    # tolalar
    fib = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(fib)
    for _ in range(int(W * H / 9000)):
        x, y = rnd.randrange(W), rnd.randrange(H)
        a, ln = rnd.uniform(0, math.tau), rnd.uniform(8, 26)
        tone = (110, 98, 78, rnd.randrange(14, 30)) if rnd.random() < .6 else (255, 253, 246, rnd.randrange(30, 60))
        d.line([(x, y), (x + ln * math.cos(a), y + ln * math.sin(a))], fill=tone, width=1)
    im = Image.alpha_composite(im.convert("RGBA"), fib).convert("RGB")
    # chetlarda salgina qorayish
    vg = Image.radial_gradient("L").resize((W, H), Image.BICUBIC)
    vg = vg.point(lambda v: int(max(0, v - 150) * 0.22))
    dark = Image.new("RGB", (W, H), (96, 84, 60))
    return Image.composite(dark, im, vg)


# ------------------------------------------------------------------ naqsh
def _sq(cx, cy, R, rot):
    return [(cx + R * math.cos(math.radians(rot + 90 * i)), cy + R * math.sin(math.radians(rot + 90 * i))) for i in range(4)]


def _star(cx, cy, R, rot=-90, ratio=0.7654):
    pts = []
    for i in range(16):
        a = math.radians(rot + i * 22.5)
        rad = R if i % 2 == 0 else R * ratio
        pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a)))
    return pts


def _rosette(size, cx, cy, R, k=2):
    """Katta xatam (sakkiz qirrali yulduz) naqshi. k = supersampling."""
    lay = Image.new("RGBA", (size[0] * k, size[1] * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    cx, cy, R = cx * k, cy * k, R * k
    lw = max(2, int(3.2 * k))
    # tashqi halqa va nuqtalar
    d.ellipse([cx - R * 1.13, cy - R * 1.13, cx + R * 1.13, cy + R * 1.13], outline=INK + (255,), width=lw)
    for i in range(32):
        a = math.radians(i * 11.25)
        rr = R * 1.13
        d.ellipse([cx + rr * math.cos(a) - 4 * k, cy + rr * math.sin(a) - 4 * k, cx + rr * math.cos(a) + 4 * k, cy + rr * math.sin(a) + 4 * k],
                  fill=INK + (255,) if i % 2 == 0 else RED + (255,))
    # qizil yulduz
    d.polygon(_star(cx, cy, R), fill=RED + (255,))
    # ikki kvadrat konturi (to'qilgan chiziqlar)
    for rot in (-90 + 45, -90):
        d.line(_sq(cx, cy, R, rot) + [_sq(cx, cy, R, rot)[0]], fill=INK + (255,), width=lw, joint="curve")
    # ichki sakkiz burchak va kichik yulduz
    r_oct = R * 0.7654 * 0.93
    oct_pts = [(cx + r_oct * math.cos(math.radians(22.5 + i * 45)), cy + r_oct * math.sin(math.radians(22.5 + i * 45))) for i in range(8)]
    d.polygon(oct_pts, fill=PAPER_HI + (255,), outline=INK + (255,))
    d.line(oct_pts + [oct_pts[0]], fill=INK + (255,), width=lw)
    d.polygon(_star(cx, cy, R * 0.52, rot=-90), fill=INK + (255,))
    d.polygon(_star(cx, cy, R * 0.36, rot=-67.5, ratio=0.62), fill=RED + (255,))
    d.ellipse([cx - R * 0.09, cy - R * 0.09, cx + R * 0.09, cy + R * 0.09], fill=PAPER_HI + (255,))
    return lay.resize(size, Image.LANCZOS)


def _band(W, y, h=26, color=INK, alpha=200):
    """Yupqa naqsh chizig'i (kichik yulduzlar qatori)."""
    k = 3
    lay = Image.new("RGBA", (W * k, h * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    step = h * k * 1.25
    n = int(W * k / step) + 2
    for i in range(n):
        cx, cy, R = i * step + step / 2, h * k / 2, h * k * 0.40
        d.polygon(_star(cx, cy, R), outline=color + (alpha,))
        d.line(_sq(cx, cy, R, -45) + [_sq(cx, cy, R, -45)[0]], fill=color + (alpha,), width=k)
        d.line(_sq(cx, cy, R, 0) + [_sq(cx, cy, R, 0)[0]], fill=color + (alpha,), width=k)
        d.ellipse([cx - 2.5 * k, cy - 2.5 * k, cx + 2.5 * k, cy + 2.5 * k], fill=RED + (255,))
    return lay.resize((W, h), Image.LANCZOS), y


# ------------------------------------------------------------------ matn
def _tokens(headline: str, highlight: str):
    words = headline.split()
    hl = [w.lower().strip(".,!?»«\"'") for w in highlight.split()] if highlight else []
    flags = [False] * len(words)
    if hl:
        low = [w.lower().strip(".,!?»«\"'") for w in words]
        for i in range(len(words) - len(hl) + 1):
            if low[i:i + len(hl)] == hl:
                for j in range(len(hl)):
                    flags[i + j] = True
                break
    if not any(flags) and len(words) >= 3:   # urg'u topilmasa, oxirgi ikki so'z qizil
        flags[-2:] = [True, True]
    return list(zip(words, flags))


def _wrap(d, words, f_reg, f_it, max_w):
    lines, cur, cur_w = [], [], 0
    space = d.textlength(" ", font=f_reg)
    for w, red in words:
        ww = d.textlength(w, font=f_it if red else f_reg)
        if cur and cur_w + space + ww > max_w:
            lines.append(cur)
            cur, cur_w = [(w, red, ww)], ww
        else:
            cur_w = cur_w + (space if cur else 0) + ww
            cur.append((w, red, ww))
    if cur:
        lines.append(cur)
    return lines


def _spaced(d, xy, text, font, fill, track=0):
    x, y = xy
    for ch in text:
        d.text((x, y), ch, font=font, fill=fill)
        x += d.textlength(ch, font=font) + track
    return x


def _spaced_w(d, text, font, track):
    return sum(d.textlength(ch, font=font) + track for ch in text) - track


# ------------------------------------------------------------------ muhr
def _stamp(R, text, center, color=INK, seed=3):
    """Rezina muhr: ikki halqa, aylana bo'ylab yozuv, markazda belgi. Siyoh notekis bosilgandek."""
    k = 3
    S = int(R * 2 * k + 40)
    lay = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    c = S / 2
    r = R * k
    d.ellipse([c - r, c - r, c + r, c + r], outline=color + (255,), width=int(4 * k))
    d.ellipse([c - r * 0.97 + 6 * k, c - r * 0.97 + 6 * k, c + r * 0.97 - 6 * k, c + r * 0.97 - 6 * k], outline=color + (255,), width=int(1.4 * k))
    d.ellipse([c - r * 0.58, c - r * 0.58, c + r * 0.58, c + r * 0.58], outline=color + (255,), width=int(2 * k))
    f = _font(F_BOLD, int(r * 0.20))
    n = len(text)
    span = 360.0
    for i, ch in enumerate(text):
        ang = -90 + (i + 0.5) * span / n
        cw = d.textlength(ch, font=f)
        g = Image.new("RGBA", (int(cw) + 20, int(r * 0.3)), (0, 0, 0, 0))
        ImageDraw.Draw(g).text((10, 0), ch, font=f, fill=color + (255,))
        g = g.rotate(-(ang + 90), resample=Image.BICUBIC, expand=True)
        rr = r * 0.755
        x = c + rr * math.cos(math.radians(ang)) - g.width / 2
        y = c + rr * math.sin(math.radians(ang)) - g.height / 2
        lay.alpha_composite(g, (int(x), int(y)))
    fc = _font(F_HEAD_I, int(r * 0.62))
    tw = d.textlength(center, font=fc)
    d.text((c - tw / 2, c - r * 0.40), center, font=fc, fill=color + (255,))
    # notekis siyoh: tasodifiy teshikchalar
    rnd = random.Random(seed)
    al = lay.getchannel("A")
    hole = ImageDraw.Draw(al)
    for _ in range(int(S * S / 2600)):
        x, y, s = rnd.randrange(S), rnd.randrange(S), rnd.uniform(1.2, 4.2) * k / 2
        hole.ellipse([x - s, y - s, x + s, y + s], fill=0)
    al = al.point(lambda v: int(v * 0.88))
    lay.putalpha(al)
    return lay.resize((S // k, S // k), Image.LANCZOS)


# ------------------------------------------------------------------ kompozitsiya
def _layout_text(d, headline, highlight, area_w, area_h):
    words = _tokens(headline, highlight)
    for size in range(170, 70, -4):
        f_reg, f_it = _font(F_HEAD, size), _font(F_HEAD_I, size)
        lines = _wrap(d, words, f_reg, f_it, area_w)
        lh = int(size * 1.02)
        if len(lines) * lh <= area_h and len(lines) <= 6:
            break
    return lines, f_reg, f_it, lh


def _compose(headline, highlight, tag, W=1080, H=1350, y0=0, y1=None):
    y1 = y1 or H
    M = 84
    fh = y1 - y0
    im = _paper(W, H)
    d = ImageDraw.Draw(im)
    top = y0 + 218
    lines, f_reg, f_it, lh = _layout_text(d, headline, highlight, W - 2 * M, int(fh * 0.45))
    head_bottom = top + len(lines) * lh

    # naqsh: sarlavha ostida qoladigan eng katta o'lcham
    R = min(int(fh * 0.235), int((y1 - head_bottom - 8) / 2.08))
    R = max(R, 150)
    cx, cy = W - int(R * 0.85), y1 - int(R * 0.95)
    ros = _rosette((W, H), cx, cy, R)
    im = Image.alpha_composite(im.convert("RGBA"), ros)
    # muhr: yulduzning chap-yuqori qismida, biroz qiyshiq
    st = _stamp(int(R * 0.40), "O'ZBEKCHA OVOZDA * DUBLYAJ * ", "TB", seed=5).rotate(-14, resample=Image.BICUBIC, expand=True)
    im.alpha_composite(st, (int(cx - R * 1.02 - st.width * 0.1), int(cy - R * 1.02 - st.height * 0.05)))
    im = im.convert("RGB")
    d = ImageDraw.Draw(im)

    # sarlavha usti: logotip, teg, qo'sh chiziq
    if LOGO.exists():
        lg = Image.open(LOGO).convert("RGBA")
        lw = 330
        lg = lg.resize((lw, int(lg.height * lw / lg.width)), Image.LANCZOS)
        im.paste(lg, (M, y0 + 70), lg)
        d = ImageDraw.Draw(im)
    f_tag, track = _font(F_SEMI, 27), 2.2
    tg = (tag or "YouTube'da bor, o'zbekchada yo'q").upper()
    tw = _spaced_w(d, tg, f_tag, track)
    if tw > W - 2 * M - 360:
        f_tag, track = _font(F_SEMI, 22), 1.6
        tw = _spaced_w(d, tg, f_tag, track)
    d.ellipse([W - M - tw - 30, y0 + 94, W - M - tw - 14, y0 + 110], fill=RED)
    _spaced(d, (W - M - tw, y0 + 84), tg, f_tag, INK, track)
    d.line([(M, y0 + 150), (W - M, y0 + 150)], fill=INK, width=3)
    d.line([(M, y0 + 158), (W - M, y0 + 158)], fill=INK, width=1)

    # sarlavha
    y = top
    for line in lines:
        x = M
        for w, red, ww in line:
            d.text((x, y), w, font=f_it if red else f_reg, fill=RED if red else INK)
            x += ww + d.textlength(" ", font=f_reg)
        y += lh

    # pastki chap: tugma va qo'l
    by = y1 - 232
    f_btn = _font(F_BOLD, 40)
    label = "O'zbekcha eshit"
    bw = int(d.textlength(label, font=f_btn)) + 138
    d.rounded_rectangle([M, by, M + bw, by + 92], radius=46, fill=INK)
    d.polygon([(M + 40, by + 27), (M + 40, by + 65), (M + 73, by + 46)], fill=RED)
    d.text((M + 96, by + 21), label, font=f_btn, fill=PAPER_HI)
    d.text((M + 4, by + 118), "@tilmoch_bek_bot", font=_font(F_SEMI, 28), fill=MUTE)
    return im, head_bottom


def make_covers(headline: str, highlight: str, tag: str, out_dir: Path):
    """cover_post.png (1080x1350) va cover_reel.png (1080x1920; asosiy qism markaziy 3:4 kadrda)."""
    out_dir = Path(out_dir)
    post, _ = _compose(headline, highlight, tag)
    post.save(out_dir / "cover_post.png")
    reel, _ = _compose(headline, highlight, tag, W=1080, H=1920, y0=240, y1=1680)
    # reelning yuqori/pastki qismiga naqsh chizig'i
    for yy in (96, 1920 - 96 - 26):
        band, y = _band(1080, yy)
        reel.paste(band, (0, y), band)
    reel.save(out_dir / "cover_reel.png")
    return out_dir / "cover_post.png"


if __name__ == "__main__":
    import sys
    make_covers(sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4]))
