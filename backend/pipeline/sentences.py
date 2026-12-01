"""Merges short Whisper fragments into full sentences so the translator sees complete thoughts."""
import re
from typing import Any, Dict, List

_END = re.compile(r"[.!?…]['\"”’)]*\s*$")
MAX_SPAN = 14.0      # seconds per merged sentence
MAX_CHARS = 280
GAP_BREAK = 0.9      # silence that always ends a sentence


def merge_into_sentences(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    cur = None
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        s, e = float(seg.get("start", 0.0)), float(seg.get("end", 0.0))
        if cur is None:
            cur = {"text": text, "start": s, "end": e}
            continue
        gap = s - cur["end"]
        ended = bool(_END.search(cur["text"]))
        too_long = (e - cur["start"]) > MAX_SPAN or len(cur["text"]) + len(text) > MAX_CHARS
        if gap > GAP_BREAK or too_long or (ended and (cur["end"] - cur["start"]) >= 1.2):
            out.append(cur)
            cur = {"text": text, "start": s, "end": e}
        else:
            cur["text"] += " " + text
            cur["end"] = max(cur["end"], e)
    if cur is not None:
        out.append(cur)
    for i, item in enumerate(out):
        item["id"] = i
        item["start"] = round(item["start"], 2)
        item["end"] = round(item["end"], 2)
    return out
