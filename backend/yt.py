"""YouTube havolasini bitta ko'rinishga keltirish (playlist, ?si= va boshqa parametrlarsiz)."""
import re

_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|live/|embed/)|youtu\.be/)([\w\-]{11})(?![\w\-])", re.I)


def video_id(url: str) -> str:
    m = _ID.search(url or "")
    return m.group(1) if m else ""


def canonical_url(url: str) -> str:
    vid = video_id(url)
    return f"https://www.youtube.com/watch?v={vid}" if vid else (url or "").strip()


_NO = re.compile(r"youtube\.com/(?:playlist\b|live/)", re.I)


def unsupported(url: str) -> bool:
    """Playlist va jonli efir havolalari qabul qilinmaydi."""
    return bool(_NO.search(url or ""))
