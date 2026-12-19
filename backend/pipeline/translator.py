import os
import json
import re
import html
import time
import logging
from typing import List, Dict, Any
from concurrent.futures import ThreadPoolExecutor
from deep_translator import GoogleTranslator
from backend.config import GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, OPENROUTER_API_KEY, OPENROUTER_MODEL
from backend import usage, gemini_models, uz_fix

logger = logging.getLogger(__name__)

# Common English filler phrases to remove before translation
FILLER_PATTERNS = [
    r'\b(you know what I mean|you know|as you know)\b',
    r'\b(alright so|so yeah|so basically|basically|and uh|and um)\b',
    r'\b(uh+|um+|ah+|er+|hmm+)\b',
    r'\b(kind of like|sort of like|kind of|sort of)\b',
    r'\b(like I said|like that|as you can see|as you see)\b',
    r'\b(you see|I mean|let\'s say)\b',
]

TERM_REPLACEMENTS: list = []  # domain-specific rewrites removed: they corrupted general videos

SYSTEM_PROMPT = (
    "You are a professional dubbing translator. Translate English video speech into natural, fluent, "
    "spoken modern Uzbek (Latin script, O'zbek tili) that will be read aloud by an Uzbek voice actor.\n\n"
    "RULES:\n"
    "1. MEANING FIRST: translate the full meaning of each sentence faithfully; never invent, skip or add facts. "
    "Each item is a complete sentence or thought; use the neighbouring items as context for pronouns and topic.\n"
    "2. 100% UZBEK: the output must contain NO English words. Translate everything. Use common Uzbek equivalents "
    "(e.g. 'video', 'internet', 'telefon', 'kompyuter' are fine because Uzbeks say them).\n"
    "3. NAMES & BRANDS: write person names, brands, products and foreign terms in Uzbek phonetic spelling exactly as an "
    "Uzbek speaker pronounces them (e.g. Elon Musk -> Ilon Mask, YouTube -> Yutub, Google -> Gugl, iPhone -> Ayfon, "
    "OpenAI -> Open ey ay). Spell acronyms as letters in Uzbek (AI -> ey ay, API -> ey pi ay).\n"
    "4. NUMBERS: write all numbers, years, percentages and currencies in words in Uzbek "
    "(2024 -> ikki ming yigirma to'rt; 15% -> o'n besh foiz; $5 -> besh dollar).\n"
    "5. SPOKEN STYLE: natural conversational Uzbek like a native narrator, correct word order (verb at the end), "
    "no word-for-word calques, remove fillers (um, uh, you know, like). Use the apostrophe ' in o', g', ma'lumot.\n"
    "6. LENGTH BUDGET: every item has 'max_chars'. Your translation MUST be at most max_chars characters so it fits the "
    "speaking time; compress wording (not meaning) when needed.\n"
    "7. NO markup: no quotes, asterisks, brackets, emojis or explanations.\n"
    "9. LANGUAGE QUALITY: use clean standard literary Uzbek (adabiy til) as a good narrator speaks it: rich, expressive and "
    "natural, but not archaic or bureaucratic; never use dialect or regional words (sheva), slang or Russian words (say daqiqa, not minut). Address the viewer politely with siz, never sen. "
    "Keep every idea of the sentence complete: when shortening for the length budget drop only filler words, never a "
    "point, example, number or reason.\n"
    "8. OUTPUT: ONLY a valid JSON array of objects with exact keys 'id' (integer, same as input) and "
    "'translated_text' (string). One output object per input item.\n"
    "Example: [{\"id\": 0, \"translated_text\": \"Bugun biz yangi narsalarni o'rganamiz.\"}]"
)

CHARS_PER_SEC = 14.0  # comfortable Uzbek speaking rate for Edge-TTS


