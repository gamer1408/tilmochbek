import os
import re
import html
from pathlib import Path
import uuid
import time
import json
import hmac
import asyncio
import logging
from typing import Dict, Any, Optional, Set
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse, PlainTextResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, func

from backend.config import (
    BASE_DIR, OUTPUT_DIR, TEMP_DIR, GOOGLE_CLIENT_ID, TELEGRAM_BOT_USERNAME, PUBLIC_BASE_URL, ALLOWED_ORIGINS,
    ADMIN_KEY, DEMO_LOGIN_ENABLED, PAYMENT_INFO, SUPPORT_CONTACT, FILE_TTL_HOURS,
)
from backend.models import User, DubJob, Recommendation, UserRecommendation
from backend import storage
from backend.db import init_db, get_db, get_db_context
from backend.auth import (
    create_access_token, verify_google_id_token, get_current_user_optional, get_current_user_required,
    generate_telegram_link_code,
)
from backend.pipeline.quota import (
    PLANS, QuotaError, deduct_job_credits, public_plans, get_usage, ensure_can_start, check_duration_quota, activate_plan,
)
from backend.pipeline.cache_manager import get_cached_dub
from backend.service import execute_dubbing, friendly_error
from backend.runtime import rate_limit, cleanup_loop
from backend.billing import router as billing_router, click_enabled
from backend.relay import router as relay_router
from backend.tg_login import router as tg_login_router
from backend.telegram_bot import start_telegram_bot, stop_telegram_bot

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("Tilmochbek-Backend")

from backend import yt

YOUTUBE_RE = re.compile(
    r"^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/)[\w\-]{6,}", re.IGNORECASE
)

_background: Set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Initializing Tilmochbek...")
    await init_db()
    cleanup_task = asyncio.create_task(cleanup_loop())
    await start_telegram_bot()
    yield
    logger.info("Shutting down background services...")
    cleanup_task.cancel()
    await stop_telegram_bot()


app = FastAPI(title="Tilmochbek.uz - YouTube videolarni o'zbekchaga dublyaj qilish", version="7.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Key"],
)

app.include_router(billing_router)
app.include_router(relay_router)
app.include_router(tg_login_router)

# In-memory progress tracker (finished jobs are pruned after one hour)
jobs: Dict[str, Dict[str, Any]] = {}


class DubRequest(BaseModel):
    url: str = Field(..., max_length=500)
    voice_gender: str = "male"


class GoogleAuthRequest(BaseModel):
    credential: str = Field(..., max_length=4096)


class DemoLoginRequest(BaseModel):
    name: Optional[str] = "Demo Foydalanuvchi"


class ActivatePlanRequest(BaseModel):
    plan: str
    days: Optional[int] = Field(None, ge=1, le=366)
    user_id: Optional[int] = None
    telegram_id: Optional[int] = None
    email: Optional[str] = None


def prune_jobs() -> None:
    now = time.time()
    for jid in [j for j, d in jobs.items() if d.get("status") in ("completed", "failed") and now - d.get("_ts", now) > 3600]:
        jobs.pop(jid, None)


def update_job_status(job_id: str, step: str, progress: int, status: str = "processing", **extra):
    if job_id in jobs:
        jobs[job_id].update({"step": step, "progress": progress, "status": status, **extra})


def public_job(job: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in job.items() if not k.startswith("_") and k != "user_id"}


def active_jobs_for(user_id: int) -> int:
    return sum(1 for j in jobs.values() if j.get("user_id") == user_id and j.get("status") in ("queued", "processing"))


async def run_dubbing_pipeline(job_id: str, url: str, voice_gender: str, user_id: Optional[int]):
    async def progress(step: str, pct: int, message: str):
        update_job_status(job_id, step, pct, message=message)

    try:
        user = None
        if user_id:
            async with get_db_context() as db:
                user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        result = await execute_dubbing(
            job_id=job_id, source=url, is_youtube=True, voice_gender=voice_gender, user=user, progress=progress
        )
        update_job_status(
            job_id, "Completed", 100, status="completed", video_url=result["video_url"], title=result["title"],
            duration=result["duration"], thumbnail=result["thumbnail"], segments=result["segments"],
            elapsed_time=result["elapsed"], message=f"Dublyaj {result['elapsed']:.0f} soniyada tayyor bo'ldi!",
        )
    except Exception as e:
        update_job_status(job_id, "Error", 0, status="failed", error=friendly_error(e),
                          message="Dublyaj jarayonida xatolik yuz berdi.")
    finally:
        if job_id in jobs:
            jobs[job_id]["_ts"] = time.time()


