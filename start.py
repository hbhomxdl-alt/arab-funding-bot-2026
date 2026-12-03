from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from campaigns import user_is_member
from database import Database
from keyboards import main_menu
from membership import build_membership_keyboard, check_user_memberships
from user import check_and_notify_24h_leaves

logger = logging.getLogger(__name__)

_FLOW_STATE_KEYS = (
    "flow",
    "flow_data",
    "admin_action",
    "target_user_id",
    "setting_key",
)


def _get_admin_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    admin_id = context.application.bot_data.get("admin_id")
    try:
        return int(admin_id) if admin_id is not None else None
    except (TypeError, ValueError):
        return None


def _parse_start_payload(args: list[str] | None) -> tuple[int | None, str | None]:
    if not args:
        return None, None
    argument = args[0].strip()
    if argument.startswith("ref_"):
        try:
            referrer_id = int(argument[4:])
            return (referrer_id if referrer_id > 0 else None), None
        except ValueError:
            return None, None
    if argument.startswith("gift_"):
        code = argument[5:].strip()
        return None, (code if code else None)
    return None, None


def _clear_user_flows(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in _FLOW_STATE_KEYS:
        context.user_data.pop(key, None)


async def _get_user_balance(db: Database, user_id: int) -> str:
    summary_fn = getattr(db, "user_summary", None)
    if callable(summary_fn):
        try:
            summary = await summary_fn(user_id)
            if isinstance(summary, dict) and summary.get("balance") is not None:
                return str(summary["balance"])
        except Exception:
            logger.debug("Could not fetch user summary balance for %s", user_id)

    balance_fn = getattr(db, "get_balance", None)
    if callable(balance_fn):
        try:
            bal = await balance_fn(user_id)
            if bal is not None:
                return str(bal)
        except Exception:
            logger.debug("Could not fetch user balance for %s", user_id)

    return "0"


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return

    db: Database = context.application.bot_data["db"]
    user = update.effective_user
    msg = update.effective_message
    admin_id = _get_admin_id(context)
    is_admin = admin_id is not None and user.id == admin_id

    referrer, gift_code = _parse_start_payload(context.args)
    await db.ensure_user(user.id, user.username, user.first_name, referrer)

    if await db.is_banned(user.id):
        _clear_user_flows(context)
        await msg.reply_text("🚫 حسابك موقوف عن استخدام البوت. تواصل مع الإدارة عند الحاجة.")
        return

    maintenance = (await db.get_setting("maintenance", "0")) == "1"
    if maintenance and not is_admin:
        await msg.reply_text("🛠 البوت في وضع الصيانة حاليًا. حاول لاحقًا.")
        return

    if not is_admin:
        ok, _, api_error = await check_user_memberships(user.id, context, db)
        if not ok:
            message = "🔒 للوصول إلى البوت، اشترك في القنوات والمجموعات الخاصة بالبوت ثم اضغط زر التحقق."
            if api_error:
                message += "\n\nتعذر التحقق من عضوية واحدة على الأقل؛ يرجى إبلاغ الإدارة بالتأكد من صلاحيات البوت."
            await msg.reply_text(message, reply_markup=await build_membership_keyboard(db))
            return

        forced_list = await db.list_active_forced_campaigns(limit=15)
        missing_forced = []
        for fc in forced_list:
            if int(fc["owner_id"]) == user.id:
                continue
            is_m = await user_is_member(context, fc["chat_id"], user.id)
            if is_m is False:
                missing_forced.append(fc)
        if missing_forced:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup

            rows = [[InlineKeyboardButton(f"📢 {str(fc['chat_title'])[:28]}", url=fc["public_link"])] for fc in missing_forced]
            rows.append([InlineKeyboardButton("✅ تحقق من الاشتراكات", callback_data="membership:check")])
            await msg.reply_text("🔒 للمتابعة، يرجى الاشتراك في القنوات التالية:", reply_markup=InlineKeyboardMarkup(rows))
            return

    await db.activate_referral(user.id)

    leave_notice = await check_and_notify_24h_leaves(db, context, user.id)
    leave_prefix = f"{leave_notice}\n\n" if leave_notice else ""

    gift_notice = ""
    if gift_code:
        status, points, _ = await db.claim_gift_code(gift_code, user.id)
        if status == "claimed":
            gift_notice = f"🎁 **مبروك!** تم استلام هدية بقيمة `{points}` نقطة إلى رصيدك.\n\n"
        elif status == "already_claimed":
            gift_notice = "ℹ️ لقد استلمت هذه الهدية مسبقًا.\n\n"
        elif status == "exhausted":
            gift_notice = "⚠️ انتهى عدد المستفيدين المسموح لهذه الهدية.\n\n"
        else:
            gift_notice = "⚠️ رابط الهدية غير صحيح أو غير متاح.\n\n"

    balance_display = await _get_user_balance(db, user.id)
    display_name = user.first_name or "صديقي"
    labels = await db.get_button_labels()

    welcome_text = (
        f"{leave_prefix}"
        f"{gift_notice}"
        f"أهلًا بك عزيزي {display_name} 👋\n\n"
        "🚀 **بوت تمويل الأمير** — لتمويل القنوات والمجموعات وتبادل النقاط.\n\n"
        f"🆔 الـ ID الخاص بك: `{user.id}`\n"
        f"💎 رصيدك الحالي: `{balance_display}` نقطة\n\n"
        "اختر الخدمة المطلوبة من القائمة:"
    )

    await msg.reply_text(
        welcome_text,
        parse_mode="Markdown",
        reply_markup=main_menu(is_admin, labels),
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

    _clear_user_flows(context)
    await update.effective_message.reply_text("تم إلغاء العملية الحالية.")
