import hashlib
import io
import json
import logging
import os
import random
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Set, Tuple

import config
import storage

logger = logging.getLogger("AutoPollBot")

SUPPORTED_EXTS = (".json", ".pdf", ".txt")
# Letters unique to Central Kurdish (Sorani) vs standard Arabic
_KURDISH_CHARS_RE = re.compile(r"[پچژڤگڵڕێۆەھ]")


def _norm_q(q: str) -> str:
    return " ".join((q or "").strip().lower().split())


def _file_sha256(fpath: str) -> str:
    h = hashlib.sha256()
    with open(fpath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _utf16_trim(text: str, max_units: int) -> str:
    """Trim safely to satisfy Telegram's UTF-16 code-unit length limits."""
    text = text.strip()
    if len(text.encode("utf-16-le")) // 2 <= max_units:
        return text
    out: List[str] = []
    units = 0
    limit = max(1, max_units - 3)
    for ch in text:
        ch_u = 2 if ord(ch) > 0xFFFF else 1
        if units + ch_u > limit:
            break
        out.append(ch)
        units += ch_u
    return "".join(out).rstrip() + "..."


def detect_language(poll: Dict[str, Any]) -> str:
    """Detect whether a poll is Kurdish ('ku') or Arabic ('ar')."""
    q = str(poll.get("question", ""))
    if _KURDISH_CHARS_RE.search(q):
        return "ku"
    opts_text = " ".join(str(o) for o in poll.get("options", []))
    if _KURDISH_CHARS_RE.search(opts_text):
        return "ku"
    return "ar"


def count_languages(polls: List[Dict[str, Any]]) -> Tuple[int, int]:
    """Return (kurdish_count, arabic_count) for a list of polls."""
    ku = sum(1 for p in polls if detect_language(p) == "ku")
    ar = len(polls) - ku
    return ku, ar


def get_source_breakdown(polls: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    counts = Counter(str(p.get("source", "")).strip() or "گشتی" for p in polls)
    return sorted(counts.items(), key=lambda x: (-x[1], x[0]))


def _clean_source_from_filename(fname: str) -> str:
    base = os.path.splitext(os.path.basename(fname))[0]
    base = re.sub(r"^\d+[_\-\s]*", "", base)
    return base.replace("_", " ").replace("-", " ").strip() or fname


def list_data_files() -> List[str]:
    os.makedirs(config.DATA_DIR, exist_ok=True)
    files = []
    for name in sorted(os.listdir(config.DATA_DIR)):
        if name.startswith(".") or name.lower().startswith("readme"):
            continue
        full = os.path.join(config.DATA_DIR, name)
        if os.path.isfile(full) and name.lower().endswith(SUPPORTED_EXTS):
            files.append(name)
    return files


def sanitize_poll(raw: Dict[str, Any], source_label: str = "") -> Optional[Dict[str, Any]]:
    """Validate and trim a poll object to strictly satisfy Telegram Bot API limits."""
    if not isinstance(raw, dict):
        return None

    question = str(raw.get("question", "")).strip()
    if not question:
        return None
    question = _utf16_trim(question, 295)

    raw_options = raw.get("options", [])
    if not isinstance(raw_options, list):
        return None

    try:
        correct_idx_raw = int(raw.get("correct_option_id", 0))
    except (TypeError, ValueError):
        correct_idx_raw = 0

    correct_text_full: Optional[str] = None
    correct_text_trimmed: Optional[str] = None
    if 0 <= correct_idx_raw < len(raw_options):
        correct_text_full = str(raw_options[correct_idx_raw]).strip()
        correct_text_trimmed = _utf16_trim(correct_text_full, 95)

    options: List[str] = []
    seen_opts: Set[str] = set()
    for opt in raw_options:
        txt = str(opt).strip()
        if not txt:
            continue
        txt = _utf16_trim(txt, 95)
        key = txt.lower()
        if key in seen_opts:
            continue
        seen_opts.add(key)
        options.append(txt)
        if len(options) >= 10:
            break

    if len(options) < 2:
        return None

    correct_id = -1
    if correct_text_trimmed is not None:
        target_low = correct_text_trimmed.lower()
        for i, o in enumerate(options):
            if o.lower() == target_low:
                correct_id = i
                break
        if correct_id == -1 and correct_text_full:
            prefix = correct_text_full[:40].lower()
            for i, o in enumerate(options):
                if o.lower().startswith(prefix):
                    correct_id = i
                    break
    if correct_id == -1:
        correct_id = correct_idx_raw if 0 <= correct_idx_raw < len(options) else 0

    explanation = str(raw.get("explanation", "")).strip()
    source_final = str(raw.get("source") or source_label or "").strip()
    if source_final and source_final not in explanation:
        candidate = f"{explanation} ({source_final})" if explanation else source_final
        if len(candidate.encode("utf-16-le")) // 2 <= 195:
            explanation = candidate
    explanation = _utf16_trim(explanation, 195)

    return {
        "question": question,
        "options": options,
        "correct_option_id": correct_id,
        "explanation": explanation,
        "source": source_final,
    }


def _spread_streams(streams: List[List[Dict[str, Any]]], rng: random.Random) -> List[Dict[str, Any]]:
    """Evenly distribute items from multiple lists of different sizes across [0, 1)."""
    placed: List[Tuple[float, float, Dict[str, Any]]] = []
    for stream in streams:
        n = len(stream)
        if n == 0:
            continue
        offset = rng.random() / n
        for i, item in enumerate(stream):
            pos = (i + offset) / n
            placed.append((pos, rng.random(), item))
    placed.sort(key=lambda x: (x[0], x[1]))
    return [item for _, _, item in placed]


def _reduce_adjacent_same_source(polls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Avoid posting the same subject/source back-to-back when alternatives exist."""
    result = list(polls)
    n = len(result)
    for i in range(1, n):
        prev_src = str(result[i - 1].get("source", "")).strip().lower()
        curr_src = str(result[i].get("source", "")).strip().lower()
        curr_lang = detect_language(result[i])
        if not prev_src or curr_src != prev_src:
            continue
        swap_idx = None
        for j in range(i + 1, min(n, i + 12)):
            cand_src = str(result[j].get("source", "")).strip().lower()
            if cand_src != prev_src and detect_language(result[j]) == curr_lang:
                swap_idx = j
                break
        if swap_idx is not None:
            result[i], result[swap_idx] = result[swap_idx], result[i]
    return result


def mix_polls(polls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shuffle and evenly mix polls across all subjects and languages (e.g. 90% KU / 10% AR)."""
    if len(polls) <= 1:
        return list(polls)

    rng = random.SystemRandom()
    ku_by_src: Dict[str, List[Dict[str, Any]]] = {}
    ar_by_src: Dict[str, List[Dict[str, Any]]] = {}

    for p in polls:
        src = str(p.get("source", "")).strip() or "general"
        if detect_language(p) == "ku":
            ku_by_src.setdefault(src, []).append(p)
        else:
            ar_by_src.setdefault(src, []).append(p)

    ku_streams = []
    for bucket in ku_by_src.values():
        rng.shuffle(bucket)
        ku_streams.append(bucket)
    rng.shuffle(ku_streams)

    ar_streams = []
    for bucket in ar_by_src.values():
        rng.shuffle(bucket)
        ar_streams.append(bucket)
    rng.shuffle(ar_streams)

    ku_mixed = _spread_streams(ku_streams, rng)
    ar_mixed = _spread_streams(ar_streams, rng)

    combined = _spread_streams([ku_mixed, ar_mixed], rng)
    return _reduce_adjacent_same_source(combined)


def reshuffle_pending_polls() -> Tuple[int, str]:
    """Re-mix all polls currently waiting in pending_polls."""
    state = storage.load_state()
    pending = state.get("pending_polls", [])
    if not pending:
        return 0, "ℹ️ هیچ پرسیارێک لە ڕیزدا نییە بۆ تێکەڵکردن."
    state["pending_polls"] = mix_polls(pending)
    state["preview_index"] = 0
    storage.save_state(state)
    ku, ar = count_languages(state["pending_polls"])
    return len(pending), f"🎲 {len(pending)} پرسیار سەرلەنوێ بە تێکەڵی ڕێکخرانەوە ({ku} کوردی / {ar} عەرەبی)."


def load_all_json_banks(force_files: Optional[Set[str]] = None) -> Tuple[int, str]:
    """
    Load all new or modified .json poll banks in data/ (100% offline, zero AI keys),
    deduplicate them, and mix them evenly with existing pending polls.
    Tracks each JSON file by SHA256 digest so re-uploaded updated files reload automatically.
    """
    files = [f for f in list_data_files() if f.lower().endswith(".json")]
    if not files:
        return 0, "هیچ فایلی JSONـی پرسیار لە data/ نییە."

    force_set = set(force_files or ())
    state = storage.load_state()
    processed: Dict[str, Any] = dict(state.get("processed_batches", {}))
    existing_pending: List[Dict[str, Any]] = list(state.get("pending_polls", []))
    seen = set(state.get("posted_hashes", []))
    for p in existing_pending:
        seen.add(_norm_q(p.get("question", "")))

    new_polls: List[Dict[str, Any]] = []
    loaded_files: List[str] = []
    failed_files: List[str] = []
    markers_changed = False

    for fname in files:
        fpath = os.path.join(config.DATA_DIR, fname)
        try:
            digest = _file_sha256(fpath)
        except OSError as exc:
            logger.exception("Cannot stat JSON file %s: %s", fname, exc)
            failed_files.append(fname)
            continue

        prev_marker = processed.get(fname)
        if fname not in force_set and prev_marker == digest:
            continue

        clean_label = _clean_source_from_filename(fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            items = data if isinstance(data, list) else data.get("polls", [])
            if not isinstance(items, list):
                raise ValueError("JSON must be a list of polls or an object with a 'polls' list.")

            file_added = 0
            for item in items:
                p = sanitize_poll(item, source_label=clean_label)
                if not p:
                    continue
                nq = _norm_q(p.get("question", ""))
                if not nq or nq in seen:
                    continue
                seen.add(nq)
                new_polls.append(p)
                file_added += 1

            processed[fname] = digest
            markers_changed = True
            if file_added > 0:
                loaded_files.append(fname)
        except Exception as exc:
            logger.exception("Failed to read JSON file %s: %s", fname, exc)
            failed_files.append(fname)

    if new_polls or markers_changed:
        state = storage.load_state()
        current_pending = list(state.get("pending_polls", []))
        current_seen = set(state.get("posted_hashes", []))
        for p in current_pending:
            current_seen.add(_norm_q(p.get("question", "")))
        unique_new = [p for p in new_polls if _norm_q(p.get("question", "")) not in current_seen]
        if unique_new:
            state["pending_polls"] = mix_polls(current_pending + unique_new)
            state["preview_index"] = 0
        state["processed_batches"].update(processed)
        storage.save_state(state)

        if unique_new:
            ku, ar = count_languages(unique_new)
            msg = (
                f"✅ {len(unique_new)} پرسیاری نوێ ({ku} کوردی / {ar} عەرەبی) لە {len(loaded_files)} فایل بارکرا "
                f"و بە هەموویانەوە تێکەڵ کران."
            )
        else:
            msg = "ℹ️ فایلەکان پشکنران؛ هیچ پرسیارێکی نوێی بێدووبارە نەبوو."
        if failed_files:
            msg += f"\n⚠️ نەتوانرا ئەم فایلانە بخوێنرێنەوە: {', '.join(failed_files)}"
        return len(unique_new), msg

    if failed_files:
        return 0, f"⚠️ کێشە لە خوێندنەوەی: {', '.join(failed_files)}"
    return 0, "ℹ️ هەموو فایلی JSONـەکان پێشتر بارکراون."


def _extract_json_array(text: str) -> List[Dict[str, Any]]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("polls"), list):
            return data["polls"]
    except json.JSONDecodeError:
        pass
    match = re.search(r"\[[\s\S]*\]", text)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
    return []


def _call_gemini_optional(content_part: Any, source_label: str) -> List[Dict[str, Any]]:
    if not config.GEMINI_API_KEY:
        raise RuntimeError("بۆ دروستکردنی پۆڵ لە PDFـی خاو پێویستت بە GEMINI_API_KEY هەیە (یان فایلی JSON دابنێ).")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError("پاکێجی google-genai دامەزرێنە (pip install google-genai pypdf).") from exc

    prompt = (
        f"Create {config.POLLS_PER_BATCH} accurate multiple-choice Telegram quiz polls from {source_label}. "
        "Use approximately 90% Central Kurdish (Sorani) and 10% Arabic. "
        "Return ONLY a JSON array of objects with keys: "
        'question (<=260 chars), options (4 strings, each <=85 chars), correct_option_id (0-3), '
        'explanation (<=160 chars), source (short subject/topic name).'
    )
    client = genai.Client(api_key=config.GEMINI_API_KEY)
    resp = client.models.generate_content(
        model=config.GEMINI_MODEL,
        contents=[content_part, prompt],
        config=types.GenerateContentConfig(temperature=0.4, response_mime_type="application/json"),
    )
    return [p for item in _extract_json_array(resp.text or "") if (p := sanitize_poll(item, source_label=source_label))]


def generate_next_batch() -> Tuple[int, str]:
    """Load and mix ready-made JSON banks first; optionally process PDF/TXT if AI key is set."""
    added_json, msg_json = load_all_json_banks()
    if added_json > 0:
        return added_json, msg_json

    files = [f for f in list_data_files() if not f.lower().endswith(".json")]
    state = storage.load_state()
    processed: Dict[str, Any] = state.get("processed_batches", {})

    if files and config.GEMINI_API_KEY:
        for fname in files:
            fpath = os.path.join(config.DATA_DIR, fname)
            ext = os.path.splitext(fname)[1].lower()
            if ext == ".pdf":
                from pypdf import PdfReader, PdfWriter
                from google.genai import types

                reader = PdfReader(fpath)
                raw_start = processed.get(fname, 0)
                start_page = int(raw_start) if isinstance(raw_start, int) else 0
                if start_page >= len(reader.pages):
                    continue
                end_page = min(len(reader.pages), start_page + config.PAGES_PER_BATCH)
                writer = PdfWriter()
                for i in range(start_page, end_page):
                    writer.add_page(reader.pages[i])
                buf = io.BytesIO()
                writer.write(buf)
                label = f"{_clean_source_from_filename(fname)} (ل.{start_page + 1}-{end_page})"
                polls = _call_gemini_optional(
                    types.Part.from_bytes(data=buf.getvalue(), mime_type="application/pdf"),
                    label,
                )
                added = storage.enqueue_polls(polls)
                state = storage.load_state()
                state["processed_batches"][fname] = end_page
                state["pending_polls"] = mix_polls(state.get("pending_polls", []))
                storage.save_state(state)
                return added, f"✅ {added} پۆڵ لە {label} دروستکرا و تێکەڵ کرا."

    if config.LOOP_WHEN_DONE and not storage.load_state().get("pending_polls"):
        storage.reset_progress(increment_cycle=True)
        added_again, _ = load_all_json_banks()
        if added_again > 0:
            cycle = storage.load_state().get("cycle_count", 1)
            return added_again, f"🔄 خولی ژمارە ({cycle}): هەموو پرسیارەکان تەواو بوون و سەرلەنوێ {added_again} پرسیار بە تێکەڵی بارکرانەوە."

    return 0, "ℹ️ هیچ پۆڵێکی نوێ لە data/ نەماوە."
