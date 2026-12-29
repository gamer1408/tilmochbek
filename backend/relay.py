"""Uy kompyuteri orqali YouTube yuklash ("relay").
YouTube bulut IP'larini to'sadi. Kompyuteringizdagi relay (relay/yuklovchi.py) uy IP'sidan yuklab beradi,
server esa uni shu yerdan oladi. Relay o'chiq bo'lsa, oddiy yuklash ishlaydi."""
import os
import time
import base64
import hmac
import logging
import urllib.parse
from pathlib import Path
from typing import Dict, Any, Optional

import requests
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from backend.config import ADMIN_KEY

logger = logging.getLogger("Tilmochbek-Relay")
router = APIRouter()
_STATE: Dict[str, Any] = {"url": "", "ts": 0.0}
ALIVE_SECONDS = 120


class RegisterBody(BaseModel):
    url: str


@router.post("/api/relay/register")
async def relay_register(body: RegisterBody, x_key: str = Header(default="")):
    if not ADMIN_KEY or not hmac.compare_digest(x_key, ADMIN_KEY):
        raise HTTPException(status_code=403, detail="forbidden")
    if not body.url.startswith("https://"):
        raise HTTPException(status_code=400, detail="bad url")
    if _STATE["url"] != body.url:
        logger.info(f"Relay ulandi: {body.url}")
    _STATE["url"], _STATE["ts"] = body.url.rstrip("/"), time.time()
    return {"ok": True}


def relay_available() -> bool:
    return bool(_STATE["url"]) and (time.time() - _STATE["ts"]) < ALIVE_SECONDS


def _get(path: str, url: str, dest: Path, timeout: int):
    full = f"{_STATE['url']}{path}?url={urllib.parse.quote(url, safe='')}"
    with requests.get(full, headers={"X-Key": ADMIN_KEY}, stream=True, timeout=(15, timeout)) as r:
        if r.status_code != 200:
            raise RuntimeError(f"relay HTTP {r.status_code}: {r.text[:200]}")
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1024 * 256):
                f.write(chunk)
        return r.headers


def fetch_duration(url: str) -> float:
    r = requests.get(f"{_STATE['url']}/info", params={"url": url}, headers={"X-Key": ADMIN_KEY}, timeout=20)
    r.raise_for_status()
    return float(r.json().get("duration") or 0)


def fetch_audio(url: str, job_dir: Path) -> Dict[str, Any]:
    job_dir.mkdir(parents=True, exist_ok=True)
    out = job_dir / "audio.mp3"
    h = _get("/audio", url, out, 300)
    title = base64.b64decode(h.get("X-Title-B64", "")).decode("utf-8", "ignore") or "YouTube Video"
    logger.info(f"Audio relay orqali olindi: {out.stat().st_size} bayt")
    return {"audio_path": str(out), "title": title, "duration": float(h.get("X-Duration", "0") or 0),
            "thumbnail": h.get("X-Thumb", ""), "url": url}


def fetch_video(url: str, job_dir: Path) -> str:
    job_dir.mkdir(parents=True, exist_ok=True)
    out = job_dir / "video.mp4"
    _get("/video", url, out, 900)
    logger.info(f"Video relay orqali olindi: {out.stat().st_size} bayt")
    return str(out)
