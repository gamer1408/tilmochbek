"""LLM ba'zan o'zbekcha tutuq belgisi (o', g', ko', to' ...) yonida begona so'z qo'shib yuboradi:
'o me'yorida o'zbekchada', 'to me'yorida to'xtat'. Bu modul shu nuqsonni topib tuzatadi."""
import re

_STEM = r"(?:[bcdfghjklmnpqrstvxyz]|ch|sh)?[og]"
_APOS = "['ʻʼ’‘`]"
# 'X me'yorida X'...' -> 'X'...'  (qism ikki marta yozilgan holat)
_DUP = re.compile(rf"\b({_STEM})\s+me['ʼ’]yor\w*\s+(?=\1{_APOS})", re.I)
# 'ko me'yorida sotdi' -> 'ko sotdi'  (begona so'zni olib tashlaymiz; "bu me'yor" kabi to'g'ri ishlatilishga tegmaymiz)
_STRAY = re.compile(rf"\b({_STEM})\s+me['ʼ’]yor\w*", re.I)


def fix_glitches(text: str):
    """(tuzatilgan_matn, topilgan_nuqsonlar_soni)"""
    if not text or "yor" not in text:
        return text, 0
    text, n1 = _DUP.subn("", text)
    text, n2 = _STRAY.subn(r"\1", text)
    return text, n1 + n2


def fix_deep(obj):
    """Ichma-ich dict/list ichidagi barcha satrlarni tuzatadi. (yangi_obyekt, jami_nuqson)"""
    if isinstance(obj, str):
        return fix_glitches(obj)
    if isinstance(obj, list):
        out, total = [], 0
        for x in obj:
            y, n = fix_deep(x)
            out.append(y)
            total += n
        return out, total
    if isinstance(obj, dict):
        out, total = {}, 0
        for k, v in obj.items():
            y, n = fix_deep(v)
            out[k] = y
            total += n
        return out, total
    return obj, 0