# --- HEALTH / CONFIG / SEO ---

@app.get("/api/health")
async def health():
    return {"status": "ok", "active_jobs": sum(1 for j in jobs.values() if j.get("status") in ("queued", "processing"))}


@app.get("/api/partner/stats")
async def partner_stats(db: AsyncSession = Depends(get_db)):
    """Hamkorlar waitlistidagi odamlar soni (saytda ko'rsatiladi)."""
    from backend.models import PartnerWaitlist
    n = (await db.execute(select(func.count(PartnerWaitlist.id)))).scalar() or 0
    return {"waitlist": int(n)}


@app.get("/api/config")
async def get_public_config():
    return {
        "google_client_id": "",  # Google orqali kirish o'chirilgan: faqat Telegram
        "login": "telegram",
        "telegram_bot": TELEGRAM_BOT_USERNAME,
        "platform_name": "Tilmochbek",
        "unlimited": False,
        "demo_login": DEMO_LOGIN_ENABLED,
        "click_enabled": click_enabled(),
        "plans": public_plans(),
        "payment_info": PAYMENT_INFO,
        "support_contact": SUPPORT_CONTACT,
        "file_ttl_hours": FILE_TTL_HOURS,
    }


@app.get("/api/plans")
async def get_plans():
    return {"plans": public_plans(), "payment_info": PAYMENT_INFO}


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    return f"User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /outputs/\nDisallow: /d/\nDisallow: /v/\nSitemap: {PUBLIC_BASE_URL}/sitemap.xml\n"


@app.get("/sitemap.xml")
async def sitemap():
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           f"<url><loc>{PUBLIC_BASE_URL}/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>"
           f"<url><loc>{PUBLIC_BASE_URL}/shartlar</loc></url><url><loc>{PUBLIC_BASE_URL}/maxfiylik</loc></url></urlset>")
    return PlainTextResponse(xml, media_type="application/xml")


# --- AUTH & USER ---

@app.post("/api/auth/google")
async def google_auth(req: GoogleAuthRequest, request: Request, db: AsyncSession = Depends(get_db)):
    rate_limit(request, "auth", 15)
    id_info = verify_google_id_token(req.credential)
    if not id_info:
        raise HTTPException(status_code=400, detail="Google token tasdiqlanmadi.")

    google_id = id_info.get("sub")
    email = id_info.get("email")
    full_name = id_info.get("name") or "Google Foydalanuvchi"
    avatar_url = id_info.get("picture")

    user = (await db.execute(select(User).where((User.google_id == google_id) | (User.email == email)))).scalar_one_or_none()
    if not user:
        user = User(email=email, full_name=full_name, avatar_url=avatar_url, google_id=google_id, signup_source="sayt")
        db.add(user)
    else:
        user.full_name = full_name
        if avatar_url:
            user.avatar_url = avatar_url
        if not user.google_id:
            user.google_id = google_id
    await db.commit()
    await db.refresh(user)

    token = create_access_token({"sub": str(user.id), "email": user.email})
    return {"access_token": token, "token_type": "bearer", "user": user.to_dict()}


