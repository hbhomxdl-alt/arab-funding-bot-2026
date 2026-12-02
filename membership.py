from __future__ import annotations

import logging
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import Database

logger = logging.getLogger(__name__)

_ACTIVE_MEMBER_STATUSES = {"member", "administrator", "creator"}
_MAX_BUTTON_TEXT_LEN = 60


def _normalize_chat_id(raw_chat_id: Any) -> int | str:
    if isinstance(raw_chat_id, int):
        return raw_chat_id
    text = str(raw_chat_id or "").strip()
    if not text:
        return ""
    if text.startswith("@"):
        return text
    try:
        return int(text)
    except ValueError:
        return text


def _normalize_invite_url(raw_url: Any, chat_id: Any) -> str | None:
    url = str(raw_url or "").strip()
    if url.startswith(("https://", "http://")):
        return url
    chat_str = str(chat_id or "").strip()
    if chat_str.startswith("@") and len(chat_str) > 1:
        return f"https://t.me/{chat_str[1:]}"
    return None


def _format_chat_title(chat: dict[str, Any]) -> str:
    title = str(chat.get("title") or chat.get("chat_id") or "القناة/المجموعة").strip()
    return title[:_MAX_BUTTON_TEXT_LEN] if title else "القناة/المجموعة"


async def build_membership_keyboard(db: Database) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    chats = await db.get_required_chats()

    for chat in chats:
        title = _format_chat_title(chat)
        invite_url = _normalize_invite_url(chat.get("invite_url"), chat.get("chat_id"))
        if invite_url:
            rows.append([InlineKeyboardButton(f"انضم إلى {title}", url=invite_url)])

    rows.append([InlineKeyboardButton("تحققت من الاشتراك ✅", callback_data="membership:check")])
    return InlineKeyboardMarkup(rows)


async def check_user_memberships(
    user_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
) -> tuple[bool, list[str], bool]:
    """Return (all_joined, missing_chat_titles, api_error)."""
    missing: list[str] = []
    api_error = False
    chats = await db.get_required_chats()

    for chat in chats:
        title = _format_chat_title(chat)
        chat_target = _normalize_chat_id(chat.get("chat_id"))
        if chat_target == "":
            logger.warning("Skipping required chat with empty chat_id: %s", chat)
            missing.append(title)
            api_error = True
            continue

        try:
            member = await context.bot.get_chat_member(chat_id=chat_target, user_id=user_id)
            status = getattr(member, "status", None)
            if status in _ACTIVE_MEMBER_STATUSES:
                is_member = True
            elif status == "restricted":
                is_member = bool(getattr(member, "is_member", False))
            else:
                is_member = False

            if not is_member:
                missing.append(title)
        except Exception as exc:
            logger.warning("Could not verify required chat %s: %s", chat_target, exc)
            missing.append(title)
            api_error = True

    all_joined = (not missing) and (not api_error)
    return all_joined, missing, api_error
