from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.error import Forbidden, RetryAfter, TelegramError
from telegram.ext import ContextTypes

from database import Database

logger = logging.getLogger(__name__)


async def run_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not update.effective_user or not update.effective_message:
        return False
    if update.effective_user.id != context.application.bot_data["admin_id"]:
        return False
    if context.user_data.get("flow") != "broadcast":
        return False

    db: Database = context.application.bot_data["db"]
    recipients = await db.list_broadcast_users()
    message = update.effective_message
    context.user_data.pop("flow", None)
    if not recipients:
        await message.reply_text("لا يوجد مستخدمون فعّلوا استقبال رسائل الإذاعة.")
        return True

    status_message = await message.reply_text(f"بدأت الإذاعة إلى {len(recipients)} مستخدم. سيتم الإرسال تدريجيًا واحترام حدود تيليغرام...")
    success = 0
    failed = 0
    delay = context.application.bot_data["broadcast_delay"]

    for index, user_id in enumerate(recipients, start=1):
        try:
            await context.bot.copy_message(
                chat_id=user_id,
                from_chat_id=message.chat_id,
                message_id=message.message_id,
            )
            success += 1
        except RetryAfter as exc:
            retry_after = getattr(exc, "retry_after", 2)
            wait = (retry_after.total_seconds() if hasattr(retry_after, "total_seconds") else float(retry_after)) + 1
            await asyncio.sleep(wait)
            try:
                await context.bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=message.chat_id,
                    message_id=message.message_id,
                )
                success += 1
            except Forbidden:
                failed += 1
                await db.set_broadcast_enabled(user_id, False)
            except TelegramError as retry_exc:
                failed += 1
                logger.warning("Broadcast retry failed for %s: %s", user_id, retry_exc)
        except Forbidden:
            failed += 1
            await db.set_broadcast_enabled(user_id, False)
        except TelegramError as exc:
            failed += 1
            logger.warning("Broadcast failed for %s: %s", user_id, exc)
        except Exception:
            failed += 1
            logger.exception("Unexpected broadcast error for %s", user_id)
        await asyncio.sleep(delay)
        if index % 50 == 0:
            try:
                await status_message.edit_text(
                    f"📢 الإذاعة قيد التنفيذ...\n\nتمت معالجة: {index}/{len(recipients)}\nنجح: {success} · فشل: {failed}"
                )
            except TelegramError:
                logger.debug("Could not refresh broadcast progress message")

    await status_message.edit_text(
        f"✅ انتهت الإذاعة.\n\nنجح الإرسال: {success}\nفشل الإرسال: {failed}\nالإجمالي: {len(recipients)}\n\nتم إيقاف الإذاعة تلقائيًا للمستخدمين الذين حظروا البوت."
    )
    await db.add_admin_log(update.effective_user.id, "broadcast", f"success={success}, failed={failed}")
    return True