@app.post("/api/auth/demo-login")
async def demo_login(req: DemoLoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    if not DEMO_LOGIN_ENABLED:
        raise HTTPException(status_code=404, detail="Mavjud emas.")
    rate_limit(request, "auth", 15)
    demo_email = "demo@tilmochbek.uz"
    user = (await db.execute(select(User).where(User.email == demo_email))).scalar_one_or_none()
    if not user:
        user = User(email=demo_email, full_name=req.name or "Foydalanuvchi", google_id="demo_tilmoch_12345")
        db.add(user)
        await db.commit()
        await db.refresh(user)
    token = create_access_token({"sub": str(user.id), "email": user.email})
    return {"access_token": token, "token_type": "bearer", "user": user.to_dict()}


@app.get("/api/user/me")
async def get_my_profile(user: Optional[User] = Depends(get_current_user_optional), db: AsyncSession = Depends(get_db)):
    if not user:
        return {"authenticated": False, "guest": True, "user": None, "usage": None}
    usage = await get_usage(db, user, active_jobs_for(user.id))
    from backend.pipeline.quota import PLANS, price_for, discount_active
    return {
        "authenticated": True, "guest": False, "user": user.to_dict(), "usage": usage,
        "prices": {k: price_for(user, k) for k in PLANS}, "discount_pct": discount_active(user),
        "telegram_bot": TELEGRAM_BOT_USERNAME,
        "referral_url": f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=ref_{user.id}",
    }


@app.post("/api/user/telegram-link")
async def get_telegram_link(user: User = Depends(get_current_user_required), db: AsyncSession = Depends(get_db)):
    link_code = generate_telegram_link_code()
    user.telegram_link_code = link_code
    await db.commit()
    return {"link_code": link_code, "telegram_bot_url": f"https://t.me/{TELEGRAM_BOT_USERNAME}?start={link_code}"}


@app.get("/api/user/history")
@app.get("/api/history")
async def get_user_history(user: Optional[User] = Depends(get_current_user_optional), db: AsyncSession = Depends(get_db)):
    """History of the signed-in user only (guests get an empty list: other users' videos are private)."""
    if not user:
        return {"history": [], "recommendations": []}
    stmt = (select(DubJob).where(DubJob.user_id == user.id, DubJob.status == "completed")
            .order_by(desc(DubJob.created_at)).limit(50))
    rows = (await db.execute(stmt)).scalars().all()
    rec_stmt = (select(Recommendation, UserRecommendation.created_at)
                .join(UserRecommendation, UserRecommendation.rec_id == Recommendation.id)
                .where(UserRecommendation.user_id == user.id, Recommendation.active == True)  # noqa: E712
                .order_by(desc(UserRecommendation.created_at)).limit(50))
    recs = [{"id": r.id, "title": r.title, "duration": round(r.duration or 0.0, 1), "opened_at": at.isoformat() if at else None,
             "url": f"/v/{r.id}", "download": f"/v/{r.id}/file"}
            for r, at in (await db.execute(rec_stmt)).all()]
    return {"history": [j.to_dict() for j in rows], "recommendations": recs}


@app.get("/api/top10")
async def top10_public():
    """Saytdagi TOP-10: eng ko'p ochilgan tayyor o'zbekcha darslar (hamma uchun ochiq)."""
    from backend.funnel import top10_rows
    rows = await top10_rows(10)
    return {"items": [{"id": r.id, "title": r.title, "duration": round(r.duration or 0.0, 1), "video_key": r.video_key}
                      for r in rows]}


@app.get("/api/user/payments")
async def my_payments(user: User = Depends(get_current_user_required), db: AsyncSession = Depends(get_db)):
    from backend.models import Payment
    from backend.pipeline.quota import PLANS
    rows = (await db.execute(select(Payment).where(Payment.user_id == user.id, Payment.status.in_(
        ("paid", "review", "rejected", "cancelled"))).order_by(desc(func.coalesce(Payment.paid_at, Payment.created_at))).limit(30))).scalars().all()
    return {"payments": [{"id": p.id, "plan": p.plan, "plan_name": PLANS.get(p.plan, {}).get("name", p.plan), "amount": p.amount,
                          "status": p.status, "provider": p.provider,
                          "created_at": (p.paid_at or p.created_at).isoformat() if (p.paid_at or p.created_at) else None}
                         for p in rows]}


@app.get("/api/payments/{payment_id}/status")
async def payment_status(payment_id: str, db: AsyncSession = Depends(get_db)):
    """Click'dan qaytgan sahifa uchun: to'lov holati (ID tasodifiy, faqat holat va tarif nomi qaytadi)."""
    from backend.models import Payment
    from backend.pipeline.quota import PLANS
    if not re.fullmatch(r"[\w\-]{8,40}", payment_id):
        raise HTTPException(status_code=404, detail="Topilmadi")
    p = (await db.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail="Topilmadi")
    return {"status": p.status, "plan_name": PLANS.get(p.plan, {}).get("name", p.plan)}


# --- DUBBING ---

@app.post("/api/dub")
async def start_dubbing(
    req: DubRequest, request: Request,
    user: Optional[User] = Depends(get_current_user_optional), db: AsyncSession = Depends(get_db),
):
    rate_limit(request, "dub", 6)
    url = req.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="YouTube havolasini kiriting.")
    if yt.unsupported(url):
        raise HTTPException(status_code=400, detail="Playlist va jonli efirlarni qabul qilmaymiz. Bitta video havolasini yuboring.")
    if not YOUTUBE_RE.match(url):
        raise HTTPException(status_code=400, detail="Faqat YouTube havolalari qabul qilinadi (youtube.com yoki youtu.be).")
    voice_gender = req.voice_gender.lower().strip()
    if voice_gender not in ("male", "female"):
        voice_gender = "male"

    from backend import funnel
    link_id = await funnel.log_link(user, url, "sayt") if user else None
    try:
        await ensure_can_start(db, user, active_jobs_for(user.id) if user else 0)
    except QuotaError as e:
        await funnel.update_link(link_id, "limit", error=str(e))
        raise HTTPException(status_code=402 if user else 401, detail=str(e))
    user_id = user.id
    prune_jobs()

    cached = get_cached_dub(url, voice_gender)
    if cached:
        try:
            check_duration_quota(user, cached.get("duration", 0))
        except QuotaError as e:
            await funnel.update_link(link_id, "limit", error=str(e))
            raise HTTPException(status_code=402, detail=str(e))
        job_id = uuid.uuid4().hex
        segments = cached.get("segments", [])
        cached_url = f"/d/{job_id}/video" if storage.is_remote(cached.get("output_path")) else cached.get("video_url")
        jobs[job_id] = {
            "job_id": job_id, "user_id": user_id, "status": "completed", "progress": 100, "step": "Completed",
            "title": cached.get("title", "Dubbed Video"), "duration": cached.get("duration", 0),
            "thumbnail": cached.get("thumbnail", ""), "video_url": cached_url, "segments": segments,
            "cached": True, "message": "Natija tayyor (avval dublyaj qilingan)!", "_ts": time.time(),
        }
        await deduct_job_credits(db, user_id, cached.get("duration", 0))
        db.add(DubJob(
            id=job_id, user_id=user_id, youtube_url=url, video_title=cached.get("title", "YouTube Video"),
            video_duration=cached.get("duration", 0), voice_gender=voice_gender, status="completed", progress=100,
            step="Completed", video_url=cached_url, output_path=cached.get("output_path"),
            thumbnail=cached.get("thumbnail"), segments_json=json.dumps(segments, ensure_ascii=False),
        ))
        await db.commit()
        await funnel.update_link(link_id, "cached", job_id=job_id)
        return {"job_id": job_id, "status": "completed", "cached": True}

    job_id = uuid.uuid4().hex
    jobs[job_id] = {
        "job_id": job_id, "user_id": user_id, "status": "queued", "progress": 5, "step": "Queued",
        "title": "Yuklanmoqda...", "video_url": None, "error": None, "message": "Navbatga qo'yildi...",
        "_ts": time.time(),
    }
    await funnel.update_link(link_id, "started", job_id=job_id)
    task = asyncio.create_task(run_dubbing_pipeline(job_id, url, voice_gender, user_id))
    _background.add(task)
    task.add_done_callback(_background.discard)
    return {"job_id": job_id, "status": "queued", "cached": False}


