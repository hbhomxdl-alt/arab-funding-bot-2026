from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

_DEFAULT_REQUIRED_CHATS = "@hvffhjvj,@Amir2026Group"
_DEFAULT_ADMIN_ID = "7443004715"
_DEFAULT_CONTACT_USERNAME = "@Habib75h6rf55"
_DEFAULT_BROADCAST_DELAY = 0.08
_MIN_BROADCAST_DELAY = 0.05
_MAX_BROADCAST_DELAY = 10.0
_DEFAULT_RETENTION_HOURS = 24
_USERNAME_PATTERN = re.compile(r"^@[A-Za-z0-9_]{5,32}$")


def _normalize_contact_username(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith("@") else f"@{cleaned}"


def _resolve_path_env(name: str, default_path: Path) -> Path:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default_path
    p = Path(raw)
    return p if p.is_absolute() else (BASE_DIR / p)


def _parse_float_env(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    if value != value:  # NaN guard
        return default
    return max(minimum, min(value, maximum))


def _parse_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


def _parse_optional_int_env(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        val = int(raw)
        return val if val > 0 else None
    except ValueError:
        return None


def _required_chats() -> list[tuple[str, str]]:
    """Read comma-separated @usernames; links are generated automatically."""
    raw = os.getenv("REQUIRED_CHAT_USERNAMES", _DEFAULT_REQUIRED_CHATS)
    result: list[tuple[str, str]] = []
    seen: set[str] = set()

    for item in raw.split(","):
        token = item.strip()
        if not token:
            continue
        username = token if token.startswith("@") else f"@{token}"
        if not _USERNAME_PATTERN.fullmatch(username):
            continue
        key = username.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append((username, f"https://t.me/{username.lstrip('@')}"))

    return result


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_id: int
    contact_username: str
    database_path: Path
    log_path: Path
    required_chats: list[tuple[str, str]]
    broadcast_delay: float = _DEFAULT_BROADCAST_DELAY
    retention_hours: int = _DEFAULT_RETENTION_HOURS
    api_id: int | None = None
    api_hash: str | None = None


def load_settings() -> Settings:
    token = (
        os.getenv("BOT_TOKEN", "").strip()
        or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    )
    admin_raw = os.getenv("ADMIN_ID", _DEFAULT_ADMIN_ID).strip()

    if not token:
        raise RuntimeError("BOT_TOKEN is missing. Put your token in .env")

    try:
        admin_id = int(admin_raw)
    except ValueError as exc:
        raise RuntimeError("ADMIN_ID must be an integer") from exc

    contact_username = _normalize_contact_username(
        os.getenv("CONTACT_USERNAME", _DEFAULT_CONTACT_USERNAME)
    )
    database_path = _resolve_path_env("DATABASE_PATH", BASE_DIR / "data" / "bot.db")
    log_path = _resolve_path_env("LOG_PATH", BASE_DIR / "logs" / "bot.log")

    broadcast_delay = _parse_float_env(
        "BROADCAST_DELAY",
        default=_DEFAULT_BROADCAST_DELAY,
        minimum=_MIN_BROADCAST_DELAY,
        maximum=_MAX_BROADCAST_DELAY,
    )
    retention_hours = _parse_int_env(
        "RETENTION_HOURS",
        default=_DEFAULT_RETENTION_HOURS,
        minimum=1,
        maximum=720,
    )
    api_id = _parse_optional_int_env("API_ID")
    api_hash = os.getenv("API_HASH", "").strip() or None

    return Settings(
        bot_token=token,
        admin_id=admin_id,
        contact_username=contact_username,
        database_path=database_path,
        log_path=log_path,
        required_chats=_required_chats(),
        broadcast_delay=broadcast_delay,
        retention_hours=retention_hours,
        api_id=api_id,
        api_hash=api_hash,
    )
