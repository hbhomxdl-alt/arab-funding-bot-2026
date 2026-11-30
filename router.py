from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from handlers.admin import handle_admin_message
from handlers.broadcast import run_broadcast
from handlers.campaigns import handle_campaign_creation_message

logger = logging.getLogger(__name__)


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
    except Exception:
        logger.exception("Message flow failed")
        if update.effective_message:
            await update.effective_message.reply_text("حدث خطأ أثناء معالجة الطلب. لم يتم تأكيد أي عملية غير مكتملة؛ حاول مجددًا أو تواصل مع المدير.")
