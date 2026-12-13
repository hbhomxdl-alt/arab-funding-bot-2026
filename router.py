from __future__ import annotations

import logging

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from admin import handle_admin_message
from broadcast import run_broadcast
from campaigns import handle_campaign_creation_message
from user import handle_user_flow_message

logger = logging.getLogger(__name__)

_FALLBACK_ERROR_MESSAGE = (
    "حدث خطأ أثناء معالجة الطلب. لم يتم تأكيد أي عملية غير مكتملة؛ حاول مجددًا أو تواصل مع المدير."
)


async def _safe_notify_error(update: Update) -> None:
    message = update.effective_message if update else None
    if message is None:
        return
    try:
        await message.reply_text(_FALLBACK_ERROR_MESSAGE)
    except TelegramError as notify_exc:
        logger.warning("Failed to send fallback error reply: %s", notify_exc)


async def message_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Route non-command text/media into the currently active guided flow."""
    try:
        # Order matters: broadcast accepts text, photos and other Telegram media.
        if await run_broadcast(update, context):
            return
        if await handle_admin_message(update, context):
            return
        if await handle_campaign_creation_message(update, context):
            return
        if await handle_user_flow_message(update, context):
            return
    except Exception:
        user_id = update.effective_user.id if update and update.effective_user else None
        user_data = getattr(context, "user_data", None)
        active_flow = user_data.get("flow") if isinstance(user_data, dict) else None
        logger.exception("Message flow failed (user_id=%s, flow=%s)", user_id, active_flow)
        await _safe_notify_error(update)
