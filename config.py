import os
from typing import Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv_fallback(env_path: str) -> None:
    """Minimal .env parser used when python-dotenv is not installed."""
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        pass


_ENV_FILE = os.path.join(BASE_DIR, ".env")
try:
    from dotenv import load_dotenv

    load_dotenv(_ENV_FILE)
except ImportError:
    _load_dotenv_fallback(_ENV_FILE)


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on", "y")


def _env_int(name: str, default: int, min_value: Optional[int] = None) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        val = default
    else:
        try:
            val = int(raw)
        except ValueError:
            val = default
    if min_value is not None and val < min_value:
        return min_value
    return val


def _resolve_path(env_name: str, default_rel: str) -> str:
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return os.path.join(BASE_DIR, default_rel)
    return raw if os.path.isabs(raw) else os.path.join(BASE_DIR, raw)


# Telegram Bot Settings
BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID: int = _env_int("ADMIN_ID", 0, min_value=0)
CHANNEL_ID: str = os.getenv("CHANNEL_ID", "").strip()
if CHANNEL_ID and not CHANNEL_ID.startswith("@") and not CHANNEL_ID.startswith("-100"):
    if not CHANNEL_ID.lstrip("-").isdigit():
        CHANNEL_ID = "@" + CHANNEL_ID

# Posting Settings
POST_INTERVAL_MINUTES: int = _env_int("POST_INTERVAL_MINUTES", 30, min_value=1)
_raw_poll_type = os.getenv("POLL_TYPE", "quiz").strip().lower()
POLL_TYPE: str = _raw_poll_type if _raw_poll_type in ("quiz", "regular") else "quiz"
AUTO_POST_DEFAULT: bool = _env_bool("AUTO_POST_ENABLED", True)
LOOP_WHEN_DONE: bool = _env_bool("LOOP_WHEN_DONE", True)

# Storage Paths (anchored to BASE_DIR so running from any cwd works)
DATA_DIR: str = _resolve_path("DATA_DIR", "data")
STATE_FILE: str = _resolve_path("STATE_FILE", "state.json")

# Keep-Alive Web Server (for Render / Railway / UptimeRobot)
PORT: int = _env_int("PORT", 8080, min_value=1)
KEEP_ALIVE_ENABLED: bool = _env_bool("KEEP_ALIVE_ENABLED", True)

# Optional Gemini PDF-to-Poll Settings (NOT required for JSON banks)
GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
POLLS_PER_BATCH: int = _env_int("POLLS_PER_BATCH", 6, min_value=1)
PAGES_PER_BATCH: int = _env_int("PAGES_PER_BATCH", 4, min_value=1)
