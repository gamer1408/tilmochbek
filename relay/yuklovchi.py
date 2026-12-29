#!/usr/bin/env python3
"""Tilmochbek yuklovchisi: YouTube'ni SIZNING kompyuteringiz (uy IP) orqali yuklab, serverga beradi.
Ishga tushirish: yuklovchi.bat. Kompyuter yoqiq va internetga ulangan bo'lishi kerak."""
import os, sys, re, time, base64, shutil, threading, subprocess, tempfile, hmac
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = 8765


def load_env():
    for p in (ROOT / ".env", HERE / ".env"):
        if p.exists():
            for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                ln = ln.strip()
                if ln and not ln.startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
KEY = os.environ.get("ADMIN_KEY", "").strip()
SERVER = os.environ.get("RELAY_SERVER", "https://tilmochbek-production.up.railway.app").strip().rstrip("/")
if not KEY:
    sys.exit("ADMIN_KEY .env faylida topilmadi (Railway'dagi bilan bir xil bo'lishi kerak).")

import requests, yt_dlp
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
import uvicorn

app = FastAPI()
LOCK = threading.Semaphore(3)


def ffmpeg_path():
    p = shutil.which("ffmpeg")
    if p:
        return p
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


FFMPEG = ffmpeg_path()


def check(key):
    if not hmac.compare_digest(key or "", KEY):
        raise HTTPException(403, "forbidden")


def cleanup(d):
    return BackgroundTask(shutil.rmtree, d, ignore_errors=True)


def skip_live(info, *, incomplete=False):
    return "live stream" if info.get("is_live") or info.get("live_status") == "is_upcoming" else None


def base_opts(d, fmt, out):
    return {"match_filter": skip_live, "format": fmt, "outtmpl": str(Path(d) / out), "quiet": True, "no_warnings": True, "noplaylist": True,
            "nocheckcertificate": True, "ffmpeg_location": str(Path(FFMPEG).parent),
            "js_runtimes": {"deno": {}, "node": {}}, "remote_components": ["ejs:github"]}


@app.get("/audio")
def audio(url: str, x_key: str = Header(default="")):
    check(x_key)
    with LOCK:
        d = tempfile.mkdtemp(prefix="rl_a_")
        with yt_dlp.YoutubeDL(base_opts(d, "bestaudio[ext=m4a]/bestaudio/best/worst", "raw.%(ext)s")) as y:
            info = y.extract_info(url, download=True)
        if skip_live(info):
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(422, "live stream")
        raw = next(Path(d).glob("raw.*"))
        out = Path(d) / "audio.mp3"
        subprocess.run([FFMPEG, "-y", "-i", str(raw), "-ar", "16000", "-ac", "1", "-b:a", "64k", str(out)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        title = base64.b64encode((info.get("title") or "YouTube Video").encode("utf-8")).decode()
        print(f"[audio] {info.get('title')} ({out.stat().st_size // 1024} KB)")
        return FileResponse(str(out), media_type="audio/mpeg", background=cleanup(d),
                            headers={"X-Title-B64": title, "X-Duration": str(info.get("duration") or 0),
                                     "X-Thumb": info.get("thumbnail") or ""})


@app.get("/video")
def video(url: str, x_key: str = Header(default="")):
    check(x_key)
    with LOCK:
        d = tempfile.mkdtemp(prefix="rl_v_")
        fmt = "bestvideo[ext=mp4][height<=720]+bestaudio[ext=m4a]/bestvideo[ext=mp4]/best[height<=720]/best[ext=mp4]/best"
        with yt_dlp.YoutubeDL(base_opts(d, fmt, "raw.%(ext)s")) as y:
            y.download([url])
        raw = next(Path(d).glob("raw.*"))
        out = Path(d) / "video.mp4"
        r = subprocess.run([FFMPEG, "-y", "-i", str(raw), "-c:v", "copy", "-c:a", "aac", str(out)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0 or not out.exists():
            subprocess.run([FFMPEG, "-y", "-i", str(raw), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(out)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print(f"[video] {out.stat().st_size // 1024 // 1024} MB")
        return FileResponse(str(out), media_type="video/mp4", background=cleanup(d))


@app.get("/info")
def info_only(url: str, x_key: str = Header(default="")):
    check(x_key)
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 10,
                           "js_runtimes": {"deno": {}, "node": {}}, "remote_components": ["ejs:github"]}) as y:
        info = y.extract_info(url, download=False, process=False) or {}
    return {"duration": info.get("duration") or 0}


@app.get("/ping")
def ping():
    return {"ok": True}


def tunnel_and_register():
    exe = ROOT / "cloudflared.exe"
    cmd = [str(exe) if exe.exists() else "cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://localhost:{PORT}"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="ignore")
    url = None
    for line in proc.stdout:
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
        if m:
            url = m.group(0)
            break
    if not url:
        print("Tunnel manzili olinmadi.")
        proc.kill()
        os._exit(1)  # relay_247.bat qayta ishga tushiradi
    print("Tunnel:", url)

    def drain():
        for _ in proc.stdout:
            pass
    threading.Thread(target=drain, daemon=True).start()
    ok_before = False
    while proc.poll() is None:
        try:
            r = requests.post(f"{SERVER}/api/relay/register", json={"url": url}, headers={"X-Key": KEY}, timeout=20)
            ok = r.status_code == 200
            if ok != ok_before:
                print("Serverga ulandi: OK" if ok else f"Serverga ulanmadi (HTTP {r.status_code}). ADMIN_KEY ni tekshiring.")
                ok_before = ok
        except Exception as e:
            if ok_before:
                print("Server bilan aloqa uzildi:", e)
            ok_before = False
        time.sleep(45)
    print("Tunnel yopildi.")
    os._exit(1)


def purge_old():
    for p in Path(tempfile.gettempdir()).glob("rl_[av]_*"):
        if time.time() - p.stat().st_mtime > 3600:
            shutil.rmtree(p, ignore_errors=True)


def purge_loop():
    while True:
        try:
            purge_old()
        except OSError:
            pass
        time.sleep(1800)


if __name__ == "__main__":
    threading.Thread(target=purge_loop, daemon=True).start()
    threading.Thread(target=tunnel_and_register, daemon=True).start()
    print("Yuklovchi ishlayapti. Bu oynani YOPMANG. To'xtatish: Ctrl+C.")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
