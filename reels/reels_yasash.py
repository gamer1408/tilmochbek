#!/usr/bin/env python3
"""Tilmochbek Reels yasagich: sizning videongizni minimalist shablonga joylaydi (1080x1920).

Ishlatish:
    python reels_yasash.py "video.mp4"
    python reels_yasash.py "video.mp4" --h1 "Eng yaxshi darslar" --h2 "inglizcha." --sub "Siz esa tushunmayapsizmi?" --cta "Izohga DARS deb yozing"
Faqat video yo'lini bering: qolgan matnlar so'raladi (Enter = standart). Natija: video yonida *_reels.mp4
"""
import os, sys, shutil, subprocess, argparse, tempfile, json
from pathlib import Path

HERE = Path(__file__).resolve().parent
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("Pillow o'rnatilmoqda...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pillow"])
    from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
PAPER, INK, RED, GREY, FRAME = (238, 234, 224), (18, 18, 18), (239, 75, 56), (138, 133, 122), (228, 223, 210)
FONT_X = str(HERE / "assets" / "Inter-ExtraBold.otf")
FONT_S = str(HERE / "assets" / "Inter-SemiBold.otf")
FONT_M = str(HERE / "assets" / "Inter-Medium.otf")


def find_tool(name):
    p = os.environ.get(name.upper() + "_PATH")
    if p and Path(p).exists():
        return p
    p = shutil.which(name)
    if p:
        return p
    try:
        sys.path.insert(0, str(HERE.parent))
        from backend.config import FFMPEG_PATH  # the project's own ffmpeg location
        cand = FFMPEG_PATH if name == "ffmpeg" else str(FFMPEG_PATH).replace("ffmpeg", "ffprobe")
        if Path(cand).exists() or shutil.which(cand):
            return cand
    except Exception:
        pass
    sys.exit(f"{name} topilmadi. ffmpeg o'rnatilganini tekshiring.")


def font(path, size):
    return ImageFont.truetype(path, size)


def fit(draw, text, path, size, max_w):
    while size > 20 and draw.textlength(text, font=font(path, size)) > max_w:
        size -= 2
    return font(path, size), size


def spaced(draw, xy, text, f, fill, tracking):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=f, fill=fill)
        x += draw.textlength(ch, font=f) + tracking


def spaced_width(draw, text, f, tracking):
    return sum(draw.textlength(c, font=f) + tracking for c in text)


def stroke_img(w, h, idx=1):
    im = Image.open(HERE / "assets" / f"stroke{idx}.png").convert("RGBA")
    im = im.crop(im.getbbox())
    return im.resize((int(w), int(h)), Image.LANCZOS)


def build_layers(a, tmp):
    bg = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(bg)
    hook = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hook)
    M = 68  # side margin

    if a.video_top:
        vy, hy = 190, 840
    else:
        hy, vy = 190, 760
    FH = 540  # frame height (16:9 inside 960 wide)
    fx, fy, fw = 60, vy, 960

    # top label row
    lf = font(FONT_S, 22)
    spaced(d, (M, 88), f"DUNYO O'ZBEKCHADA  —  {a.num}", lf, GREY, 5)
    right = "AI DUBLYAJ"
    spaced(d, (W - M - spaced_width(d, right, lf, 5), 88), right, lf, GREY, 5)

    # hook block (fading layer)
    y = hy
    maxw = W - 2 * M
    f1, s1 = fit(hd, a.h1, FONT_X, 112, maxw)
    hd.text((M, y), a.h1, font=f1, fill=INK)
    y += int(s1 * 1.08)
    f2, s2 = fit(hd, a.h2, FONT_X, 128, maxw)
    tw = hd.textlength(a.h2, font=f2)
    hook.alpha_composite(stroke_img(tw + 50, s2 * 0.62, 1), (M - 22, y + int(s2 * 0.40)))
    hd.text((M, y), a.h2, font=f2, fill=INK)
    y += int(s2 * 1.22)
    if a.sub:
        f3, s3 = fit(hd, a.sub, FONT_X, 62, maxw)
        hd.text((M, y + 14), a.sub, font=f3, fill=RED)

    # video plate + note
    d.rounded_rectangle((fx, fy, fx + fw, fy + FH), radius=6, fill=FRAME, outline=(200, 195, 184), width=2)
    if a.note:
        nf = font(FONT_M, 30)
        lines, cur = [], ""
        for wd in a.note.split():
            t = (cur + " " + wd).strip()
            if d.textlength(t, font=nf) > W - 2 * M:
                lines.append(cur)
                cur = wd
            else:
                cur = t
        if cur:
            lines.append(cur)
        yy = fy + FH + 40
        d.line((M, yy, W - M, yy), fill=(205, 200, 189), width=2)
        for ln in lines[:3]:
            d.text((M, yy + 28), ln, font=nf, fill=(59, 58, 54))
            yy += 46

    # CTA strip with brush stroke
    cy = 1500
    bg = bg.convert("RGBA")
    bg.alpha_composite(stroke_img(W + 40, 168, 2), (-20, cy))
    d = ImageDraw.Draw(bg)
    cf, _ = fit(d, a.cta, FONT_X, 56, W - 2 * M)
    d.text((M, cy + 58), a.cta, font=cf, fill=(255, 255, 255))

    # footer: mark + wordmark + series label
    mk = Image.open(HERE / "logo" / "tilmochbek_belgi.png").convert("RGBA").resize((56, 56), Image.LANCZOS)
    bg.alpha_composite(mk, (M, 1790))
    d = ImageDraw.Draw(bg)
    d.text((M + 74, 1796), "tilmochbek", font=font(FONT_X, 40), fill=INK)
    sf = font(FONT_S, 22)
    series = "BILIM KO'PRIGI"
    spaced(d, (W - M - spaced_width(d, series, sf, 5), 1806), series, sf, GREY, 5)

    bgp, hkp = tmp / "bg.png", tmp / "hook.png"
    bg.convert("RGB").save(bgp)
    hook.save(hkp)
    return bgp, hkp, (fx, fy, fw, FH)


