from __future__ import annotations

import asyncio
import logging
from typing import Any

from telegram import Bot, Message, Update
from telegram.error import Forbidden, RetryAfter, TelegramError
from telegram.ext import ContextTypes

from database import Database

logger = logging.getLogger(__name__)

_DEFAULT_BROADCAST_DELAY = 0.08
_MAX_BROADCAST_DELAY = 10.0
_PROGRESS_INTERVAL = 50


def _get_admin_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    admin_id = context.application.bot_data.get("admin_id")
    try:
        return int(admin_id) if admin_id is not None else None
    except (TypeError, ValueError):
        return None


def _get_broadcast_delay(context: ContextTypes.DEFAULT_TYPE) -> float:
    raw_delay = context.application.bot_data.get("broadcast_delay", _DEFAULT_BROADCAST_DELAY)
    try:
        delay = float(raw_delay)
        if delay != delay:
            return _DEFAULT_BROADCAST_DELAY
        return max(0.0, min(delay, _MAX_BROADCAST_DELAY))
    except (TypeError, ValueError):
        return _DEFAULT_BROADCAST_DELAY


def _extract_user_id(item: Any) -> int | None:
    if isinstance(item, dict):
        raw_id = item.get("user_id") if item.get("user_id") is not None else item.get("id")
    else:
        raw_id = item
    try:
        uid = int(raw_id)
        return uid if uid > 0 else None
    except (TypeError, ValueError):
        return None


def _retry_after_seconds(exc: RetryAfter, default: float = 2.0) -> float:
    retry_after = getattr(exc, "retry_after", default)
    if hasattr(retry_after, "total_seconds"):
        seconds = float(retry_after.total_seconds())
    else:
        try:
            seconds = float(retry_after)
        except (TypeError, ValueError):
            seconds = default
    return max(0.5, seconds) + 1.0


async def _send_to_recipient(
    bot: Bot,
    db: Database,
    user_id: int,
    source_chat_id: int,
    source_message_id: int,
) -> bool:
    try:
        await bot.copy_message(
            chat_id=user_id,
            from_chat_id=source_chat_id,
            message_id=source_message_id,
        )
        return True
    except RetryAfter as exc:
        await asyncio.sleep(_retry_after_seconds(exc))
        try:
            await bot.copy_message(
                chat_id=user_id,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            )
            return True
        except Forbidden:
            await db.set_broadcast_enabled(user_id, False)
            return False
        except TelegramError as retry_exc:
            logger.warning("Broadcast retry failed for %s: %s", user_id, retry_exc)
            return False
    except Forbidden:
        await db.set_broadcast_enabled(user_id, False)
        return False
    except TelegramError as exc:
        logger.warning("Broadcast failed for %s: %s", user_id, exc)
        return False
    except Exception:
        logger.exception("Unexpected broadcast error for %s", user_id)
        return False


async def _safe_edit(message: Message | None, text: str) -> None:
    if not message:
        return
    try:
        await message.edit_text(text)
    except TelegramError as exc:
        logger.debug("Could not update broadcast status message: %s", exc)


async def run_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not update.effective_user or not update.effective_message:
        return False

    admin_id = _get_admin_id(context)
    if admin_id is None or update.effective_user.id != admin_id:
        return False

    if context.user_data.get("flow") != "broadcast":
        return False

    context.user_data.pop("flow", None)
    message = update.effective_message
    db: Database = context.application.bot_data["db"]

    raw_recipients = await db.list_broadcast_users()
    recipients = [uid for item in raw_recipients if (uid := _extract_user_id(item)) is not None]

    if not recipients:
        await message.reply_text("لا يوجد مستخدمون فعّلوا استقبال رسائل الإذاعة.")
        return True

    total = len(recipients)
    status_message = await message.reply_text(
        f"بدأت الإذاعة إلى {total} مستخدم. سيتم الإرسال تدريجيًا واحترام حدود تيليغرام..."
    )

    success = 0
    failed = 0
    delay = _get_broadcast_delay(context)

    for index, user_id in enumerate(recipients, start=1):
        delivered = await _send_to_recipient(
            bot=context.bot,
            db=db,
            user_id=user_id,
            source_chat_id=message.chat_id,
            source_message_id=message.message_id,
        )
        if delivered:
            success += 1
        else:
            failed += 1

        if index % _PROGRESS_INTERVAL == 0 and index < total:
            await _safe_edit(
                status_message,
                f"📢 الإذاعة قيد التنفيذ...\n\nتمت معالجة: {index}/{total}\nنجح: {success} · فشل: {failed}",
            )

        if index < total and delay > 0:
            await asyncio.sleep(delay)

    await _safe_edit(
        status_message,
        f"✅ انتهت الإذاعة.\n\n"
        f"نجح الإرسال: {success}\n"
        f"فشل الإرسال: {failed}\n"
        f"الإجمالي: {total}\n\n"
        f"تم إيقاف الإذاعة تلقائيًا للمستخدمين الذين حظروا البوت.",
    )
    await db.add_admin_log(update.effective_user.id, "broadcast", f"success={success}, failed={failed}")
    return True
