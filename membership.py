from __future__ import annotations

import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import Database

logger = logging.getLogger(__name__)


async def build_membership_keyboard(db: Database) -> InlineKeyboardMarkup:
    rows = []
    for chat in await db.get_required_chats():
        rows.append([InlineKeyboardButton(f"انضم إلى {chat['title']}", url=chat["invite_url"])])
    rows.append([InlineKeyboardButton("تحققت من الاشتراك ✅", callback_data="membership:check")])
    return InlineKeyboardMarkup(rows)


async def check_user_memberships(user_id: int, context: ContextTypes.DEFAULT_TYPE, db: Database) -> tuple[bool, list[str], bool]:
    """Return (all_joined, missing_chat_titles, api_error)."""
    missing: list[str] = []
    api_error = False
    for chat in await db.get_required_chats():
        try:
            member = await context.bot.get_chat_member(chat_id=chat["chat_id"], user_id=user_id)
            is_member = member.status in ("member", "administrator", "creator")
            if member.status == "restricted":
                is_member = bool(getattr(member, "is_member", False))
            if not is_member:
                missing.append(chat["title"])
        except Exception as exc:
            logger.warning("Could not verify required chat %s: %s", chat["chat_id"], exc)
            missing.append(chat["title"])
            api_error = True
    return not missing and not api_error, missing, api_error