def _make_payload(segments):
    payload = []
    for idx, seg in enumerate(segments):
        dur = max(1.0, float(seg.get("end", 0)) - float(seg.get("start", 0)))
        payload.append({
            "id": seg.get("id", idx),
            "text": clean_filler_words(seg.get("text", "")),
            "max_chars": int(max(25, dur * CHARS_PER_SEC)),
        })
    return payload


def clean_filler_words(text: str) -> str:
    """Strips spoken fillers and repetitive speech artifacts from English text."""
    if not text:
        return ""
    cleaned = html.unescape(text)
    for pattern in FILLER_PATTERNS:
        cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE)
    
    cleaned = re.sub(r'\b(\w+)(?:\s+\1\b)+', r'\1', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'[\r\n]+', ' ', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(" ,.-;!?")
    
    if cleaned.lower() in ["you know", "uh", "um", "ah", "basically", "so yeah", "like"]:
        return ""
    return cleaned


def post_process_uzbek_text(text: str) -> str:
    """Applies strict terminology corrections and typography fixes for Uzbek dubbing."""
    if not text:
        return ""
    processed = re.sub(r'[\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
    processed = processed.strip().replace("`", "'").replace("ʻ", "'").replace("ʼ", "'")
    processed, _n = uz_fix.fix_glitches(processed)  # 'o me'yorida o'zbek' kabi LLM nuqsonlari
    if _n:
        logger.warning(f"LLM nuqsoni tuzatildi ({_n} joy): {processed[:60]}")
    
    for pattern, replacement in TERM_REPLACEMENTS:
        processed = re.sub(pattern, replacement, processed, flags=re.IGNORECASE)
    
    processed = re.sub(r"\bminut(?=\w*\b)", "daqiqa", processed)
    processed = re.sub(r"\bMinut(?=\w*\b)", "Daqiqa", processed)
    processed = re.sub(r'^(xo\'sh|demak|shunday qilib|bilasizmi),\s*', '', processed, flags=re.IGNORECASE)
    return processed.strip()


def _clean_json_response(raw_text: str) -> str:
    """Removes markdown code fences and extraneous text from LLM JSON response."""
    text = raw_text.strip()
    if "```" in text:
        match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
        if match:
            text = match.group(1).strip()
        else:
            text = re.sub(r"^```(?:json)?\n?", "", text)
            text = re.sub(r"\n?```$", "", text).strip()
    return text


def _parse_translation_items(raw_content: str) -> List[Dict[str, Any]]:
    """Helper to robustly parse JSON or regex-match translated segments."""
    cleaned_content = _clean_json_response(raw_content)
    parsed_items = None
    try:
        parsed_json = json.loads(cleaned_content)
        if isinstance(parsed_json, list):
            parsed_items = parsed_json
        elif isinstance(parsed_json, dict):
            for key in ["translations", "items", "segments", "data", "result"]:
                if key in parsed_json and isinstance(parsed_json[key], list):
                    parsed_items = parsed_json[key]
                    break
            if parsed_items is None:
                for v in parsed_json.values():
                    if isinstance(v, list):
                        parsed_items = v
                        break
    except Exception:
        pass

    if not parsed_items:
        # Regex fallback for {"id": X, "translated_text": "..."}
        matches = re.findall(r'\{\s*"id"\s*:\s*(\d+)\s*,\s*"translated_text"\s*:\s*"((?:\\.|[^"\\])*)"\s*\}', cleaned_content)
        if matches:
            parsed_items = [{"id": int(m[0]), "translated_text": m[1].encode().decode('unicode_escape', errors='ignore')} for m in matches]

    return parsed_items or []


class AwaitableList(list):
    def __await__(self):
        async def _async_self():
            return self
        return _async_self().__await__()


def _out_cap(payload) -> int:
    """Javob uzunligi chegarasi: faqat 'cheksiz yozib ketish'dan himoya. Odatiy javobdan ancha katta, shuning uchun sifatga ta'sir qilmaydi."""
    chars = sum(int(p.get("max_chars", 60)) for p in payload)
    return int(max(1024, chars / 1.5 + 40 * len(payload) + 1000))


def _thinking_config(types, model_name: str, level: str = ""):
    """Tarjima uchun 'o'ylash' (thinking) kerak emas: u chiqish narxida pulga sanaladi. O'chirib qo'yamiz.
    GEMINI_THINKING=on qo'yilsa, Google'ning standart holati qaytadi."""
    if os.getenv("GEMINI_THINKING", "off").lower() == "on":
        return None
    try:
        m = model_name.lower()
        if "2.5" in m and "pro" not in m:
            return types.ThinkingConfig(thinking_budget=0)
        if m.startswith("gemini-3") or "latest" in m:
            return types.ThinkingConfig(thinking_level=(level or os.getenv("GEMINI_THINKING_LEVEL", "minimal")))
    except Exception as e:
        logger.debug(f"thinking config unsupported by SDK: {e}")
    return None


def translate_full_batch_with_gemini(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Bitta so'rovda butun paketni Gemini bilan tarjima qiladi. Model nomi eskirgan bo'lsa (404), kalitga ochiq modelni o'zi topadi."""
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not set.")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=GEMINI_API_KEY)
    payload = _make_payload(segments)
    user_prompt = f"Translate the following consecutive sentences of one video to Uzbek according to the rules:\n{json.dumps(payload, ensure_ascii=False)}"

    last_error = None
    tried = set()
    for stage in range(2):  # 1: sozlangan/tavsiya modellar, 2: kalit ochiq modellar ro'yxatidan
        models = gemini_models.candidates(client, GEMINI_MODEL) if stage == 0 else \
            [m for m in gemini_models.discover(client) if m not in gemini_models._dead][:2]
        for model_name in models:
            if model_name in tried:
                continue
            tried.add(model_name)
            try:
                for attempt in range(3):  # tarmoq uzilishi / 5xx: shu modelni qayta urinamiz
                    try:
                        return _gemini_call(client, types, model_name, segments, payload, user_prompt)
                    except Exception as te:
                        ts = str(te)
                        transient = any(k in ts for k in ("10054", "10060", "timed out", "Timeout", "Connection", "500",
                                                          "502", "503", "504", "UNAVAILABLE", "INTERNAL", "disconnected", "SSL", "EOF",
                                                          "RemoteProtocolError", "ReadError"))
                        if not transient or attempt == 2:
                            raise
                        logger.warning(f"Gemini ({model_name}) vaqtinchalik xato, qayta urinish {attempt + 2}/3: {ts[:100]}")
                        time.sleep(2 * (attempt + 1))
            except Exception as e:
                last_error = e
                err_str = str(e)
                if "403" in err_str or "PERMISSION_DENIED" in err_str or "denied access" in err_str:
                    logger.warning(f"Gemini API permission denied: {e}. Switching immediately to Tier 2 fallback.")
                    raise ConnectionError(f"Gemini translation failed: {e}")
                if gemini_models.is_missing(e):
                    gemini_models.mark_dead(model_name)
                    logger.warning(f"Gemini model {model_name} unavailable: {err_str[:120]}. Trying next...")
                    continue
                logger.warning(f"Gemini ({model_name}) error: {e}")
        if stage == 0 and not (last_error is not None and gemini_models.is_missing(last_error)):
            break
    raise ConnectionError(f"Gemini translation failed: {last_error}")


def _gemini_call(client, types, model_name, segments, payload, user_prompt):
    logger.info(f"Translating {len(segments)} segments via Gemini API ({model_name})...")
    base = dict(system_instruction=SYSTEM_PROMPT, temperature=0.1,
                response_mime_type="application/json", max_output_tokens=_out_cap(payload))
    tc = _thinking_config(types, model_name)
    try:
        response = client.models.generate_content(
            model=model_name, contents=user_prompt,
            config=types.GenerateContentConfig(**base, **({"thinking_config": tc} if tc else {})))
    except Exception as ce:
        if tc is not None and not gemini_models.is_missing(ce) and any(k in str(ce) for k in ("thinking", "INVALID_ARGUMENT", "400")):
            logger.warning(f"Gemini thinking sozlamasi qabul qilinmadi ({model_name}); sozlamasiz qayta urinamiz")
            response = client.models.generate_content(
                model=model_name, contents=user_prompt, config=types.GenerateContentConfig(**base))
        else:
            raise
    usage.log_usage("gemini", model_name, response, segments=len(segments))

    raw_content = response.text or ""
    parsed_items = _parse_translation_items(raw_content)
    if not parsed_items:
        raise ValueError(f"Failed to parse JSON translations from Gemini ({model_name}): {raw_content[:150]}")

    trans_map = {}
    for item in parsed_items:
        if isinstance(item, dict) and "id" in item:
            trans_map[item["id"]] = post_process_uzbek_text(item.get("translated_text", ""))
    trans_map = _shorten_overlong(client, types, model_name, payload, trans_map)
    result = []
    for idx, seg in enumerate(segments):
        result.append({**seg, "translated_text": trans_map.get(seg.get("id", idx), "") or ""})
    logger.info(f"Gemini single-batch translation succeeded ({len(result)} segments via {model_name}).")
    return result


SHORTEN_PROMPT = (
    "You are an Uzbek dubbing editor. Each item has an English sentence 'en', its Uzbek translation 'uz' and 'max_chars'. "
    "Rewrite 'uz' so it is AT MOST max_chars characters, in the same clean literary spoken Uzbek (siz form, no dialect, "
    "no Russian words). Keep every idea, number, name and reason of 'en'; remove only filler and repetition, use shorter "
    "synonyms and tighter word order. Write all numbers and years in Uzbek words (2027 -> ikki ming yigirma yettinchi). "
    "The sentence must stay grammatically complete and natural; if it cannot fit without breaking grammar or losing an "
    "idea, return the shortest correct version even if slightly longer. Never add anything. Output ONLY a JSON array of objects with keys 'id' and "
    "'translated_text'."
)


def _shorten_overlong(client, types, model_name, payload, trans_map):
    """Vaqtga sig'maydigan (max_chars dan 15% uzun) gaplarni bitta qo'shimcha so'rovda qisqartiradi.
    Aks holda ovoz tezlashtiriladi va shoshqaloq eshitiladi. TRANSLATE_SHORTEN=off bilan o'chadi."""
    if os.getenv("TRANSLATE_SHORTEN", "on").lower() == "off":
        return trans_map
    ratio = float(os.getenv("TRANSLATE_SHORTEN_RATIO", "1.15"))
    long_items = [{"id": p["id"], "en": p["text"], "uz": trans_map.get(p["id"], ""), "max_chars": p["max_chars"]}
                  for p in payload if len(trans_map.get(p["id"], "")) > p["max_chars"] * ratio]
    if not long_items:
        return trans_map
    try:
        resp = client.models.generate_content(
            model=model_name, contents=json.dumps(long_items, ensure_ascii=False),
            config=types.GenerateContentConfig(system_instruction=SHORTEN_PROMPT, temperature=0.1,
                                               response_mime_type="application/json",
                                               max_output_tokens=_out_cap(long_items)))
        usage.log_usage("gemini", model_name, resp, segments=0)
        fixed = 0
        for it in _parse_translation_items(resp.text or ""):
            if isinstance(it, dict) and it.get("id") in trans_map:
                new = post_process_uzbek_text(it.get("translated_text", ""))
                if new and len(new) < len(trans_map[it["id"]]):
                    trans_map[it["id"]] = new
                    fixed += 1
        logger.info(f"Qisqartirish: {fixed}/{len(long_items)} uzun gap vaqtga moslandi ({model_name})")
    except Exception as e:
        logger.warning(f"Qisqartirish o'tkazib yuborildi: {str(e)[:120]}")
    return trans_map


def translate_full_batch_with_gemma(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Gemma 3 27B (Gemini API orqali): bepul limiti katta (~14 400 so'rov/kun). JSON-rejim va system prompt yo'q, shuning uchun hammasi bitta xabarda."""
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not set.")
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=GEMINI_API_KEY)
    payload = _make_payload(segments)
    prompt = (SYSTEM_PROMPT + "\n\nTranslate the following consecutive sentences of one video to Uzbek. "
              "Return ONLY the JSON array.\n" + json.dumps(payload, ensure_ascii=False))
    response = client.models.generate_content(model=os.getenv("GEMMA_MODEL", "gemma-3-27b-it"), contents=prompt,
                                              config=types.GenerateContentConfig(temperature=0.1))
    usage.log_usage("gemma", os.getenv("GEMMA_MODEL", "gemma-3-27b-it"), response, segments=len(segments))
    parsed = _parse_translation_items(response.text or "")
    if not parsed:
        raise ValueError(f"Gemma javobi o'qilmadi: {(response.text or '')[:120]}")
    trans_map = {it["id"]: post_process_uzbek_text(it.get("translated_text", "")) for it in parsed if isinstance(it, dict) and "id" in it}
    result = [{**seg, "translated_text": trans_map.get(seg.get("id", idx), "")} for idx, seg in enumerate(segments)]
    if sum(1 for r in result if r["translated_text"]) < len(result) * 0.8:
        raise ValueError("Gemma ko'p gapni qoldirdi")
    logger.info(f"Gemma translation succeeded ({len(result)} segments).")
    return result


def translate_full_batch_with_groq(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Single-Call Batch Translation using Groq LLM (High-speed Qwen 3.8 / GPT-OSS / Llama).
    """
    if not GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY is not set.")

    import groq
    client = groq.Groq(api_key=GROQ_API_KEY, timeout=30.0)
    payload = _make_payload(segments)

    candidate_groq_models = [
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "qwen/qwen3.6-27b",
        "groq/compound"
    ]
    last_error = None

    for model_name in candidate_groq_models:
        for attempt in range(2):
            try:
                logger.info(f"Translating {len(segments)} segments in single-batch via Groq ({model_name}, attempt {attempt+1})...")
                res = client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": f"Translate to Uzbek JSON:\n{json.dumps(payload, ensure_ascii=False)}"}
                    ],
                    temperature=0.1,
                    response_format={"type": "json_object"} if "qwen" in model_name or "gpt-oss" in model_name else None
                )

                raw_content = res.choices[0].message.content or ""
                parsed_items = _parse_translation_items(raw_content)

                if not parsed_items:
                    raise ValueError(f"Failed to parse Groq response from {model_name}: {raw_content[:150]}")

                trans_map = {}
                for item in parsed_items:
                    if isinstance(item, dict) and "id" in item:
                        trans_map[item["id"]] = post_process_uzbek_text(item.get("translated_text", ""))

                result = []
                for idx, seg in enumerate(segments):
                    seg_id = seg.get("id", idx)
                    translated = trans_map.get(seg_id, "")
                    if not translated:
                        translated = ""  # repaired later by the per-segment fallback
                    result.append({
                        **seg,
                        "translated_text": translated
                    })

                logger.info(f"Groq LLM translation succeeded ({len(result)} segments via {model_name}).")
                return result
            except Exception as e:
                last_error = e
                if any(k in str(e) for k in ["404", "model_not_found", "not supported", "rate_limit_exceeded"]):
                    break
                backoff_delay = (attempt + 1) * 1.5
                logger.warning(f"Groq LLM ({model_name}) attempt {attempt + 1} failed: {e}. Retrying in {backoff_delay}s...")
                time.sleep(backoff_delay)

    raise ConnectionError(f"Groq LLM translation failed: {last_error}")


def translate_full_batch_with_openrouter(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Single-Call Batch Translation via OpenRouter API (OpenAI SDK):
    Sends all transcript segments in a structured JSON payload to OpenRouter models.
    """
    if not OPENROUTER_API_KEY:
        raise ValueError("OPENROUTER_API_KEY is not set.")

    from openai import OpenAI

    client = OpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=OPENROUTER_API_KEY,
        default_headers={
            "HTTP-Referer": "https://tilmochbek.uz",
            "X-Title": "Tilmochbek Video Translator"
        },
        timeout=15.0
    )

    payload = _make_payload(segments)
    user_prompt = f"Translate the following consecutive sentences of one video to Uzbek according to the rules:\n{json.dumps(payload, ensure_ascii=False)}"

    candidate_models = [
        "google/gemini-2.5-flash",
        "google/gemini-flash-1.5",
        "deepseek/deepseek-chat",
        "google/gemini-3.5-flash",
        OPENROUTER_MODEL,
        "meta-llama/llama-3.3-70b-instruct"
    ]
    candidate_models = list(dict.fromkeys([m for m in candidate_models if m]))

    last_error = None

    for model_name in candidate_models:
        for attempt in range(2):
            try:
                logger.info(f"Translating {len(segments)} segments via OpenRouter ({model_name}, attempt {attempt+1})...")
                response = client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt}
                    ],
                    temperature=0.1,
                    max_tokens=4096
                )

                raw_content = response.choices[0].message.content or ""
                parsed_items = _parse_translation_items(raw_content)

                if not parsed_items:
                    raise ValueError(f"Failed to parse JSON translations from {model_name}: {raw_content[:150]}")

                trans_map = {}
                for item in parsed_items:
                    if isinstance(item, dict) and "id" in item:
                        trans_map[item["id"]] = post_process_uzbek_text(item.get("translated_text", ""))

                result = []
                for idx, seg in enumerate(segments):
                    seg_id = seg.get("id", idx)
                    translated = trans_map.get(seg_id, "")
                    if not translated:
                        translated = ""  # repaired later by the per-segment fallback
                    result.append({
                        **seg,
                        "translated_text": translated
                    })

                logger.info(f"OpenRouter single-batch translation succeeded ({len(result)} segments via {model_name}).")
                return result

            except Exception as e:
                last_error = e
                err_str = str(e)
                if any(k in err_str for k in ["404", "model_not_found", "unavailable for free", "402", "requires more credits"]):
                    logger.warning(f"OpenRouter model {model_name} unavailable: {e}. Switching to next candidate model...")
                    break
                backoff_delay = (attempt + 1) * 1.5
                logger.warning(f"OpenRouter ({model_name}) attempt {attempt + 1} failed: {e}. Retrying in {backoff_delay}s...")
                time.sleep(backoff_delay)

    raise ConnectionError(f"OpenRouter translation failed across all candidate models: {last_error}")


def _translate_single_deep(seg: Dict[str, Any], translator: GoogleTranslator) -> Dict[str, Any]:
    clean_src = clean_filler_words(seg.get("text", ""))
    if not clean_src:
        return {**seg, "translated_text": ""}
    
    for k in range(3):
        try:
            t = translator.translate(clean_src)
            if t:
                return {**seg, "translated_text": post_process_uzbek_text(t)}
        except Exception:
            time.sleep(0.6 * (k + 1))
    return {**seg, "translated_text": ""}  # inglizcha matnni o'zbekcha ovozda o'qimaymiz


def translate_with_deep_translator(segments: List[Dict[str, Any]], target_lang: str = "uz") -> List[Dict[str, Any]]:
    """Concurrent multi-threaded fallback translation using Deep-Translator."""
    translator = GoogleTranslator(source="auto", target=target_lang)
    logger.info(f"Translating {len(segments)} segments concurrently via Deep-Translator fallback...")

    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(lambda s: _translate_single_deep(s, translator), segments))
    return results


_COOLDOWN: Dict[str, float] = {}


def _translate_chain(segments: List[Dict[str, Any]], target_lang: str = "uz") -> List[Dict[str, Any]]:
    """
    Ultra-Fast Single-Call Batch Subtitle Translation Engine:
    1. Gemini API (gemini-2.5-flash / flash models) -> Single-Call JSON Batch (<2s).
    2. Groq LLM (Qwen 3.8 / GPT-OSS / Llama) -> Fast Single-Call JSON Batch (~0.4s).
    3. OpenRouter API (Llama 3.3 70B / DeepSeek) fallback.
    4. Deep-Translator concurrent multi-threaded fallback.
    Guaranteed zero downtime and zero crash tolerance.
    """
    if not segments:
        return AwaitableList([])

    for seg in segments:
        seg["cleaned_text"] = clean_filler_words(seg.get("text", ""))

    if target_lang == "uz":
        # Har 60 ta gap alohida paket: har paket uchun Gemini -> Groq -> OpenRouter -> (faqat shu paket) bepul tarjimon.
        # Bitta paket yiqilsa, qolgan paketlarning tayyor tarjimasi yo'qolmaydi.
        batch_size = int(os.getenv("TRANSLATE_BATCH", "25"))
        workers = max(1, int(os.getenv("TRANSLATE_PARALLEL", "4")))
        batches = [segments[i:i + batch_size] for i in range(0, len(segments), batch_size)]
        order = [x.strip() for x in os.getenv("TRANSLATE_ORDER", "gemini,groq,openrouter").split(",")]

        def _one(bi_batch):
            bi, batch = bi_batch
            done = None
            avail = {"gemini": (GEMINI_API_KEY, translate_full_batch_with_gemini),
                     "gemma": (GEMINI_API_KEY, translate_full_batch_with_gemma),
                     "groq": (GROQ_API_KEY, translate_full_batch_with_groq),
                     "openrouter": (OPENROUTER_API_KEY, translate_full_batch_with_openrouter)}
            tiers = [(n, avail[n][1]) for n in order if n in avail and avail[n][0]]
            for round_no in range(2):  # 2-aylanishda limit tiklanishini kutamiz
                for name, fn in tiers:
                    if _COOLDOWN.get(name, 0) > time.time():
                        continue  # limitga tushgan xizmatga bo'sh urinib vaqt yo'qotmaymiz
                    try:
                        done = fn(batch)
                        break
                    except Exception as e:
                        msg = str(e)
                        if any(k in msg for k in ("429", "RESOURCE_EXHAUSTED", "rate_limit", "quota", "Too Many")):
                            _COOLDOWN[name] = time.time() + (3600 if name == "gemini" and "day" in msg.lower() else 65)
                        logger.warning(f"{name} batch {bi + 1} failed: {msg[:200]}")
                if done:
                    break
                if round_no == 0 and tiers:
                    time.sleep(8)
            if not done:
                logger.warning(f"Batch {bi + 1}: LLM tarjimasi bo'lmadi, faqat shu paket bepul tarjimonda ({len(batch)} gap)")
                try:
                    done = translate_with_deep_translator(batch, target_lang)
                    done = [{**d, "mt_free": True} for d in done]  # LLM bo'lmagan: sifati past (so'zma-so'z)
                except Exception as e:
                    logger.error(f"Deep-Translator error: {e}")
                    done = [{**seg, "translated_text": ""} for seg in batch]
            return done

        # Paketlar parallel tarjima qilinadi (TRANSLATE_PARALLEL, standart 4); natija tartibi saqlanadi.
        if workers > 1 and len(batches) > 1:
            with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as ex:
                results = list(ex.map(_one, enumerate(batches)))
        else:
            results = [_one(x) for x in enumerate(batches)]
        all_translated = [it for r in results for it in r]
        return AwaitableList(all_translated)

    # Tier 4: Deep-Translator Concurrent Fallback
    try:
        return AwaitableList(translate_with_deep_translator(segments, target_lang))
    except Exception as e:
        logger.error(f"Deep-Translator error: {e}. Returning original with terms cleaned.")
        return AwaitableList([{**seg, "translated_text": post_process_uzbek_text(seg.get("text", ""))} for seg in segments])


def _repair_translations(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Any item that is empty or still English is re-translated one-by-one with the free translator."""
    from backend.pipeline.tts_text import looks_english
    bad = [i for i, it in enumerate(items)
           if (not (it.get("translated_text") or "").strip() and (it.get("text") or "").strip())
           or looks_english(it.get("translated_text", ""))]
    if not bad:
        return items
    logger.warning(f"Repairing {len(bad)} untranslated/English segments with fallback translator")
    tr = GoogleTranslator(source="auto", target="uz")
    for i in bad:
        fixed = _translate_single_deep(items[i], tr)
        txt = fixed.get("translated_text", "")
        items[i] = {**items[i], "translated_text": "" if looks_english(txt) else txt, "mt_free": True}
    return items


def _cache_key(sentences) -> str:
    import hashlib
    raw = "\n".join(f"{s.get('start',0):.2f}|{s.get('end',0):.2f}|{s.get('text','')}" for s in sentences)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _cache_path(sentences):
    from backend.config import STORAGE_DIR
    d = os.path.join(str(STORAGE_DIR), "tr_cache")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, _cache_key(sentences) + ".json")


def _cache_load(sentences):
    """Bir xil videoning bir xil gaplari uchun tarjima qayta to'lanmasin (ikkinchi ovoz, qayta urinish, TTS xatosidan keyin)."""
    try:
        p = _cache_path(sentences)
        if not os.path.exists(p):
            return None
        data = json.load(open(p, encoding="utf-8"))
        if not isinstance(data, list) or len(data) != len(sentences) or not all((d or "").strip() for d in data):
            return None
        return [{**seg, "translated_text": data[i]} for i, seg in enumerate(sentences)]
    except Exception:
        return None


def _cache_save(sentences, items):
    try:
        if any(it.get("mt_free") for it in items):
            return  # past sifatli (bepul tarjimon) natija keshga yozilmaydi
        texts = [it.get("translated_text", "") for it in items]
        if len(texts) == len(sentences) and all((t or "").strip() for t in texts):  # faqat to'liq tarjima saqlanadi
            json.dump(texts, open(_cache_path(sentences), "w", encoding="utf-8"), ensure_ascii=False)
    except Exception as e:
        logger.debug(f"translation cache save failed: {e}")


def translate_segments(segments: List[Dict[str, Any]], target_lang: str = "uz") -> List[Dict[str, Any]]:
    """Merge fragments into sentences -> translate (LLM chain) -> repair English leftovers -> TTS-ready text."""
    if not segments:
        return AwaitableList([])
    if target_lang != "uz":
        return _translate_chain(segments, target_lang)
    from backend.pipeline.sentences import merge_into_sentences
    from backend.pipeline.tts_text import prepare_tts_text
    sentences = merge_into_sentences(segments) or segments
    cached = _cache_load(sentences)
    if cached is not None:
        logger.info(f"Tarjima keshdan olindi ({len(cached)} gap): LLM'ga bo'sh so'rov yuborilmadi.")
        items = cached
    else:
        items = list(_translate_chain(sentences, "uz"))
        items = _repair_translations(items)
        _cache_save(sentences, items)
    for it in items:
        it["translated_text"] = post_process_uzbek_text(it.get("translated_text", ""))
        it["tts_text"] = prepare_tts_text(it["translated_text"])
    return AwaitableList(items)