@app.get("/api/progress/{job_id}")
async def get_progress(job_id: str, sse: bool = False, request: Request = None):
    if job_id not in jobs:
        async with get_db_context() as db:
            db_job = (await db.execute(select(DubJob).where(DubJob.id == job_id))).scalar_one_or_none()
        if db_job:
            segments = []
            if db_job.segments_json:
                try:
                    segments = json.loads(db_job.segments_json)
                except Exception:
                    pass
            remote = storage.is_remote(db_job.output_path)
            expired = bool(db_job.output_path) and not remote and not os.path.exists(db_job.output_path)
            return JSONResponse({
                "job_id": db_job.id, "status": "expired" if (db_job.status == "completed" and expired) else db_job.status,
                "progress": db_job.progress, "step": db_job.step, "title": db_job.video_title,
                "duration": db_job.video_duration, "video_url": None if expired else (f"/d/{db_job.id}/video" if remote else db_job.video_url),
                "thumbnail": db_job.thumbnail, "segments": segments, "error": db_job.error,
                "message": "Fayl muddati tugagan (24 soatdan keyin o'chiriladi). Qayta dublyaj qiling." if expired else None,
            })
        raise HTTPException(status_code=404, detail="Job topilmadi.")

    if not sse:
        return JSONResponse(public_job(jobs[job_id]))

    async def event_generator():
        while True:
            if request and await request.is_disconnected():
                break
            data = public_job(jobs.get(job_id, {}))
            yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
            if data.get("status") in ("completed", "failed"):
                break
            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# --- ADMIN (protected by ADMIN_KEY) ---


