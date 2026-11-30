from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import Database
from keyboards import main_menu
from services.membership import build_membership_keyboard, check_user_memberships


async def _gate(query, context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    db: Database = context.application.bot_data["db"]
    admin_id = context.application.bot_data["admin_id"]
    if await db.is_banned(user_id):
        await query.edit_message_text("🚫 حسابك موقوف عن استخدام البوت.")
        return False
    if user_id != admin_id and await db.get_setting("maintenance", "0") == "1":
        await query.edit_message_text("🛠 البوت في وضع الصيانة حاليًا.")
        return False
    if user_id != admin_id:
        ok, _, api_error = await check_user_memberships(user_id, context, db)
        if not ok:
            msg = "تعذر التحقق من الاشتراك. تأكد من الانضمام وحاول مجددًا." if api_error else "يجب الاشتراك في القناة والمجموعة أولًا."
            await query.edit_message_text(msg, reply_markup=await build_membership_keyboard(db))
            return False
    return True


async def membership_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    db: Database = context.application.bot_data["db"]
    user_id = query.from_user.id
    if await db.is_banned(user_id):
        await query.edit_message_text("🚫 حسابك موقوف عن استخدام البوت.")
        return
    ok, _, api_error = await check_user_memberships(user_id, context, db)
    if not ok:
        text = "لم يكتمل الاشتراك بعد. انضم إلى جميع الجهات المطلوبة ثم أعد التحقق."
        if api_error:
            text += "\nتعذر التحقق من صلاحيات إحدى القنوات؛ يرجى إبلاغ المدير."
        await query.edit_message_text(text, reply_markup=await build_membership_keyboard(db))
        return
    await db.activate_referral(user_id)
    await query.edit_message_text("✅ تم التحقق من اشتراكك بنجاح.", reply_markup=main_menu(user_id == context.application.bot_data["admin_id"]))


async def user_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""

    if data == "user:home":
        if not await _gate(query, context, user_id):
            return
        await query.edit_message_text("🏠 القائمة الرئيسية", reply_markup=main_menu(user_id == context.application.bot_data["admin_id"]))
        return

    if not await _gate(query, context, user_id):
        return

    if data == "user:wallet":
        user = await db.get_user(user_id)
        transactions = await db.get_transactions(user_id, 8)
        lines = [f"💰 رصيدك: {user['balance']} نقطة", "", "آخر الحركات:"]
        if not transactions:
            lines.append("لا توجد حركات حتى الآن.")
        for tx in transactions:
            sign = "+" if int(tx["amount"]) > 0 else ""
            lines.append(f"• {tx['kind']}: {sign}{tx['amount']} نقطة — {tx['note'][:70]}")
        await query.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]]))

    elif data == "user:daily":
        reward = int(await db.get_setting("daily_reward", "5"))
        day = datetime.now(ZoneInfo("Asia/Aden")).date().isoformat()
        ok, balance = await db.claim_daily(user_id, reward, day)
        text = f"🎁 حصلت على {reward} نقاط. رصيدك الآن: {balance}." if ok else f"استلمت هديتك اليومية من قبل. رصيدك الحالي: {balance}."
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]]))

    elif data == "user:referral":
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start=ref_{user_id}"
        user = await db.user_summary(user_id)
        inviter_reward = await db.get_setting("referral_inviter_reward", "10")
        new_reward = await db.get_setting("referral_new_user_reward", "5")
        text = (
            f"👥 رابط دعوتك الخاص:\n{link}\n\n"
            f"تحصل على {inviter_reward} نقطة عند تفعيل إحالة صديق، ويحصل صديقك على {new_reward} نقاط.\n"
            f"عدد الإحالات المفعّلة: {user['referrals']}"
        )
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]]))

    elif data == "user:contact":
        contact = context.application.bot_data["contact_username"]
        await query.edit_message_text(
            f"🛒 **الشحن والإعلانات**\n\nلطلب شحن النقاط أو تمويل قناة/مجموعة أو الإعلان المباشر، تواصل مع: {contact}\n\nأرسل نوع الطلب ومعرفك في البوت وعدد النقاط أو الأعضاء المطلوب.\n\nلا ترسل كلمات مرور أو رموز دخول لأي شخص.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("فتح التواصل", url=f"https://t.me/{contact.lstrip('@')}")],
                [InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")],
            ]),
        )

    elif data == "user:help":
        await query.edit_message_text(
            "ℹ️ **طريقة الاستخدام**\n\n1. اشترك في القناة والمجموعة المطلوبتين.\n2. استلم الهدية اليومية.\n3. شارك رابط الإحالة.\n4. نفّذ المهام المعروضة لجمع النقاط.\n5. أنشئ حملة بعد امتلاك رصيد كافٍ.\n\nمكافآت المهام لا تصرف فورًا؛ تُعلّق حتى إعادة التحقق من استمرار العضوية لمدة 24 ساعة.\nاكتب /stop لإيقاف رسائل الإذاعة الاختيارية.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]]),
        )
