"""Telegram bot orqali saytga kirish (Google'siz).

Oqim: sayt token yaratadi -> foydalanuvchi bot havolasini ochadi -> botda "Tasdiqlayman" tugmasini bosadi ->
sayt (polling) token tasdiqlanganini ko'rib, JWT oladi. Token 5 daqiqa amal qiladi va bir marta ishlaydi."""
import time
import secrets
import logging
from typing import Dict, Optional

from fastapi import APIRouter, Request, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import TELEGRAM_BOT_USERNAME
from backend.db import get_db
from backend.models import User
from backend.auth import create_access_token
from backend.runtime import rate_limit

logger = logging.getLogger("Tilmochbek-TgLogin")
router = APIRouter()

TTL = 300
_tokens: Dict[str, dict] = {}   # token -> {"t": created, "user_id": int | None}


def _prune():
    now = time.time()
    for k in [k for k, v in _tokens.items() if now - v["t"] > TTL]:
        _tokens.pop(k, None)
    if len(_tokens) > 5000:  # xotira cheklovi
        for k in sorted(_tokens, key=lambda x: _tokens[x]["t"])[:1000]:
            _tokens.pop(k, None)


def is_pending(token: str) -> bool:
    v = _tokens.get(token)
    return bool(v and time.time() - v["t"] <= TTL and v["user_id"] is None)


def approve(token: str, user_id: int) -> bool:
    """Bot chaqiradi: tasdiqlangan foydalanuvchini tokenga bog'laydi."""
    if not is_pending(token):
        return False
    _tokens[token]["user_id"] = user_id
    return True


def cancel(token: str) -> None:
    _tokens.pop(token, None)


@router.post("/api/auth/tg/start")
async def tg_login_start(request: Request):
    rate_limit(request, "tglogin", 20)
    _prune()
    token = secrets.token_urlsafe(9)          # faqat [A-Za-z0-9_-]: Telegram start parametriga mos
    _tokens[token] = {"t": time.time(), "user_id": None}
    return {"token": token, "url": f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=login_{token}", "expires_in": TTL}


@router.get("/api/auth/tg/poll")
async def tg_login_poll(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    rate_limit(request, "tgpoll", 90)
    v = _tokens.get(token)
    if not v or time.time() - v["t"] > TTL:
        _tokens.pop(token, None)
        return {"status": "expired"}
    if v["user_id"] is None:
        return {"status": "pending"}
    user = (await db.execute(select(User).where(User.id == v["user_id"], User.is_active == 1))).scalar_one_or_none()
    _tokens.pop(token, None)                  # bir martalik
    if not user:
        raise HTTPException(status_code=403, detail="Hisob faol emas.")
    jwt_token = create_access_token({"sub": str(user.id), "email": user.email})
    return {"status": "ok", "access_token": jwt_token, "token_type": "bearer", "user": user.to_dict()}
