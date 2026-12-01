#!/usr/bin/env python3
"""1-Reels to'liq yig'ish: [animatsiya boshi 29s] + [sizning dars parchangiz shablonda] + [CTA 8s].

    python reel01_yigish.py "dars_parcha.mp4" --manba "Manba: kanal nomi, litsenziya CC BY"
Dars parchasi: 10-20 soniya, allaqachon o'zbekcha dublyaj qilingan (Tilmochbek bot natijasi). Avval ovoz_qosh.py ni bir marta ishga tushiring (ElevenLabs ovozi).
Natija: dars_parcha_REEL01.mp4  (1080x1920, ~50 soniya)
"""
import sys, os, shutil, subprocess, argparse, tempfile, json
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reels_yasash as ry


def has_audio(ffprobe, p):
    out = subprocess.check_output([ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(p)], text=True)
    return bool(out.strip())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clip")
    ap.add_argument("--manba", default="Manba va litsenziyani shu yerga yozing.")
    ap.add_argument("--max-clip", type=float, default=25.0)
    ap.add_argument("--out")
    a = ap.parse_args()
    clip = Path(a.clip.strip('"'))
    if not clip.exists():
        sys.exit(f"Video topilmadi: {clip}")
    A, C = HERE / "reel01" / "reel01_A.mp4", HERE / "reel01" / "reel01_C.mp4"
    for k, f in (("A", A), ("C", C)):
        ov = f.with_name(f"reel01_{k}_ovoz.mp4")
        if ov.exists():
            if k == "A": A = ov
            else: C = ov
            print("Ovozli variant ishlatildi:", ov.name)
            continue
        if not f.exists():
            sys.exit(f"Topilmadi: {f}")
    ffmpeg, ffprobe = ry.find_tool("ffmpeg"), ry.find_tool("ffprobe")
    tmp = Path(tempfile.mkdtemp(prefix="reel01_"))
    try:
        mid = tmp / "mid.mp4"
        r = subprocess.run([sys.executable, str(HERE / "reels_yasash.py"), str(clip),
                            "--h1", "Inglizcha dars,", "--h2", "o'zbekcha ovozda.", "--sub", "Eshiting va solishtiring",
                            "--note", a.manba, "--cta", "Havolani botga yuboring", "--num", "01",
                            "--max", str(a.max_clip), "--out", str(mid)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            sys.exit("Parcha shablonda yig'ilmadi:\n" + (r.stderr or r.stdout)[-600:])
        parts = [A, mid, C]
        durs = []
        for p in parts:
            o = subprocess.check_output([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)], text=True)
            durs.append(float(o.strip()))
        cmd = [ffmpeg, "-y"]
        for p in parts:
            cmd += ["-i", str(p)]
        extra, fc, labels = [], [], ""
        n_in = len(parts)
        for i, p in enumerate(parts):
            fc.append(f"[{i}:v]scale=1080:1920,setsar=1,fps=30,format=yuv420p[v{i}]")
            if has_audio(ffprobe, p):
                fc.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo[a{i}]")
            else:
                cmd += ["-f", "lavfi", "-t", f"{durs[i]:.2f}", "-i", "anullsrc=r=44100:cl=stereo"]
                fc.append(f"[{n_in}:a]aformat=channel_layouts=stereo[a{i}]")
                n_in += 1
            labels += f"[v{i}][a{i}]"
        fc.append(f"{labels}concat=n={len(parts)}:v=1:a=1[v][a]")
        out = Path(a.out) if a.out else clip.with_name(clip.stem + "_REEL01.mp4")
        cmd += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-crf", "18", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            sys.exit("Yig'ishda xato:\n" + r.stderr[-800:])
        print("TAYYOR:", out, f"({sum(durs):.0f} soniya)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
