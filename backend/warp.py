"""Ixtiyoriy: YouTube'dan yuklashni Cloudflare WARP orqali o'tkazish (WARP_ENABLE=1).
Ishlamasa bot avvalgidek davom etadi: avval relay (noutbuk), keyin to'g'ridan-to'g'ri."""
import os
import re
import time
import shutil
import socket
import logging
import subprocess

from backend.config import STORAGE_DIR

logger = logging.getLogger("Tilmochbek-WARP")
PORT = 40000
PORTS = (2408, 500, 1701, 4500)   # Cloudflare WireGuard portlari: biri yopiq bo'lsa keyingisi


def tunnel_ok(port: int = PORT, host: str = "www.youtube.com", timeout: float = 8) -> bool:
    """SOCKS5 orqali YouTube'ga ulanib bo'ladimi."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(b"\x05\x01\x00")
            if s.recv(2) != b"\x05\x00":
                return False
            s.sendall(b"\x05\x01\x00\x03" + bytes([len(host)]) + host.encode() + (443).to_bytes(2, "big"))
            return s.recv(10)[:2] == b"\x05\x00"
    except OSError:
        return False


def config_for(profile: str, port: int) -> str:
    text = re.sub(r"(?m)^(Endpoint\s*=\s*.+):\d+\s*$", rf"\g<1>:{port}", profile)
    return text + f"\n[Socks5]\nBindAddress = 127.0.0.1:{PORT}\n"


def start() -> bool:
    if os.getenv("WARP_ENABLE") != "1" or os.getenv("YTDLP_PROXY"):
        return False
    wgcf, wireproxy = shutil.which("wgcf"), shutil.which("wireproxy")
    if not wgcf or not wireproxy:
        logger.warning("WARP: wgcf yoki wireproxy o'rnatilmagan")
        return False
    try:
        folder = STORAGE_DIR / "warp"
        folder.mkdir(parents=True, exist_ok=True)
        profile = folder / "wgcf-profile.conf"
        if not profile.exists():
            if not (folder / "wgcf-account.toml").exists():
                subprocess.run([wgcf, "register", "--accept-tos"], cwd=folder, check=True, timeout=60)
            subprocess.run([wgcf, "generate"], cwd=folder, check=True, timeout=60)
        for port in PORTS:
            conf = folder / "wireproxy.conf"
            conf.write_text(config_for(profile.read_text(), port))
            proc = subprocess.Popen([wireproxy, "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2)
            if proc.poll() is None and tunnel_ok():
                os.environ["YTDLP_PROXY"] = f"socks5h://127.0.0.1:{PORT}"
                logger.info(f"WARP ishlayapti (port {port})")
                return True
            proc.kill()
            proc.wait()
        logger.warning("WARP ulanmadi: hamma portlar sinaldi")
    except Exception as e:
        logger.warning(f"WARP yoqilmadi: {type(e).__name__}: {e}")
    return False