def require_admin(x_admin_key: Optional[str] = Header(None)):
    if not ADMIN_KEY or not x_admin_key or not hmac.compare_digest(x_admin_key, ADMIN_KEY):
        raise HTTPException(status_code=403, detail="Ruxsat yo'q.")

@app.get("/api/admin/lesson/{video_key}", dependencies=[Depends(require_admin)])
async def admin_lesson_exists(video_key: str, db: AsyncSession = Depends(get_db)):
    """kanalga_yubor.bat uchun: botda shu videoning tayyor dars versiyasi bormi."""
    from backend import library as lib
    if not re.fullmatch(r"[\w\-]{6,40}", video_key):
        raise HTTPException(status_code=400, detail="Noto'g'ri ID")
    item = await lib.lesson_for(db, f"https://www.youtube.com/watch?v={video_key}")
    return {"exists": bool(item), "public": bool(item and item.is_public)}



@app.post("/api/admin/activate", dependencies=[Depends(require_admin)])
async def admin_activate(req: ActivatePlanRequest, db: AsyncSession = Depends(get_db)):
    if req.plan not in PLANS or req.plan == "free":
        raise HTTPException(status_code=400, detail="Noto'g'ri tarif.")
    stmt = select(User)
    if req.user_id:
        stmt = stmt.where(User.id == req.user_id)
    elif req.telegram_id:
        stmt = stmt.where(User.telegram_id == req.telegram_id)
    elif req.email:
        stmt = stmt.where(User.email == req.email)
    else:
        raise HTTPException(status_code=400, detail="user_id, telegram_id yoki email kerak.")
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
    user = await activate_plan(db, user, req.plan, req.days)
    return {"ok": True, "user": user.to_dict()}


@app.get("/api/admin/stats", dependencies=[Depends(require_admin)])
async def admin_stats(db: AsyncSession = Depends(get_db)):
    users = (await db.execute(select(func.count(User.id)))).scalar() or 0
    done = (await db.execute(select(func.count(DubJob.id)).where(DubJob.status == "completed"))).scalar() or 0
    failed = (await db.execute(select(func.count(DubJob.id)).where(DubJob.status == "failed"))).scalar() or 0
    paid = (await db.execute(select(func.count(User.id)).where(User.plan != "free"))).scalar() or 0
    return {"users": users, "paid_users": paid, "jobs_completed": done, "jobs_failed": failed}



async def _live_job(job_id: str, db: AsyncSession):
    """(job, mahalliy_yol, ombor_kaliti). Video yo'q yoki muddati o'tgan bo'lsa (None, None, None)."""
    if not re.fullmatch(r"[\w\-]{8,64}", job_id):
        return None, None, None
    job = (await db.execute(select(DubJob).where(DubJob.id == job_id, DubJob.status == "completed"))).scalar_one_or_none()
    if not job or not job.output_path:
        return None, None, None
    if storage.is_remote(job.output_path):
        return (job, None, storage.key_of(job.output_path)) if storage.enabled() else (None, None, None)
    path = Path(job.output_path)
    return (job, path, None) if path.exists() else (None, None, None)


