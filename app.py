from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import load_settings
from database import Database
from handlers.admin import admin_callback
from handlers.campaigns import campaign_callback
from handlers.router import message_router
from handlers.start import cancel_command, start_command, stop_command
from handlers.user import membership_callback, user_callback
from services.campaigns import process_due_claims
from services.security import RateLimiter

logger = logging.getLogger(__name__)

_DEFAULT_RATE_LIMIT_MAX_EVENTS = 6
_DEFAULT_RATE_LIMIT_PERIOD_SECONDS = 10
_CLAIM_CHECK_INTERVAL_SECONDS = 300
_BACKUP_INTERVAL_SECONDS = 24 * 60 * 60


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
