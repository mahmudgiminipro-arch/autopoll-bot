import json
import logging
import os
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

import config

logger = logging.getLogger("AutoPollBot")

_LOCK = threading.RLock()


def _norm_q(q: str) -> str:
    return " ".join(str(q or "").strip().lower().split())


def _default_state() -> Dict[str, Any]:
    return {
        "admin_id": config.ADMIN_ID,
        "channel_id": config.CHANNEL_ID,
        "interval_minutes": config.POST_INTERVAL_MINUTES,
        "auto_post_enabled": config.AUTO_POST_DEFAULT,
        "poll_type": config.POLL_TYPE,
        "last_post_ts": 0.0,
        "total_posted": 0,
        "cycle_count": 1,
        "preview_index": 0,
        "processed_batches": {},
        "posted_hashes": [],
        "pending_polls": [],
    }


def _merge_defaults(data: Any) -> Dict[str, Any]:
    state = _default_state()
    if isinstance(data, dict):
        for key, value in data.items():
            state[key] = value

    if not isinstance(state.get("processed_batches"), dict):
        state["processed_batches"] = {}
    if not isinstance(state.get("posted_hashes"), list):
        state["posted_hashes"] = []
    if not isinstance(state.get("pending_polls"), list):
        state["pending_polls"] = []
    try:
        state["admin_id"] = int(state.get("admin_id") or 0)
    except (TypeError, ValueError):
        state["admin_id"] = 0
    try:
        state["interval_minutes"] = max(1, int(state.get("interval_minutes") or config.POST_INTERVAL_MINUTES))
    except (TypeError, ValueError):
        state["interval_minutes"] = config.POST_INTERVAL_MINUTES
    try:
        state["last_post_ts"] = float(state.get("last_post_ts") or 0.0)
    except (TypeError, ValueError):
        state["last_post_ts"] = 0.0
    try:
        state["total_posted"] = max(0, int(state.get("total_posted") or 0))
    except (TypeError, ValueError):
        state["total_posted"] = 0
    try:
        state["cycle_count"] = max(1, int(state.get("cycle_count") or 1))
    except (TypeError, ValueError):
        state["cycle_count"] = 1
    try:
        state["preview_index"] = max(0, int(state.get("preview_index") or 0))
    except (TypeError, ValueError):
        state["preview_index"] = 0
    if state.get("poll_type") not in ("quiz", "regular"):
        state["poll_type"] = config.POLL_TYPE
    state["auto_post_enabled"] = bool(state.get("auto_post_enabled", config.AUTO_POST_DEFAULT))
    state["channel_id"] = str(state.get("channel_id") or "").strip()
    return state


def load_state() -> Dict[str, Any]:
    with _LOCK:
        path = config.STATE_FILE
        if not os.path.isfile(path):
            return _default_state()
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = f.read().strip()
            if not raw:
                logger.warning("State file %s was empty; starting with defaults.", path)
                return _default_state()
            return _merge_defaults(json.loads(raw))
        except Exception as exc:
            backup = f"{path}.corrupt.{int(time.time())}"
            try:
                os.replace(path, backup)
                logger.warning("Corrupt state file moved to %s (%s)", backup, exc)
            except OSError:
                logger.warning("Corrupt state file could not be backed up (%s)", exc)
            return _default_state()


def save_state(state: Dict[str, Any]) -> None:
    with _LOCK:
        clean = _merge_defaults(state)
        path = os.path.abspath(config.STATE_FILE)
        parent = os.path.dirname(path)
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".state_", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                json.dump(clean, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, path)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            raise


def update_setting(key: str, value: Any) -> Dict[str, Any]:
    with _LOCK:
        state = load_state()
        state[key] = value
        save_state(state)
        return state


def get_admin_id() -> int:
    if config.ADMIN_ID > 0:
        return config.ADMIN_ID
    with _LOCK:
        return int(load_state().get("admin_id") or 0)


def claim_admin_if_unset(user_id: int) -> bool:
    if config.ADMIN_ID > 0:
        return user_id == config.ADMIN_ID
    with _LOCK:
        state = load_state()
        if int(state.get("admin_id") or 0) == 0:
            state["admin_id"] = int(user_id)
            save_state(state)
            return True
        return int(state["admin_id"]) == int(user_id)


def get_channel_id() -> str:
    with _LOCK:
        saved = str(load_state().get("channel_id") or "").strip()
        if saved:
            return saved
        return config.CHANNEL_ID


def pop_next_poll() -> Optional[Dict[str, Any]]:
    with _LOCK:
        state = load_state()
        pending = state.get("pending_polls", [])
        if not pending:
            return None
        poll = pending.pop(0)
        q_hash = _norm_q(poll.get("question", ""))
        posted_hashes = state.get("posted_hashes", [])
        if q_hash and q_hash not in posted_hashes:
            posted_hashes.append(q_hash)
        state["pending_polls"] = pending
        state["posted_hashes"] = posted_hashes
        state["total_posted"] = int(state.get("total_posted", 0)) + 1
        state["last_post_ts"] = time.time()
        if state.get("preview_index", 0) > 0:
            state["preview_index"] = max(0, int(state["preview_index"]) - 1)
        save_state(state)
        return poll


def requeue_front(poll: Dict[str, Any]) -> None:
    with _LOCK:
        state = load_state()
        pending = state.get("pending_polls", [])
        q_hash = _norm_q(poll.get("question", ""))
        if not pending or _norm_q(pending[0].get("question", "")) != q_hash:
            pending.insert(0, poll)
        if q_hash:
            state["posted_hashes"] = [h for h in state.get("posted_hashes", []) if h != q_hash]
        state["pending_polls"] = pending
        state["total_posted"] = max(0, int(state.get("total_posted", 0)) - 1)
        state["last_post_ts"] = time.time()
        save_state(state)


def next_preview_poll() -> Optional[Dict[str, Any]]:
    with _LOCK:
        state = load_state()
        pending = state.get("pending_polls", [])
        if not pending:
            return None
        idx = int(state.get("preview_index", 0)) % len(pending)
        poll = pending[idx]
        state["preview_index"] = (idx + 1) % len(pending)
        save_state(state)
        return poll


def enqueue_polls(polls: List[Dict[str, Any]]) -> int:
    if not polls:
        return 0
    with _LOCK:
        state = load_state()
        pending = list(state.get("pending_polls", []))
        seen = set(state.get("posted_hashes", []))
        for p in pending:
            seen.add(_norm_q(p.get("question", "")))
        added = 0
        for p in polls:
            qh = _norm_q(p.get("question", ""))
            if not qh or qh in seen:
                continue
            seen.add(qh)
            pending.append(p)
            added += 1
        state["pending_polls"] = pending
        save_state(state)
        return added


def reset_progress(increment_cycle: bool = False) -> None:
    """Clear queue & batch progress while preserving admin/channel/interval settings."""
    with _LOCK:
        state = load_state()
        state["pending_polls"] = []
        state["posted_hashes"] = []
        state["processed_batches"] = {}
        state["preview_index"] = 0
        if increment_cycle:
            state["cycle_count"] = int(state.get("cycle_count", 1)) + 1
        save_state(state)