def _safe_filename(title: str) -> str:
    safe = re.sub(r"[^\w .,'()\-]", "", title or "video", flags=re.UNICODE).strip()[:80] or "video"
    return f"{safe} (Tilmochbek).mp4"


def _gone_page() -> HTMLResponse:
    from backend import pages
    return pages.gone()


def _job_segments(job) -> list:
    try:
        return json.loads(job.segments_json or "[]") or []
    except Exception:
        return []


@app.get("/d/{job_id}")
async def watch_dub(job_id: str, db: AsyncSession = Depends(get_db)):
    """Tayyor videoni brauzerda darrov ko'rish sahifasi (telefon ham): player, tarjima matni, yuklab olish."""
    from backend import pages
    job, path, key = await _live_job(job_id, db)
    if not job:
        return _gone_page()
    title = job.video_title or "Video"
    src_url = job.youtube_url if (job.youtube_url or "").startswith("http") else ""
    if key:
        return pages.watch(title, await asyncio.to_thread(storage.presign_get, key), f"/d/{job_id}/file",
                           "Bu video doimiy saqlanadi: istalgan vaqt shu havola yoki bot orqali qayta ochasiz.",
                           _job_segments(job), "Doimiy saqlanadi", src_url, (job.video_duration or 0) / 60, f"/d/{job_id}/srt")
    left = max(0.0, FILE_TTL_HOURS * 3600 - (time.time() - path.stat().st_mtime))
    h, m = int(left // 3600), int(left % 3600 // 60)
    return pages.watch(title, f"/d/{job_id}/video#t=0.001", f"/d/{job_id}/file",
                       f"Bu havola yana {h} soat {m} daqiqa ishlaydi, keyin video o'chiriladi.",
                       _job_segments(job), "Ulashilgan video", src_url, (job.video_duration or 0) / 60, f"/d/{job_id}/srt")


def _srt_time(sec) -> str:
    ms = max(0, int(round(float(sec or 0) * 1000)))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def build_srt(segments: list) -> str:
    """Tarjima matnidan SRT subtitr (YouTube, CapCut, Premiere qabul qiladi)."""
    out, n = [], 0
    for s in segments or []:
        text = " ".join(str(s.get("translated_text") or s.get("text") or "").split())
        if not text:
            continue
        start = float(s.get("start") or 0)
        end = float(s.get("end") or 0)
        if end <= start:
            end = start + max(1.5, min(7.0, len(text) / 15))
        n += 1
        out.append(f"{n}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n")
    return "\n".join(out)


@app.get("/d/{job_id}/srt")
async def download_srt(job_id: str, db: AsyncSession = Depends(get_db)):
    """O'zbekcha subtitr fayli (.srt)."""
    job, _path, _key = await _live_job(job_id, db)
    segs = _job_segments(job) if job else []
    if not segs:
        raise HTTPException(status_code=404, detail="Subtitr topilmadi")
    name = _safe_filename(job.video_title)[:-4] + ".srt"
    from urllib.parse import quote
    return PlainTextResponse("\ufeff" + build_srt(segs), media_type="application/x-subrip; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename=\"subtitr.srt\"; filename*=UTF-8''{quote(name)}",
                                      "Cache-Control": "private, max-age=600"})


