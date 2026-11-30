from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _required_chats() -> list[tuple[str, str]]:
    """Read comma-separated @usernames; links are generated automatically."""
    raw = os.getenv("REQUIRED_CHAT_USERNAMES", "@hvffhjvj,@Amir2026Group")
    result: list[tuple[str, str]] = []
    for item in raw.split(","):
        username = item.strip()
        if not username:
            continue
        username = username if username.startswith("@") else f"@{username}"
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
    broadcast_delay: float = 0.08
    retention_hours: int = 24


def load_settings() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    admin_raw = os.getenv("ADMIN_ID", "7443004715").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN is missing. Put a NEW token in .env")
    try:
        admin_id = int(admin_raw)
    except ValueError as exc:
        raise RuntimeError("ADMIN_ID must be an integer") from exc

    return Settings(
        bot_token=token,
        admin_id=admin_id,
        contact_username=os.getenv("CONTACT_USERNAME", "@Habib75h6rf55").strip(),
        database_path=Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "bot.db"))),
        log_path=Path(os.getenv("LOG_PATH", str(BASE_DIR / "logs" / "bot.log"))),
        required_chats=_required_chats(),
        broadcast_delay=max(0.05, float(os.getenv("BROADCAST_DELAY", "0.08"))),
    )
