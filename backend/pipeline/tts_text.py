"""Prepares Uzbek text for the TTS voice: numbers -> words, brand/acronym respelling, symbol cleanup."""
import re

_ONES = ["", "bir", "ikki", "uch", "to'rt", "besh", "olti", "yetti", "sakkiz", "to'qqiz"]
_TENS = ["", "o'n", "yigirma", "o'ttiz", "qirq", "ellik", "oltmish", "yetmish", "sakson", "to'qson"]
_SCALES = [(10**12, "trillion"), (10**9, "milliard"), (10**6, "million"), (10**3, "ming")]

# Names/brands spelled the way an Uzbek speaker pronounces them
BRANDS = {
    "youtube": "Yutub", "google": "Gugl", "facebook": "Feysbuk", "instagram": "Instagram", "tiktok": "Tiktok",
    "iphone": "Ayfon", "ipad": "Aypad", "apple": "Epl", "microsoft": "Maykrosoft", "windows": "Vindovs",
    "chatgpt": "Chat ji pi ti", "openai": "Open ey ay", "gemini": "Jemini", "python": "Payton",
    "javascript": "Javaskript", "linkedin": "Linkedin", "whatsapp": "Votsap", "twitter": "Tvitter",
    "netflix": "Netfliks", "amazon": "Amazon", "tesla": "Tesla", "elon": "Ilon", "musk": "Mask",
    "wifi": "Vay fay", "github": "Gitxab", "android": "Android", "email": "imeyl", "online": "onlayn",
    "offline": "oflayn", "app": "ilova", "bitcoin": "Bitkoyn", "usa": "AQSH", "ceo": "Si i o",
}
_LETTERS = {
    "a": "ey", "b": "bi", "c": "si", "d": "di", "e": "i", "f": "ef", "g": "ji", "h": "eych", "i": "ay",
    "j": "jey", "k": "key", "l": "el", "m": "em", "n": "en", "o": "o", "p": "pi", "q": "kyu", "r": "ar",
    "s": "es", "t": "ti", "u": "yu", "v": "vi", "w": "dabl yu", "x": "eks", "y": "vay", "z": "zi",
}


def number_to_uzbek(n: int) -> str:
    if n == 0:
        return "nol"
    if n < 0:
        return "minus " + number_to_uzbek(-n)
    parts = []
    for size, name in _SCALES:
        if n >= size:
            q, n = divmod(n, size)
            parts.append(number_to_uzbek(q) + " " + name)
    if n >= 100:
        h, n = divmod(n, 100)
        parts.append(("" if h == 1 else _ONES[h] + " ") + "yuz")
    if n >= 10:
        t, n = divmod(n, 10)
        parts.append(_TENS[t])
    if n:
        parts.append(_ONES[n])
    return " ".join(p.strip() for p in parts if p).strip()


def _num_sub(m: "re.Match") -> str:
    raw = m.group(0).replace(",", "").replace(" ", "")
    if len(raw) > 15:
        return " ".join(number_to_uzbek(int(c)) for c in raw if c.isdigit())
    if "." in raw:
        a, b = raw.split(".", 1)
        if a and b:
            return f"{number_to_uzbek(int(a))} butun {' '.join(number_to_uzbek(int(c)) for c in b[:3])}"
    try:
        return number_to_uzbek(int(raw.split(".")[0]))
    except ValueError:
        return raw


def _acronym(m: "re.Match") -> str:
    w = m.group(0)
    if w.lower() in BRANDS:
        return BRANDS[w.lower()]
    return " ".join(_LETTERS.get(c.lower(), c) for c in w)


def prepare_tts_text(text: str) -> str:
    if not text:
        return ""
    t = text
    for ch in "ʻʼ’‘`´":
        t = t.replace(ch, "'")
    t = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", t)                       # [Music], (laughs)
    t = re.sub(r"\$\s?(\d[\d,.]*)", r"\1 dollar", t)
    t = re.sub(r"(\d[\d,.]*)\s?\$", r"\1 dollar", t)
    t = re.sub(r"(\d)\s?%", r"\1 foiz", t)
    t = t.replace("%", " foiz ").replace("&", " va ").replace("+", " plyus ").replace("@", " ")
    t = re.sub(r"\d{1,3}(?:[, ]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", _num_sub, t)
    t = re.sub(r"\b[A-Z]{2,6}\b", _acronym, t)                        # API, AI, PDF ...
    t = re.sub(r"[A-Za-z]+", lambda m: BRANDS.get(m.group(0).lower(), m.group(0)), t)
    t = re.sub(r"[\"“”«»„*_#~^|\\<>=\[\]{}]", " ", t)
    t = t.replace("/", " ").replace("—", ", ").replace("–", ", ").replace(" - ", ", ")
    t = re.sub(r"\.{2,}|…", ".", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    return re.sub(r"\s+", " ", t).strip(" ,;")


_EN_STOP = {"the", "and", "is", "to", "of", "you", "that", "it", "for", "with", "this", "are", "on", "have",
            "we", "in", "can", "your", "will", "so", "but", "what", "just", "was", "be", "not", "if", "they"}


def looks_english(text: str) -> bool:
    """True when a supposedly-Uzbek string still contains English sentence structure."""
    words = re.findall(r"[a-zA-Z']+", (text or "").lower())
    if len(words) < 3:
        return False
    hits = sum(1 for w in words if w in _EN_STOP)
    return hits >= 2 and hits / len(words) >= 0.2