@app.get("/d/{job_id}/video")
async def stream_dub(job_id: str, db: AsyncSession = Depends(get_db)):
    """Player uchun oqim (Range qo'llab-quvvatlanadi: iPhone va seek uchun shart). Ombordagi video to'g'ridan-to'g'ri ombordan beriladi."""
    job, path, key = await _live_job(job_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Topilmadi")
    if key:
        return RedirectResponse(await asyncio.to_thread(storage.presign_get, key), status_code=302, headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, max-age=600"})


@app.get("/d/{job_id}/file")
async def download_dub(job_id: str, db: AsyncSession = Depends(get_db)):
    """Faylni video nomi bilan yuklab berish."""
    job, path, key = await _live_job(job_id, db)
    if not job:
        raise HTTPException(status_code=404, detail="Topilmadi")
    name = _safe_filename(job.video_title)
    if key:
        return RedirectResponse(await asyncio.to_thread(storage.presign_get, key, name), status_code=302, headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type="video/mp4", filename=name, headers={"Cache-Control": "private, max-age=600"})


# --- TAVSIYALAR (admin tayyorlagan, omborda abadiy turadigan videolar) ---

_REC_RE = re.compile(r"[a-z0-9]{6,16}")


async def _live_rec(rid: str, db: AsyncSession):
    if not _REC_RE.fullmatch(rid or "") or not storage.enabled():
        return None
    rec = await db.get(Recommendation, rid)
    return rec if rec and rec.active else None


@app.get("/v/{rid}")
async def watch_rec(rid: str, db: AsyncSession = Depends(get_db)):
    rec = await _live_rec(rid, db)
    if not rec:
        return _gone_page()
    from backend import pages
    return pages.watch(rec.title or "Video", await asyncio.to_thread(storage.presign_get, rec.storage_key), f"/v/{rid}/file",
                       "Tilmochbek tavsiyasi: o'zbekcha ovoz va subtitr. Video doimiy saqlanadi, ko'rish limitingizdan ayirilmaydi.",
                       [], "Limitdan ayirilmaydi", rec.source_url or (f"https://youtu.be/{rec.video_key}" if rec.video_key else ""),
                       (rec.duration or 0) / 60)


@app.get("/v/{rid}/video")
async def stream_rec(rid: str, db: AsyncSession = Depends(get_db)):
    rec = await _live_rec(rid, db)
    if not rec:
        raise HTTPException(status_code=404, detail="Topilmadi")
    return RedirectResponse(await asyncio.to_thread(storage.presign_get, rec.storage_key), status_code=302, headers={"Cache-Control": "no-store"})


@app.get("/v/{rid}/file")
async def download_rec(rid: str, db: AsyncSession = Depends(get_db)):
    rec = await _live_rec(rid, db)
    if not rec:
        raise HTTPException(status_code=404, detail="Topilmadi")
    url = await asyncio.to_thread(storage.presign_get, rec.storage_key, _safe_filename(rec.title))
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})


class RecCreateRequest(BaseModel):
    id: str
    video_key: str
    title: str = "Video"
    duration: float = 0.0
    voice_gender: str = "male"
    source_url: str = ""


def _rec_info(rec: Recommendation) -> Dict[str, Any]:
    return {"id": rec.id, "video_key": rec.video_key, "title": rec.title, "duration": rec.duration, "active": bool(rec.active),
            "bot_link": f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=t_{rec.id}", "watch": f"{PUBLIC_BASE_URL}/v/{rec.id}"}


@app.post("/api/admin/recommend/presign", dependencies=[Depends(require_admin)])
async def admin_rec_presign(db: AsyncSession = Depends(get_db)):
    """1-qadam: tasodifiy ID va omborga to'g'ridan-to'g'ri yuklash uchun vaqtinchalik havola."""
    if not storage.enabled():
        raise HTTPException(status_code=503, detail="Ombor (S3) sozlanmagan: Railway Variables'ga S3_* qiymatlarini kiriting.")
    import secrets, string
    alphabet = string.ascii_lowercase + string.digits
    for _ in range(10):
        rid = "".join(secrets.choice(alphabet) for _ in range(8))
        if not await db.get(Recommendation, rid):
            break
    key = f"rec/{rid}.mp4"
    return {"id": rid, "key": key, "upload_url": await asyncio.to_thread(storage.presign_put, key), "content_type": "video/mp4"}


@app.put("/api/admin/recommend/{rid}/upload", dependencies=[Depends(require_admin)])
async def admin_rec_upload(rid: str, request: Request):
    """Zaxira yo'l: kompyuter omborga to'g'ridan-to'g'ri ulana olmasa, video shu server orqali omborga yuklanadi."""
    if not storage.enabled():
        raise HTTPException(status_code=503, detail="Ombor (S3) sozlanmagan.")
    if not _REC_RE.fullmatch(rid):
        raise HTTPException(status_code=400, detail="ID noto'g'ri.")
    tmp = TEMP_DIR / f"up_{rid}.mp4"
    total = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                total += len(chunk)
                if total > 1_500_000_000:
                    raise HTTPException(status_code=413, detail="Fayl juda katta.")
                f.write(chunk)
        if total < 10_000:
            raise HTTPException(status_code=400, detail="Fayl bo'sh yoki to'liq kelmadi.")
        await asyncio.to_thread(storage.upload_file, str(tmp), f"rec/{rid}.mp4")
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "size": total}


