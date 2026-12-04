from __future__ import annotations

import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import random
from typing import Any

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from admin import admin_callback
from campaigns import campaign_callback, process_due_claims
from config import load_settings
from database import Database
from router import message_router
from security import RateLimiter
from start import cancel_command, start_command, stop_command
from user import membership_callback, user_callback

logger = logging.getLogger(__name__)

_DEFAULT_RATE_LIMIT_MAX_EVENTS = 6
_DEFAULT_RATE_LIMIT_PERIOD_SECONDS = 10
_CLAIM_CHECK_INTERVAL_SECONDS = 300
_WORKER_JOIN_INTERVAL_SECONDS = 25
_WORKER_LEAVE_INTERVAL_SECONDS = 45
_BACKUP_INTERVAL_SECONDS = 24 * 60 * 60


class TelethonWorkerShield:
    """طبقة حماية لحسابات Telethon: تثبيت هوية الجهاز، تأخير عشوائي، ومعالجة القيود."""

    def __init__(self, worker_row: dict[str, Any]):
        self.row = worker_row
        self.client = None

    async def __aenter__(self):
        try:
            from telethon import TelegramClient
        except ImportError as exc:
            raise RuntimeError("مكتبة telethon غير مثبتة. ثبّتها عبر: pip install telethon") from exc

        proxy_cfg = None
        raw_proxy = self.row.get("proxy_json")
        if raw_proxy:
            try:
                parsed = json.loads(raw_proxy)
                if isinstance(parsed, (list, tuple)) and len(parsed) >= 3:
                    proxy_cfg = tuple(parsed)
            except Exception:
                proxy_cfg = None

        self.client = TelegramClient(
            session=str(self.row["session_path"]),
            api_id=int(self.row["api_id"]),
            api_hash=str(self.row["api_hash"]),
            proxy=proxy_cfg,
            device_model=str(self.row.get("device_model") or "Samsung SM-J260F"),
            system_version=str(self.row.get("system_version") or "Android 8.1.0"),
            app_version=str(self.row.get("app_version") or "10.14.5"),
        )
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise PermissionError("الجلسة غير مسجلة دخول")

        # تأخير عشوائي بسيط لتخفيف الشك
        delay = random.uniform(4.0, 11.0) if int(self.row.get("shield_enabled", 1)) == 1 else random.uniform(1.0, 3.0)
        await asyncio.sleep(delay)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.client is not None:
            try:
                await asyncio.sleep(random.uniform(2.0, 6.0))
                await self.client.disconnect()
            except Exception:
                pass

    @staticmethod
    def _resolve_target(row: dict[str, Any]) -> Any:
        link = str(row.get("public_link") or "").strip()
        chat_id = str(row.get("chat_id") or "").strip()
        if link:
            return link
        if chat_id.lstrip("-").isdigit():
            return int(chat_id)
        return chat_id

    async def join_and_react_last_post(self, emoticon: str = "👍") -> tuple[str, int, str]:
        """يرجع: (النتيجة, مدة الانتظار بالثواني إن وجدت, رسالة الخطأ)"""
        from telethon.errors import (
            AuthKeyUnregisteredError,
            ChannelPrivateError,
            FloodWaitError,
            UserBannedInChannelError,
            UserDeactivatedBanError,
        )
        from telethon.tl.functions.channels import JoinChannelRequest
        from telethon.tl.functions.messages import SendReactionRequest
        from telethon.tl.types import ReactionEmoji

        target = self._resolve_target(self.row)
        try:
            await self.client(JoinChannelRequest(target))
            await asyncio.sleep(random.uniform(3.0, 8.0))

            messages = await self.client.get_messages(target, limit=1)
            if messages:
                last_msg = messages[0]
                try:
                    await self.client(
                        SendReactionRequest(
                            peer=target,
                            msg_id=last_msg.id,
                            reaction=[ReactionEmoji(emoticon=emoticon)],
                        )
                    )
                except Exception:
                    # قد لا تدعم بعض القنوات التفاعل المباشر؛ نعتبر الانضمام ناجحاً
                    pass

            return "joined", 0, ""
        except FloodWaitError as e:
            return "flood_wait", int(e.seconds), f"FloodWait {e.seconds}s"
        except (UserDeactivatedBanError, AuthKeyUnregisteredError) as e:
            return "banned", 0, str(e)
        except (ChannelPrivateError, UserBannedInChannelError) as e:
            return "failed", 0, str(e)
        except Exception as e:
            return "failed", 0, f"{type(e).__name__}: {e}"

    async def leave_target(self) -> tuple[str, int, str]:
        from telethon.errors import (
            AuthKeyUnregisteredError,
            FloodWaitError,
            UserDeactivatedBanError,
        )
        from telethon.tl.functions.channels import LeaveChannelRequest

        target = self._resolve_target(self.row)
        try:
            await self.client(LeaveChannelRequest(target))
            return "left", 0, ""
        except FloodWaitError as e:
            return "flood_wait", int(e.seconds), f"FloodWait {e.seconds}s"
        except (UserDeactivatedBanError, AuthKeyUnregisteredError) as e:
            return "banned", 0, str(e)
        except Exception as e:
            return "failed", 0, f"{type(e).__name__}: {e}"


