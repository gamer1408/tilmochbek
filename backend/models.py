import os
import datetime
from sqlalchemy import Column, Integer, BigInteger, String, Float, DateTime, Text, Boolean, ForeignKey, UniqueConstraint
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(255), unique=True, index=True, nullable=True)
    full_name = Column(String(255), nullable=False, default="Foydalanuvchi")
    avatar_url = Column(String(500), nullable=True)
    google_id = Column(String(255), unique=True, index=True, nullable=True)
    telegram_id = Column(BigInteger, unique=True, index=True, nullable=True)
    telegram_username = Column(String(255), nullable=True)
    telegram_link_code = Column(String(64), unique=True, index=True, nullable=True)
    total_dubbed_seconds = Column(Float, default=0.0)
    is_active = Column(Integer, default=1)
    plan = Column(String(16), default="free")
    plan_expires_at = Column(DateTime, nullable=True)
    bonus_videos = Column(Integer, default=0)
    plan_period_start = Column(DateTime, nullable=True)  # videolar shu sanadan boshlab sanaladi
    plan_videos = Column(Integer, nullable=True)         # shu davr uchun jami video (uzaytirsa qo'shiladi)
    referred_by = Column(Integer, nullable=True)
    discount_pct = Column(Integer, default=0)            # tarif tugashidan oldingi chegirma
    discount_until = Column(DateTime, nullable=True)
    renew_offer_for = Column(DateTime, nullable=True)    # qaysi tugash sanasi uchun taklif yuborilgan
    # sotuv voronkasi: 3 savol, birinchi xarid bonusi, kuzatuv xabarlari
    quiz_goal = Column(String(16), nullable=True)        # study | work | biz | channel
    quiz_volume = Column(String(8), nullable=True)       # 1 | 4 | 10 | 30 (oyiga video)
    quiz_topic = Column(String(16), nullable=True)       # biz | self | it | sci | other
    quiz_at = Column(DateTime, nullable=True)
    quiz_asked_at = Column(DateTime, nullable=True)
    call_requested_at = Column(DateTime, nullable=True)
    first_offer_until = Column(DateTime, nullable=True)  # 24 soat ichida birinchi xarid: +3 video
    followup_stage = Column(Integer, default=0)          # 0..3: 1/3/7-kun xabarlari
    signup_source = Column(String(32), nullable=True)    # qayerdan kelgan: bot | sayt | taklif | kanal | top10 | ig_dars ...
    free_notice_at = Column(DateTime, nullable=True)     # «bepul videongiz yangilandi» oxirgi marta
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    jobs = relationship("DubJob", back_populates="user", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "email": self.email,
            "full_name": self.full_name,
            "avatar_url": self.avatar_url,
            "google_id": self.google_id,
            "telegram_id": self.telegram_id,
            "telegram_username": self.telegram_username,
            "total_dubbed_seconds": round(self.total_dubbed_seconds or 0.0, 1),
            "plan": self.plan or "free",
            "plan_expires_at": self.plan_expires_at.isoformat() if self.plan_expires_at else None,
            "bonus_videos": self.bonus_videos or 0,
            "referral_code": f"ref_{self.id}",
            "created_at": self.created_at.isoformat() if self.created_at else None
        }

class DubJob(Base):
    __tablename__ = "dub_jobs"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    youtube_url = Column(String(1000), nullable=False)
    video_title = Column(String(500), default="YouTube Video")
    video_duration = Column(Float, default=0.0)
    voice_gender = Column(String(16), default="male")  # "male" | "female"
    status = Column(String(32), default="queued")  # "queued" | "processing" | "completed" | "failed"
    progress = Column(Integer, default=0)
    step = Column(String(64), default="Queued")
    error = Column(Text, nullable=True)
    video_url = Column(String(500), nullable=True)
    output_path = Column(String(1000), nullable=True)
    thumbnail = Column(String(500), nullable=True)
    segments_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    user = relationship("User", back_populates="jobs")

    def to_dict(self):
        remote = bool(self.output_path) and str(self.output_path).startswith("s3:")
        return {
            "id": self.id,
            "user_id": self.user_id,
            "youtube_url": self.youtube_url,
            "video_title": self.video_title,
            "video_duration": round(self.video_duration or 0.0, 1),
            "voice_gender": self.voice_gender,
            "status": self.status,
            "progress": self.progress,
            "step": self.step,
            "error": self.error,
            "video_url": f"/d/{self.id}/video" if remote else self.video_url,
            "thumbnail": self.thumbnail,
            "expired": bool(self.output_path) and not remote and not os.path.exists(self.output_path),
            "permanent": remote,
            "created_at": self.created_at.isoformat() if self.created_at else None
        }


class Payment(Base):
    __tablename__ = "payments"

    id = Column(String(32), primary_key=True)  # = merchant_trans_id sent to Click
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    plan = Column(String(16), nullable=False)
    amount = Column(Integer, nullable=False)  # so'm
    status = Column(String(16), default="pending")  # pending | prepared | paid | cancelled
    provider = Column(String(16), default="click")
    click_trans_id = Column(String(64), unique=True, nullable=True, index=True)
    prepare_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    paid_at = Column(DateTime, nullable=True)