@app.post("/api/admin/recommend", dependencies=[Depends(require_admin)])
async def admin_rec_create(req: RecCreateRequest, db: AsyncSession = Depends(get_db)):
    """2-qadam: yuklangan videoni Tavsiya sifatida ro'yxatga olish."""
    if not _REC_RE.fullmatch(req.id) or not re.fullmatch(r"[\w\-]{6,40}", req.video_key):
        raise HTTPException(status_code=400, detail="ID noto'g'ri.")
    key = f"rec/{req.id}.mp4"
    size = await asyncio.to_thread(storage.size, key)
    if size < 10_000:
        raise HTTPException(status_code=400, detail="Video omborda topilmadi (yuklash tugamagan).")
    rec = await db.get(Recommendation, req.id)
    if not rec:
        rec = Recommendation(id=req.id, video_key=req.video_key, storage_key=key)
        db.add(rec)
    rec.title = (req.title or "Video")[:500]
    rec.duration = req.duration
    rec.voice_gender = req.voice_gender if req.voice_gender in ("male", "female") else "male"
    rec.source_url = (req.source_url or "")[:1000]
    rec.size_bytes = size
    rec.active = True
    await db.commit()
    return {"ok": True, **_rec_info(rec)}


@app.get("/api/admin/recommend", dependencies=[Depends(require_admin)])
async def admin_rec_list(video_key: str = "", db: AsyncSession = Depends(get_db)):
    stmt = select(Recommendation).order_by(desc(Recommendation.created_at)).limit(100)
    if video_key:
        stmt = select(Recommendation).where(Recommendation.video_key == video_key).order_by(desc(Recommendation.created_at))
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [_rec_info(r) for r in rows]}


@app.post("/api/admin/recommend/{rid}/active", dependencies=[Depends(require_admin)])
async def admin_rec_active(rid: str, on: int = 1, db: AsyncSession = Depends(get_db)):
    rec = await db.get(Recommendation, rid)
    if not rec:
        raise HTTPException(status_code=404, detail="Topilmadi")
    rec.active = bool(on)
    await db.commit()
    return {"ok": True, **_rec_info(rec)}


# --- STATIC ---

frontend_dir = BASE_DIR / "frontend"
app.mount("/outputs", StaticFiles(directory=OUTPUT_DIR), name="outputs")
if frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=frontend_dir), name="static")


@app.middleware("http")
async def security_and_cache_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    path = request.url.path
    if path == "/" or path.startswith("/static"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    elif path.startswith("/outputs"):
        response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@app.get("/shartlar")
async def terms_page():
    from backend import pages
    return pages.terms()


@app.get("/maxfiylik")
async def privacy_page():
    from backend import pages
    return pages.privacy()


@app.get("/tolov")
async def payment_return(id: str = ""):
    from backend import pages
    return pages.payment_page(id[:40])


from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402


@app.exception_handler(StarletteHTTPException)
async def html_404(request: Request, exc: StarletteHTTPException):
    """Brauzerdagi noto'g'ri manzil uchun chiroyli 404 sahifa; API va fayllar uchun oddiy JSON."""
    path = request.url.path
    if (exc.status_code == 404 and request.method == "GET" and not path.startswith(("/api/", "/static/", "/outputs/"))
            and not path.endswith(("/video", "/file")) and "text/html" in request.headers.get("accept", "")):
        from backend import pages
        return pages.not_found()
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.get("/")
async def root():
    index_file = frontend_dir / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"message": "Tilmochbek.uz is live."}