def duration(ffprobe, path):
    try:
        out = subprocess.check_output([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)])
        return float(json.loads(out)["format"]["duration"])
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser(description="Tilmochbek Reels yasagich")
    ap.add_argument("video")
    ap.add_argument("--h1")
    ap.add_argument("--h2")
    ap.add_argument("--sub")
    ap.add_argument("--note")
    ap.add_argument("--cta")
    ap.add_argument("--num")
    ap.add_argument("--video-top", action="store_true", help="video tepada, matn pastda")
    ap.add_argument("--max", type=float, default=60.0, help="maksimal uzunlik (soniya)")
    ap.add_argument("--out")
    a = ap.parse_args()
    vid = Path(a.video.strip('"'))
    if not vid.exists():
        sys.exit(f"Video topilmadi: {vid}")

    def ask(val, label, default):
        if val is not None:
            return val
        if sys.stdin.isatty():
            r = input(f"{label} [{default}]: ").strip()
            return r or default
        return default

    a.h1 = ask(a.h1, "1-qator (qora)", "Eng yaxshi darslar")
    a.h2 = ask(a.h2, "2-qator (qizil iz ustida)", "inglizcha.")
    a.sub = ask(a.sub, "3-qator (qizil)", "Siz esa tushunmayapsizmi?")
    a.note = ask(a.note, "Video tagidagi izoh", "O'zbekcha ovozda. Birinchi video bepul.")
    a.cta = ask(a.cta, "CTA tasma", "Izohga DARS deb yozing")
    a.num = ask(a.num, "Raqam", "01")

    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    tmp = Path(tempfile.mkdtemp(prefix="reels_"))
    try:
        bgp, hkp, (fx, fy, fw, fh) = build_layers(a, tmp)
        dur = min(duration(ffprobe, vid) or a.max, a.max)
        out = Path(a.out) if a.out else vid.with_name(vid.stem + "_reels.mp4")
        fc = (f"[1:v]format=rgba,fade=t=in:st=0.25:d=0.6:alpha=1[hk];"
              f"[2:v]scale={fw}:{fh}:force_original_aspect_ratio=decrease,setsar=1[vd];"
              f"[0:v][vd]overlay=x={fx}+({fw}-w)/2:y={fy}+({fh}-h)/2:shortest=1[b1];"
              f"[b1][hk]overlay=0:0:shortest=1[out]")
        cmd = [ffmpeg, "-y", "-loop", "1", "-i", str(bgp), "-loop", "1", "-i", str(hkp), "-i", str(vid),
               "-filter_complex", fc, "-map", "[out]", "-map", "2:a?", "-t", f"{dur:.2f}", "-r", "30",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "veryfast",
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            sys.exit("ffmpeg xatosi:\n" + r.stderr[-800:])
        print("TAYYOR:", out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
