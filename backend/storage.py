"""S3-mos doimiy ombor (Railway Bucket, Cloudflare R2, AWS S3, Tigris...).

Tayyor dublyajlar va Tavsiya videolari shu yerda ABADIY saqlanadi. Video brauzerga to'g'ridan-to'g'ri
ombordan beriladi (imzolangan havola), shuning uchun Railway serveri trafikni ko'tarmaydi.

Sozlanmagan bo'lsa enabled() == False: tizim eski tartibda (serverda FILE_TTL_HOURS soat) ishlaydi.

O'zgaruvchilar (Railway Bucket "Variables" tabidagi AWS_* nomlari ham taniladi):
  S3_ENDPOINT  | AWS_ENDPOINT_URL | ENDPOINT
  S3_BUCKET    | AWS_S3_BUCKET_NAME
  S3_ACCESS_KEY| AWS_ACCESS_KEY_ID | ACCESS_KEY_ID
  S3_SECRET_KEY| AWS_SECRET_ACCESS_KEY | SECRET_ACCESS_KEY
  S3_REGION    | AWS_DEFAULT_REGION | REGION   (bo'sh bo'lsa "auto")
  S3_ADDRESSING | AWS_S3_URL_STYLE = auto | path | virtual  (Railway uchun avtomatik: virtual)
"""
import os
import logging
import threading
from typing import Optional
from urllib.parse import quote

from backend import config  # noqa: F401  (.env ni yuklaydi)

logger = logging.getLogger("Tilmochbek-Storage")

S3_PREFIX = "s3:"          # DubJob.output_path = "s3:dubs/<id>.mp4" bo'lsa, video omborda


def _env(*names: str, default: str = "") -> str:
    for n in names:
        v = os.getenv(n, "").strip()
        if v:
            return v
    return default


ENDPOINT = _env("S3_ENDPOINT", "AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "ENDPOINT")
BUCKET = _env("S3_BUCKET", "AWS_S3_BUCKET_NAME", "BUCKET")
ACCESS_KEY = _env("S3_ACCESS_KEY", "AWS_ACCESS_KEY_ID", "ACCESS_KEY_ID")
SECRET_KEY = _env("S3_SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "SECRET_ACCESS_KEY")
REGION = _env("S3_REGION", "AWS_DEFAULT_REGION", "REGION", default="auto")
ADDRESSING = _env("S3_ADDRESSING", "AWS_S3_URL_STYLE", default="auto").lower()
if ADDRESSING == "auto" and any(h in ENDPOINT for h in ("railway.app", "storageapi.dev")):
    ADDRESSING = "virtual"       # Railway/Tigris bucketlari faqat virtual-hosted uslubni qabul qiladi

_client = None
_lock = threading.Lock()


def enabled() -> bool:
    return bool(BUCKET and ACCESS_KEY and SECRET_KEY)


def is_remote(path: Optional[str]) -> bool:
    return bool(path) and str(path).startswith(S3_PREFIX)


def key_of(path: str) -> str:
    return str(path)[len(S3_PREFIX):]


def remote_path(key: str) -> str:
    return S3_PREFIX + key


def _make_client():
    import boto3
    from botocore.config import Config
    s3cfg = {}
    if ADDRESSING in ("path", "virtual"):
        s3cfg["addressing_style"] = ADDRESSING
    kw = dict(signature_version="s3v4", s3=s3cfg or None, retries={"max_attempts": 4, "mode": "standard"})
    try:
        # yangi boto3 standart "checksum" qo'shadi; R2/Tigris ba'zan buni qabul qilmaydi
        cfg = Config(request_checksum_calculation="when_required", response_checksum_validation="when_required", **kw)
    except TypeError:
        cfg = Config(**kw)
    return boto3.client(
        "s3", endpoint_url=ENDPOINT or None, aws_access_key_id=ACCESS_KEY, aws_secret_access_key=SECRET_KEY,
        region_name=REGION or "auto", config=cfg,
    )


def client():
    global _client
    with _lock:
        if _client is None:
            _client = _make_client()
        return _client


def upload_file(path: str, key: str, content_type: str = "video/mp4") -> None:
    client().upload_file(str(path), BUCKET, key, ExtraArgs={"ContentType": content_type})
    logger.info(f"Omborga yuklandi: {key}")


def exists(key: str) -> bool:
    try:
        client().head_object(Bucket=BUCKET, Key=key)
        return True
    except Exception:
        return False


def presign_get(key: str, filename: Optional[str] = None, expires: int = 12 * 3600) -> str:
    """Brauzer ochadigan vaqtinchalik havola. filename berilsa, fayl nomi bilan YUKLAB OLINADI."""
    params = {"Bucket": BUCKET, "Key": key, "ResponseContentType": "video/mp4"}
    if filename:
        params["ResponseContentDisposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    return client().generate_presigned_url("get_object", Params=params, ExpiresIn=expires)


def presign_put(key: str, content_type: str = "video/mp4", expires: int = 3600) -> str:
    return client().generate_presigned_url(
        "put_object", Params={"Bucket": BUCKET, "Key": key, "ContentType": content_type}, ExpiresIn=expires)


def delete(key: str) -> None:
    client().delete_object(Bucket=BUCKET, Key=key)


def size(key: str) -> int:
    try:
        return int(client().head_object(Bucket=BUCKET, Key=key).get("ContentLength") or 0)
    except Exception:
        return 0
