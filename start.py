from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes, CommandHandler

from database import Database
from keyboards import main_menu
from services.membership import build_membership_keyboard, check_user_memberships

logger = logging.getLogger(__name__)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return
    db: Database = context.application.bot_data["db"]
    user = update.effective_user
    referrer = None
    if context.args:
        argument = context.args[0]
        if argument.startswith("ref_"):
            try:
                referrer = int(argument[4:])
            except ValueError:
                referrer = None
    await db.ensure_user(user.id, user.username, user.first_name, referrer)

    if await db.is_banned(user.id):
        await update.effective_message.reply_text("🚫 حسابك موقوف عن استخدام البوت. تواصل مع الإدارة عند الحاجة.")
        return
    maintenance = await db.get_setting("maintenance", "0") == "1"
    if maintenance and user.id != context.application.bot_data["admin_id"]:
        await update.effective_message.reply_text("🛠 البوت في وضع الصيانة حاليًا. حاول لاحقًا.")
        return

    if user.id != context.application.bot_data["admin_id"]:
        ok, _, api_error = await check_user_memberships(user.id, context, db)
        if not ok:
            message = "🔒 للوصول إلى البوت، اشترك في القنوات والمجموعات التالية ثم اضغط زر التحقق."
            if api_error:
                message += "\n\nتعذر التحقق من عضوية واحدة على الأقل؛ يرجى إبلاغ الإدارة بالتأكد من صلاحيات البوت."
            await update.effective_message.reply_text(message, reply_markup=await build_membership_keyboard(db))
            return

    await db.activate_referral(user.id)
    is_admin = user.id == context.application.bot_data["admin_id"]
    await update.effective_message.reply_text(
        f"أهلًا {user.first_name or 'بك'} 👋\n\nمرحبًا بك في بوت التمويل وتبادل النقاط.\nاختر الخدمة من القائمة:",
        reply_markup=main_menu(is_admin),
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return
    db: Database = context.application.bot_data["db"]
    await db.set_broadcast_enabled(update.effective_user.id, False)
    await update.effective_message.reply_text("تم إيقاف رسائل الإذاعة الاختيارية. اكتب /start لإعادة تفعيلها.")


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return
    context.user_data.pop("flow", None)
    context.user_data.pop("flow_data", None)
    context.user_data.pop("admin_action", None)
    await update.effective_message.reply_text("تم إلغاء العملية الحالية.")