def configure_logging(log_path: Path | str) -> None:
    resolved_log_path = Path(log_path)
    resolved_log_path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")

    file_handler = RotatingFileHandler(
        resolved_log_path,
        maxBytes=3_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)


async def post_init(application: Application) -> None:
    settings = application.bot_data["settings"]
    db = Database(Path(settings.database_path))
    await db.connect()
    if getattr(settings, "required_chats", None):
        await db.seed_required_chats(settings.required_chats)
    application.bot_data["db"] = db

    await application.bot.set_my_commands([
        BotCommand("start", "فتح القائمة الرئيسية"),
        BotCommand("stop", "إيقاف رسائل الإذاعة الاختيارية"),
        BotCommand("cancel", "إلغاء العملية الحالية"),
    ])
    logger.info("Bot initialized. Database: %s", settings.database_path)


async def post_shutdown(application: Application) -> None:
    db: Database | None = application.bot_data.get("db")
    if db is not None:
        await db.close()
    logger.info("Bot shutdown complete")


async def backup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db: Database | None = context.application.bot_data.get("db")
    settings = context.application.bot_data.get("settings")
    if db is None or settings is None:
        logger.warning("Skipping scheduled backup: database or settings not initialized")
        return

    try:
        backup_dir = Path(settings.database_path).parent / "backups"
        backup_path = await db.create_backup(backup_dir)
        logger.info("SQLite backup created: %s", backup_path)
    except Exception:
        logger.exception("Scheduled SQLite backup failed")


async def worker_join_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """تنفيذ الانضمام والتفاعل على آخر منشور بشكل متدرج وبطيء."""
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        return

    enabled = await db.get_setting("fake_accounts_auto_enabled", "0")
    if enabled != "1":
        return

    due_joins = await db.get_due_worker_joins(limit=3)
    for item in due_joins:
        worker_id = int(item["worker_id"])
        assignment_id = int(item["assignment_id"])
        emoji = str(item.get("react_emoji") or "👍")
        try:
            async with TelethonWorkerShield(item) as shield:
                status, wait_sec, err = await shield.join_and_react_last_post(emoticon=emoji)

            if status == "joined":
                await db.mark_worker_joined(assignment_id=assignment_id, worker_id=worker_id)
            elif status == "flood_wait":
                await db.set_worker_status(worker_id, "active", cooldown_seconds=max(30, wait_sec), error_msg=err)
            elif status == "banned":
                await db.set_worker_status(worker_id, "banned", cooldown_seconds=0, error_msg=err)
            else:
                await db.set_worker_status(worker_id, "active", cooldown_seconds=120, error_msg=err)
        except Exception as exc:
            logger.warning("Worker join error (worker_id=%s): %s", worker_id, exc)
            await db.set_worker_status(worker_id, "active", cooldown_seconds=120, error_msg=str(exc))

        await asyncio.sleep(random.uniform(5.0, 12.0))


