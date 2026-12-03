from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from campaigns import user_is_member
from database import Database
from keyboards import main_menu
from membership import build_membership_keyboard, check_user_memberships

logger = logging.getLogger(__name__)

_TIMEZONE = ZoneInfo("Asia/Aden")
_DEFAULT_DAILY_REWARD = 5
_MAX_DAILY_REWARD = 100_000
_HOLD_HOURS = 24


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


async def check_and_notify_24h_leaves(
    db: Database,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
) -> str:
    """Check paid campaign claims within 24h; if user left, deduct only joined points and format notice."""
    list_recent_paid = getattr(db, "get_recent_paid_claims", None)
    clawback_fn = getattr(db, "clawback_join_reward", None)
    if not callable(list_recent_paid) or not callable(clawback_fn):
        return ""

    cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=_HOLD_HOURS)).isoformat(timespec="seconds")
    recent_claims = await list_recent_paid(cutoff_iso, user_id=user_id)
    if not recent_claims:
        return ""

    notices: list[str] = []
    for claim in recent_claims:
        verified_raw = claim.get("verified_at")
        if not verified_raw:
            continue
        try:
            verified_dt = datetime.fromisoformat(str(verified_raw))
            if verified_dt.tzinfo is None:
                verified_dt = verified_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue

        if datetime.now(timezone.utc) - verified_dt > timedelta(hours=_HOLD_HOURS):
            continue

        member_status = await user_is_member(context, claim["chat_id"], user_id)
        if member_status is not False:
            continue

        reward = int(claim.get("reward_per_member") or 0)
        if reward <= 0:
            continue

        user_before = await db.get_user(user_id) or {}
        bal_before = int(user_before.get("balance") or 0)

        deducted_total = await clawback_fn(
            claim_id=int(claim["claim_id"]),
            campaign_id=int(claim["campaign_id"]),
            user_id=user_id,
            amount=reward,
        )
        if not deducted_total:
            continue

        user_after = await db.get_user(user_id) or {}
        bal_after = int(user_after.get("balance") or 0)
        debt_after = int(user_after.get("join_debt") or 0)
        deducted_from_bal = max(0, bal_before - bal_after)
        chat_name = str(claim.get("chat_title") or claim.get("chat_id") or "القناة/المجموعة")

        if bal_before <= 0:
            notices.append(
                f"⚠️ تم خصم/استرداد `{deducted_total}` نقطة من نقاط الانضمام بسبب مغادرتك **{chat_name}** قبل انتهاء 24 ساعة.\n"
                f"• رصيدك الحالي: `{bal_after}` نقطة\n"
                f"• عليك سالب نقاط الانضمام: `-{debt_after}` نقطة (النقاط التي أخذتها أثناء الانضمام، وسيتم خصمها تلقائيًا عند توفر نقاط لاحقًا)."
            )
        elif debt_after > 0:
            notices.append(
                f"⚠️ تم خصم `{deducted_from_bal}` نقطة من رصيدك بسبب مغادرتك **{chat_name}** قبل انتهاء 24 ساعة (من أصل `{deducted_total}` نقطة انضمام).\n"
                f"• رصيدك المتبقي: `{bal_after}` نقطة\n"
                f"• السالب المتبقي عليك من نقاط الانضمام: `-{debt_after}` نقطة."
            )
        else:
            notices.append(
                f"⚠️ تم خصم/استرداد `{deducted_total}` نقطة من نقاط الانضمام بسبب مغادرتك **{chat_name}** قبل انتهاء 24 ساعة.\n"
                f"• رصيدك الحالي: `{bal_after}` نقطة."
            )

    return "\n\n".join(notices)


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
                else "يجب الاشتراك في القناة والمجموعة الخاصة بالبوت أولًا."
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
    leave_notice = await check_and_notify_24h_leaves(db, context, user_id)
    prefix = f"{leave_notice}\n\n" if leave_notice else ""
    await _safe_edit(
        query,
        f"{prefix}✅ تم التحقق من اشتراكك بنجاح.",
        parse_mode="Markdown",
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

    leave_notice = await check_and_notify_24h_leaves(db, context, user_id)
    back_home = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]])

    if data == "user:home":
        home_text = f"{leave_notice}\n\n🏠 القائمة الرئيسية" if leave_notice else "🏠 القائمة الرئيسية"
        await _safe_edit(query, home_text, parse_mode="Markdown", reply_markup=main_menu(is_admin))
        return

    if data == "user:wallet":
        user = await db.get_user(user_id)
        if not user:
            await _safe_edit(query, "تعذر العثور على بيانات حسابك.", reply_markup=back_home)
            return
        debt = int(user.get("join_debt") or 0)
        transactions = await db.get_transactions(user_id, 8)
        lines = [f"💰 رصيدك: {user['balance']} نقطة"]
        if debt > 0:
            lines.append(f"🔻 سالب نقاط الانضمام المستحقة للخصم: -{debt} نقطة")
        lines.extend(["", "آخر الحركات:"])
        if not transactions:
            lines.append("لا توجد حركات حتى الآن.")
        for tx in transactions:
            amount = int(tx["amount"])
            sign = "+" if amount > 0 else ""
            note = str(tx.get("note") or "")[:70]
            lines.append(f"• {tx['kind']}: {sign}{amount} نقطة — {note}")
        if leave_notice:
            lines = [leave_notice, "", *lines]
        await _safe_edit(query, "\n".join(lines), parse_mode="Markdown", reply_markup=back_home)
        return

    if data == "user:daily":
        raw_reward = await db.get_setting("daily_reward", str(_DEFAULT_DAILY_REWARD))
        reward = _parse_daily_reward(raw_reward)
        day = datetime.now(_TIMEZONE).date().isoformat()
        ok, balance = await db.claim_daily(user_id, reward, day)
        user_now = await db.get_user(user_id) or {}
        debt_now = int(user_now.get("join_debt") or 0)

        if ok:
            text = f"🎁 حصلت على {reward} نقاط. رصيدك الآن: {balance}."
            if debt_now > 0:
                text += f"\n🔻 لا يزال عليك سالب نقاط انضمام: -{debt_now} نقطة."
        else:
            text = f"استلمت هديتك اليومية من قبل. رصيدك الحالي: {balance}."

        if leave_notice:
            text = f"{leave_notice}\n\n{text}"
        await _safe_edit(query, text, parse_mode="Markdown", reply_markup=back_home)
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
        if leave_notice:
            text = f"{leave_notice}\n\n{text}"
        await _safe_edit(query, text, parse_mode="Markdown", reply_markup=back_home)
        return

    if data == "user:contact":
        contact = _get_contact_username(context)
        contact_label = contact or "الإدارة"
        rows: list[list[InlineKeyboardButton]] = []
        if contact:
            rows.append([InlineKeyboardButton("فتح التواصل", url=f"https://t.me/{contact.lstrip('@')}")])
        rows.append([InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")])
        body = (
            f"🛒 **الشحن والإعلانات**\n\n"
            f"لطلب شحن النقاط أو تمويل قناة/مجموعة أو الإعلان المباشر، تواصل مع: {contact_label}\n\n"
            "أرسل نوع الطلب ومعرفك في البوت وعدد النقاط أو الأعضاء المطلوب.\n\n"
            "لا ترسل كلمات مرور أو رموز دخول لأي شخص."
        )
        if leave_notice:
            body = f"{leave_notice}\n\n{body}"
        await _safe_edit(
            query,
            body,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data == "user:help":
        body = (
            "ℹ️ **طريقة الاستخدام**\n\n"
            "1. اشترك في القناة والمجموعة الخاصة بالبوت.\n"
            "2. استلم الهدية اليومية.\n"
            "3. شارك رابط الإحالة.\n"
            "4. نفّذ المهام المعروضة لجمع النقاط.\n"
            "5. أنشئ تمويلًا بعد امتلاك رصيد كافٍ.\n\n"
            "مكافآت المهام لا تصرف فورًا؛ تُعلّق حتى إعادة التحقق لمدة 24 ساعة، وفي حال المغادرة قبل 24 ساعة تُخصم نقاط الانضمام فقط.\n"
            "اكتب /stop لإيقاف رسائل الإذاعة الاختيارية."
        )
        if leave_notice:
            body = f"{leave_notice}\n\n{body}"
        await _safe_edit(
            query,
            body,
            parse_mode="Markdown",
            reply_markup=back_home,
        )