LIBRARY_PUBLIC_LICENSES = ("own", "cc", "permission")


class LibraryItem(Base):
    """Tayyor dublyaj kutubxonasi: bir marta tayyorlangan video qayta hisoblanmasdan yuboriladi."""
    __tablename__ = "library_items"
    __table_args__ = (UniqueConstraint("video_key", "voice_gender", name="uq_library_video_voice"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    video_key = Column(String(64), nullable=False, index=True)       # YouTube ID yoki havola xeshi
    voice_gender = Column(String(16), default="male")
    url = Column(String(1000), nullable=False)
    title = Column(String(500), default="Video")
    duration = Column(Float, default=0.0)
    license = Column(String(16), default="private")                  # own | cc | permission | private
    credit = Column(String(255), nullable=True)                      # muallif nomi (kredit)
    tg_file_id = Column(String(255), nullable=True)                  # Telegram file_id: qayta yuborish bepul
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    @property
    def is_public(self) -> bool:
        return (self.license or "private") in LIBRARY_PUBLIC_LICENSES


class LibraryRequest(Base):
    """Kim qaysi tayyor videoni so'ragani (faqat hisob uchun; foydalanuvchilarga hech qachon ko'rsatilmaydi)."""
    __tablename__ = "library_requests"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    item_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(8), default="dub")                          # "bonus" | "dub"
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)


class Recommendation(Base):
    """Tavsiya (admin tayyorlagan, omborda abadiy turadigan o'zbekcha dublyaj). Havoladagi tasodifiy ID = id."""
    __tablename__ = "recommendations"

    id = Column(String(16), primary_key=True)                         # tasodifiy ID: t.me/bot?start=t_<id>
    video_key = Column(String(64), nullable=False, index=True)        # YouTube ID
    title = Column(String(500), default="Video")
    duration = Column(Float, default=0.0)
    voice_gender = Column(String(16), default="male")
    source_url = Column(String(1000), nullable=True)
    storage_key = Column(String(255), nullable=False)                 # ombordagi fayl: rec/<id>.mp4
    size_bytes = Column(Integer, default=0)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)


class UserRecommendation(Base):
    """Foydalanuvchi qaysi Tavsiya tugmasini bosgani (faqat shular uning Tavsiyalar ro'yxatiga tushadi)."""
    __tablename__ = "user_recommendations"
    __table_args__ = (UniqueConstraint("user_id", "rec_id", name="uq_user_rec"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    rec_id = Column(String(16), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)


class PartnerWaitlist(Base):
    """Hamkorlik dasturi navbati: bot yoki saytdagi «Waitlistga qo'shilish» tugmasini bosganlar."""
    __tablename__ = "partner_waitlist"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, unique=True, index=True, nullable=False)
    telegram_username = Column(String(255), nullable=True)
    full_name = Column(String(255), nullable=True)
    language_code = Column(String(16), nullable=True)
    is_premium = Column(Boolean, nullable=True)
    user_id = Column(Integer, nullable=True)
    source = Column(String(16), default="bot")  # bot | sayt
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class LinkEvent(Base):
    """Foydalanuvchi yuborgan har bir video havolasi va uning taqdiri (tayyor, xato, tashlab ketilgan, limit)."""
    __tablename__ = "link_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=True, index=True)
    telegram_id = Column(BigInteger, nullable=True)
    url = Column(String(1000), nullable=False)
    video_key = Column(String(120), nullable=True, index=True)
    source = Column(String(16), default="bot")       # bot | kanal | sayt | fayl
    status = Column(String(16), default="received")  # received | limit | busy | cached | started
    job_id = Column(String(64), nullable=True, index=True)
    error = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)
    updated_at = Column(DateTime, nullable=True)


class Feedback(Base):
    """Foydalanuvchi izohlari. Anonim bo'lsa telegram_id, username va full_name bo'sh qoladi."""
    __tablename__ = "feedback"

    id = Column(Integer, primary_key=True, autoincrement=True)
    anonymous = Column(Boolean, default=True)
    telegram_id = Column(BigInteger, nullable=True)
    username = Column(String(64), nullable=True)
    full_name = Column(String(255), nullable=True)
    text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)
    status = Column(String(16), default="yangi")      # yangi | korildi | hal
    marked_by = Column(String(255), nullable=True)
    marked_at = Column(DateTime, nullable=True)
    bonus = Column(Integer, default=0)


class ActionLog(Base):
    """Botdagi har bir xabar va tugma bosilishi (/feed hisobotidagi «Harakatlar» varag'i uchun)."""
    __tablename__ = "action_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, nullable=False, index=True)
    kind = Column(String(16), nullable=False)          # tugma | xabar
    detail = Column(String(500), default="")
    created_at = Column(DateTime, default=datetime.datetime.utcnow, index=True)
