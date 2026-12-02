from __future__ import annotations

from datetime import datetime
import logging
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from database import Database
from keyboards import main_menu
from services.membership import build_membership_keyboard, check_user_memberships

logger = logging.getLogger(__name__)

_TIMEZONE = ZoneInfo("Asia/Aden")
_DEFAULT_DAILY_REWARD = 5
_MAX_DAILY_REWARD = 100_000


def _get_admin_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    admin_id = context.application.bot_data.get("admin_id")
    try:
        return int(admin_id) if admin_id is not None else None
    except (TypeError, ValueError):
        return None


def _get_contact_username(context: ContextTypes.DEFAULT_TYPE) -> str:
    raw = str(context.application.bot_data.get("contact_username") or "").strip()
    if not raw:
        return ""
    return raw if raw.startswith("@") else f"@{raw}"


def _parse_daily_reward(raw_value: str) -> int:
    try:
        val = int(raw_value)
        return max(0, min(val, _MAX_DAILY_REWARD))
    except (TypeError, ValueError):
        return _DEFAULT_DAILY_REWARD


async def _safe_answer(query) -> None:
    if not query:
        return
    try:
        await query.answer()
    except BadRequest:
        pass


async def _safe_edit(
    query,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = None,
) -> None:
    if not query:
        return
    try:
        await query.edit_message_text(
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
    except BadRequest as exc:
        if "Message is not modified" in str(exc):
            return
        logger.warning("Failed to edit user message: %s", exc)


async def _gate(query, context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    db: Database = context.application.bot_data["db"]
    admin_id = _get_admin_id(context)
    is_admin = admin_id is not None and user_id == admin_id

    if await db.is_banned(user_id):
        await _safe_edit(query, "🚫 حسابك موقوف عن استخدام البوت.")
        return False

    if not is_admin and (await db.get_setting("maintenance", "0")) == "1":
        await _safe_edit(query, "🛠 البوت في وضع الصيانة حاليًا.")
        return False

    if not is_admin:
        ok, _, api_error = await check_user_memberships(user_id, context, db)
        if not ok:
            msg = (
                "تعذر التحقق من الاشتراك. تأكد من الانضمام وحاول مجددًا."
                if api_error
                else "يجب الاشتراك في القناة والمجموعة أولًا."
            )
            await _safe_edit(query, msg, reply_markup=await build_membership_keyboard(db))
            return False

    return True


async def membership_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await _safe_answer(query)
    if not query or not query.from_user:
        return

    db: Database = context.application.bot_data["db"]
    user_id = query.from_user.id
    admin_id = _get_admin_id(context)
    is_admin = admin_id is not None and user_id == admin_id

    if await db.is_banned(user_id):
        await _safe_edit(query, "🚫 حسابك موقوف عن استخدام البوت.")
        return

    ok, _, api_error = await check_user_memberships(user_id, context, db)
    if not ok:
        text = "لم يكتمل الاشتراك بعد. انضم إلى جميع الجهات المطلوبة ثم أعد التحقق."
        if api_error:
            text += "\nتعذر التحقق من صلاحيات إحدى القنوات؛ يرجى إبلاغ المدير."
        await _safe_edit(query, text, reply_markup=await build_membership_keyboard(db))
        return

    await db.activate_referral(user_id)
    await _safe_edit(
        query,
        "✅ تم التحقق من اشتراكك بنجاح.",
        reply_markup=main_menu(is_admin),
    )


async def user_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await _safe_answer(query)
    if not query or not query.from_user:
        return

    user_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""
    admin_id = _get_admin_id(context)
    is_admin = admin_id is not None and user_id == admin_id

    if not await _gate(query, context, user_id):
        return

    back_home = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]])

    if data == "user:home":
        await _safe_edit(query, "🏠 القائمة الرئيسية", reply_markup=main_menu(is_admin))
        return

    if data == "user:wallet":
        user = await db.get_user(user_id)
        if not user:
            await _safe_edit(query, "تعذر العثور على بيانات حسابك.", reply_markup=back_home)
            return
        transactions = await db.get_transactions(user_id, 8)
        lines = [f"💰 رصيدك: {user['balance']} نقطة", "", "آخر الحركات:"]
        if not transactions:
            lines.append("لا توجد حركات حتى الآن.")
        for tx in transactions:
            amount = int(tx["amount"])
            sign = "+" if amount > 0 else ""
            note = str(tx.get("note") or "")[:70]
            lines.append(f"• {tx['kind']}: {sign}{amount} نقطة — {note}")
        await _safe_edit(query, "\n".join(lines), reply_markup=back_home)
        return

    if data == "user:daily":
        raw_reward = await db.get_setting("daily_reward", str(_DEFAULT_DAILY_REWARD))
        reward = _parse_daily_reward(raw_reward)
        day = datetime.now(_TIMEZONE).date().isoformat()
        ok, balance = await db.claim_daily(user_id, reward, day)
        text = (
            f"🎁 حصلت على {reward} نقاط. رصيدك الآن: {balance}."
            if ok
            else f"استلمت هديتك اليومية من قبل. رصيدك الحالي: {balance}."
        )
        await _safe_edit(query, text, reply_markup=back_home)
        return

    if data == "user:referral":
        me = await context.bot.get_me()
        username = getattr(me, "username", None) or ""
        link = f"https://t.me/{username}?start=ref_{user_id}" if username else f"ref_{user_id}"
        summary = await db.user_summary(user_id)
        referrals_count = int(summary["referrals"]) if summary else 0
        inviter_reward = await db.get_setting("referral_inviter_reward", "10")
        new_reward = await db.get_setting("referral_new_user_reward", "5")
        text = (
            f"👥 رابط دعوتك الخاص:\n{link}\n\n"
            f"تحصل على {inviter_reward} نقطة عند تفعيل إحالة صديق، ويحصل صديقك على {new_reward} نقاط.\n"
            f"عدد الإحالات المفعّلة: {referrals_count}"
        )
        await _safe_edit(query, text, reply_markup=back_home)
        return

    if data == "user:contact":
        contact = _get_contact_username(context)
        contact_label = contact or "الإدارة"
        rows: list[list[InlineKeyboardButton]] = []
        if contact:
            rows.append([InlineKeyboardButton("فتح التواصل", url=f"https://t.me/{contact.lstrip('@')}")])
        rows.append([InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")])
        await _safe_edit(
            query,
            f"🛒 **الشحن والإعلانات**\n\n"
            f"لطلب شحن النقاط أو تمويل قناة/مجموعة أو الإعلان المباشر، تواصل مع: {contact_label}\n\n"
            "أرسل نوع الطلب ومعرفك في البوت وعدد النقاط أو الأعضاء المطلوب.\n\n"
            "لا ترسل كلمات مرور أو رموز دخول لأي شخص.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data == "user:help":
        await _safe_edit(
            query,
            "ℹ️ **طريقة الاستخدام**\n\n"
            "1. اشترك في القناة والمجموعة المطلوبتين.\n"
            "2. استلم الهدية اليومية.\n"
            "3. شارك رابط الإحالة.\n"
            "4. نفّذ المهام المعروضة لجمع النقاط.\n"
            "5. أنشئ حملة بعد امتلاك رصيد كافٍ.\n\n"
            "مكافآت المهام لا تصرف فورًا؛ تُعلّق حتى إعادة التحقق من استمرار العضوية لمدة 24 ساعة.\n"
            "اكتب /stop لإيقاف رسائل الإذاعة الاختيارية.",
            parse_mode="Markdown",
            reply_markup=back_home,
        )
