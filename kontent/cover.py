"""Cover rasm yasash (Telegram post va Instagram reel muqovasi uchun).
Faqat bizning shrift, ranglar va logotip: uchinchi tomon kadrlari ishlatilmaydi."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT_BOLD = ROOT / "reels" / "assets" / "Inter-ExtraBold.otf"
FONT_SEMI = ROOT / "reels" / "assets" / "Inter-SemiBold.otf"
LOGO = ROOT / "reels" / "logo" / "tilmochbek_logo_toliq_qorongi.png"
INK, INK2, CREAM, RED = (18, 18, 18), (30, 30, 30), (238, 234, 224), (239, 75, 56)


def _font(path, size):
    try:
        return ImageFont.truetype(str(path), size)
    except Exception:
        return ImageFont.load_default()


def _wrap(draw, words, font, max_w):
    lines, cur = [], []
    for w in words:
        trial = cur + [w]
        if cur and draw.textlength(" ".join(x[0] for x in trial), font=font) > max_w:
            lines.append(cur)
            cur = [w]
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def _tokens(headline: str, highlight: str):
    """So'zlar ro'yxati: (so'z, qizilmi). `highlight` iborasi qizil bo'ladi."""
    words = headline.split()
    hl = [w.lower().strip(".,!?") for w in highlight.split()] if highlight else []
    flags = [False] * len(words)
    if hl:
        low = [w.lower().strip(".,!?") for w in words]
        for i in range(len(words) - len(hl) + 1):
            if low[i:i + len(hl)] == hl:
                for j in range(len(hl)):
                    flags[i + j] = True
                break
    return list(zip(words, flags))


def _art(headline, highlight, tag, W=1080, H=1350):
    im = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(im)
    # orqa fonda katta, xira "T" belgisi (logotip shakli)
    d.rectangle([W - 560, H - 700, W - 60, H - 560], fill=INK2)
    d.rectangle([W - 440, H - 560, W - 320, H - 60], fill=INK2)
    d.rectangle([W - 300, H - 560, W - 180, H - 280], fill=(52, 28, 24))
    # logotip
    if LOGO.exists():
        lg = Image.open(LOGO).convert("RGB")
        lw = 440
        lg = lg.resize((lw, int(lg.height * lw / lg.width)), Image.LANCZOS)
        im.paste(lg, (62, 64))
    # teg (pill)
    f_tag = _font(FONT_SEMI, 38)
    tw = d.textlength(tag, font=f_tag)
    y_tag = 230
    d.rounded_rectangle([80, y_tag, 80 + tw + 64, y_tag + 74], radius=37, fill=RED)
    d.text((80 + 32, y_tag + 15), tag, font=f_tag, fill=INK)
    # sarlavha: sig'adigan eng katta o'lcham
    area_w, top, bottom = W - 160, 360, H - 330
    words = _tokens(headline, highlight)
    for size in range(150, 60, -6):
        f = _font(FONT_BOLD, size)
        lines = _wrap(d, words, f, area_w)
        lh = int(size * 1.08)
        if len(lines) * lh <= bottom - top and len(lines) <= 6:
            break
    y = top + max(0, (bottom - top - len(lines) * lh) // 2)
    for line in lines:
        x = 80
        for w, red in line:
            d.text((x, y), w, font=f, fill=RED if red else CREAM)
            x += d.textlength(w + " ", font=f)
        y += lh
    # pastki "tugma"
    by = H - 250
    f_btn = _font(FONT_BOLD, 46)
    label = "O'zbekcha eshit"
    bw = d.textlength(label, font=f_btn) + 150
    d.rounded_rectangle([80, by, 80 + bw, by + 104], radius=52, fill=CREAM)
    d.polygon([(80 + 44, by + 30), (80 + 44, by + 74), (80 + 82, by + 52)], fill=RED)
    d.text((80 + 108, by + 24), label, font=f_btn, fill=INK)
    d.text((80, by + 134), "@tilmoch_bek_bot", font=_font(FONT_SEMI, 36), fill=(160, 156, 148))
    return im


def make_covers(headline: str, highlight: str, tag: str, out_dir: Path):
    """cover_post.png (1080x1350: Telegram/Instagram post) va cover_reel.png (1080x1920: reel muqovasi)."""
    out_dir = Path(out_dir)
    art = _art(headline, highlight, tag or "YouTube'da bor, o'zbekchada yo'q")
    art.save(out_dir / "cover_post.png")
    reel = Image.new("RGB", (1080, 1920), INK)
    reel.paste(art, (0, (1920 - 1350) // 2))
    reel.save(out_dir / "cover_reel.png")
    return out_dir / "cover_post.png"