async def worker_leave_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """تنفيذ المغادرة التلقائية بعد انتهاء مدة البقاء (24-48 ساعة)."""
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        return

    due_leaves = await db.get_due_worker_leaves(limit=3)
    for item in due_leaves:
        worker_id = int(item["worker_id"])
        assignment_id = int(item["assignment_id"])
        try:
            async with TelethonWorkerShield(item) as shield:
                status, wait_sec, err = await shield.leave_target()

            if status == "left":
                await db.mark_worker_left(assignment_id=assignment_id, worker_id=worker_id)
            elif status == "flood_wait":
                await db.set_worker_status(worker_id, "active", cooldown_seconds=max(30, wait_sec), error_msg=err)
            elif status == "banned":
                await db.set_worker_status(worker_id, "banned", cooldown_seconds=0, error_msg=err)
        except Exception as exc:
            logger.warning("Worker leave error (worker_id=%s): %s", worker_id, exc)

        await asyncio.sleep(random.uniform(5.0, 12.0))


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    update_id = getattr(update, "update_id", None)
    if error:
        logger.error(
            "Unhandled update exception (update_id=%s)",
            update_id,
            exc_info=(type(error), error, error.__traceback__),
        )
    else:
        logger.error("Unhandled update exception without error details (update_id=%s)", update_id)


def main() -> None:
    settings = load_settings()
    configure_logging(settings.log_path)

    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN is missing in configuration.")

    application = (
        Application.builder()
        .token(settings.bot_token)
        .concurrent_updates(16)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    application.bot_data["settings"] = settings
    application.bot_data["admin_id"] = settings.admin_id
    application.bot_data["contact_username"] = settings.contact_username
    application.bot_data["broadcast_delay"] = settings.broadcast_delay
    application.bot_data["retention_hours"] = settings.retention_hours
    application.bot_data["rate_limiter"] = RateLimiter(
        max_events=_DEFAULT_RATE_LIMIT_MAX_EVENTS,
        period_seconds=_DEFAULT_RATE_LIMIT_PERIOD_SECONDS,
    )

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("stop", stop_command))
    application.add_handler(CommandHandler("cancel", cancel_command))

    application.add_handler(CallbackQueryHandler(membership_callback, pattern=r"^membership:"))
    application.add_handler(CallbackQueryHandler(user_callback, pattern=r"^user:"))
    application.add_handler(CallbackQueryHandler(campaign_callback, pattern=r"^campaigns:"))
    application.add_handler(CallbackQueryHandler(admin_callback, pattern=r"^admin:"))

    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, message_router))
    application.add_error_handler(error_handler)

    if application.job_queue:
        application.job_queue.run_repeating(
            process_due_claims,
            interval=_CLAIM_CHECK_INTERVAL_SECONDS,
            first=45,
            name="verify_pending_campaign_claims",
        )
        application.job_queue.run_repeating(
            worker_join_job,
            interval=_WORKER_JOIN_INTERVAL_SECONDS,
            first=60,
            name="worker_join_and_react_loop",
        )
        application.job_queue.run_repeating(
            worker_leave_job,
            interval=_WORKER_LEAVE_INTERVAL_SECONDS,
            first=90,
            name="worker_scheduled_leave_loop",
        )
        application.job_queue.run_repeating(
            backup_job,
            interval=_BACKUP_INTERVAL_SECONDS,
            first=90,
            name="sqlite_daily_backup",
        )
    else:
        raise RuntimeError("JobQueue is unavailable. Install python-telegram-bot[job-queue].")

    logger.info("Starting Telegram polling")
    application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
