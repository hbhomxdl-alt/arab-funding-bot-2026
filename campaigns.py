from __future__ import annotations

import re

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import Database
from services.campaigns import bot_is_admin_in_chat, user_is_member
from services.membership import check_user_memberships, build_membership_keyboard
from services.security import is_positive_int


async def campaign_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""

    if await db.is_banned(user_id):
        await query.edit_message_text("🚫 حسابك موقوف عن استخدام البوت.")
        return
    if user_id != context.application.bot_data["admin_id"]:
        if await db.get_setting("maintenance", "0") == "1":
            await query.edit_message_text("🛠 البوت في وضع الصيانة حاليًا.")
            return
        ok, _, api_error = await check_user_memberships(user_id, context, db)
        if not ok:
            message = "يجب استكمال الاشتراك أولًا."
            if api_error:
                message = "تعذر التحقق من الاشتراك؛ يرجى إبلاغ المدير."
            await query.edit_message_text(message, reply_markup=await build_membership_keyboard(db))
            return

    if data == "campaigns:list":
        campaigns = await db.list_campaigns("active", 15)
        if not campaigns:
            await query.edit_message_text("لا توجد حملات متاحة حاليًا.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]]))
            return
        rows = []
        for campaign in campaigns:
            if int(campaign["owner_id"]) == user_id:
                continue
            progress = f"{campaign['paid_members']}/{campaign['target_members']}"
            rows.append([InlineKeyboardButton(
                f"{campaign['chat_title'][:22]} · {campaign['reward_per_member']} نقطة · {progress}",
                callback_data=f"campaigns:claim:{campaign['campaign_id']}",
            )])
        rows.append([InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")])
        await query.edit_message_text("📣 الحملات المتاحة\nاختر حملة لفتح رابطها وطلب تنفيذ المهمة:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data == "campaigns:create":
        context.user_data["flow"] = "campaign_chat"
        context.user_data["flow_data"] = {}
        await query.edit_message_text(
            "➕ **إنشاء حملة جديدة**\n\nأرسل معرف القناة أو المجموعة العامة بهذا الشكل: `@username`\n\nيجب أن يكون البوت مشرفًا في القناة/المجموعة حتى يستطيع التحقق من العضوية.\nاكتب /cancel للإلغاء.",
            parse_mode="Markdown",
        )
        return

    if data.startswith("campaigns:claim:"):
        try:
            campaign_id = int(data.rsplit(":", 1)[1])
        except ValueError:
            await query.edit_message_text("معرف الحملة غير صحيح.")
            return
        campaign = await db.get_campaign(campaign_id)
        if not campaign or campaign["status"] != "active":
            await query.edit_message_text("هذه الحملة لم تعد متاحة.")
            return
        if int(campaign["owner_id"]) == user_id:
            await query.edit_message_text("لا يمكنك تنفيذ حملتك بنفسك.")
            return
        await query.edit_message_text(
            f"📣 {campaign['chat_title']}\n\nالمكافأة: {campaign['reward_per_member']} نقطة\nالتقدم: {campaign['paid_members']}/{campaign['target_members']}\n\n1. افتح القناة أو المجموعة وانضم إليها.\n2. ارجع واضغط زر (تحقّق من انضمامي).\n3. تبقى المكافأة معلّقة 24 ساعة ثم يُعاد التحقق من عضويتك.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("فتح القناة/المجموعة", url=campaign["public_link"])],
                [InlineKeyboardButton("تحقّق من انضمامي ✅", callback_data=f"campaigns:verify:{campaign_id}")],
                [InlineKeyboardButton("⬅️ الحملات", callback_data="campaigns:list")],
            ]),
        )
        return

    if data.startswith("campaigns:verify:"):
        try:
            campaign_id = int(data.rsplit(":", 1)[1])
        except ValueError:
            await query.edit_message_text("معرف الحملة غير صحيح.")
            return
        campaign = await db.get_campaign(campaign_id)
        if not campaign or campaign["status"] != "active":
            await query.edit_message_text("الحملة غير متاحة الآن.")
            return
        if int(campaign["owner_id"]) == user_id:
            await query.edit_message_text("لا يمكنك تنفيذ حملتك بنفسك.")
            return
        limiter = context.application.bot_data["rate_limiter"]
        if not limiter.allow(user_id):
            await query.edit_message_text("طلباتك سريعة جدًا. انتظر قليلًا ثم حاول مرة أخرى.")
            return
        member_status = await user_is_member(context, campaign["chat_id"], user_id)
        if member_status is None:
            await query.edit_message_text("تعذر التحقق الآن. حاول لاحقًا.")
            return
        if not member_status:
            await query.edit_message_text("لم نعثر على عضويتك. انضم أولًا ثم أعد المحاولة.")
            return
        created = await db.create_claim(campaign_id, user_id)
        if created:
            await query.edit_message_text(
                "✅ تم تسجيل مشاركتك بنجاح.\n\nمكافأتك الآن معلّقة لمدة 24 ساعة. سيعيد البوت التحقق تلقائيًا، ثم يضيف النقاط إلى رصيدك عند نجاح التحقق.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ الحملات", callback_data="campaigns:list")]]),
            )
        else:
            await query.edit_message_text(
                "تم تسجيل مطالبتك سابقًا، أو أن الحملة لم تعد متاحة. لا يمكن تسجيل المطالبة أكثر من مرة لكل مستخدم.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ الحملات", callback_data="campaigns:list")]]),
            )


async def handle_campaign_creation_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Consume a text message when the user is in the campaign-creation flow."""
    if not update.effective_user or not update.effective_message:
        return False
    if context.user_data.get("flow") not in {"campaign_chat", "campaign_target", "campaign_reward"}:
        return False
    if not update.effective_message.text:
        await update.effective_message.reply_text("أرسل نصًا صالحًا أو اكتب /cancel للإلغاء.")
        return True

    db: Database = context.application.bot_data["db"]
    if await db.is_banned(update.effective_user.id):
        context.user_data.pop("flow", None)
        context.user_data.pop("flow_data", None)
        await update.effective_message.reply_text("حسابك موقوف عن استخدام البوت.")
        return True
    flow = context.user_data.get("flow")
    text = update.effective_message.text.strip()
    uid = update.effective_user.id
    admin_id = context.application.bot_data["admin_id"]
    if await db.is_banned(uid):
        context.user_data.pop("flow", None)
        context.user_data.pop("flow_data", None)
        await update.effective_message.reply_text("حسابك موقوف عن استخدام البوت.")
        return True
    if uid != admin_id:
        if await db.get_setting("maintenance", "0") == "1":
            context.user_data.pop("flow", None)
            context.user_data.pop("flow_data", None)
            await update.effective_message.reply_text("البوت في وضع الصيانة حاليًا.")
            return True
        ok, _, api_error = await check_user_memberships(uid, context, db)
        if not ok:
            context.user_data.pop("flow", None)
            context.user_data.pop("flow_data", None)
            msg = "يجب استكمال الاشتراك الإجباري قبل متابعة إنشاء الحملة."
            if api_error:
                msg += " تعذر التحقق من إحدى الجهات؛ يرجى إبلاغ المدير."
            await update.effective_message.reply_text(msg, reply_markup=await build_membership_keyboard(db))
            return True

    if flow == "campaign_chat":
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", text):
            await update.effective_message.reply_text("صيغة غير صحيحة. أرسل معرفًا عامًا مثل @mychannel.")
            return True
        try:
            chat = await context.bot.get_chat(text)
        except Exception:
            await update.effective_message.reply_text("لم أتمكن من العثور على القناة/المجموعة. تأكد من المعرف وأنها عامة.")
            return True
        if chat.type not in ("channel", "group", "supergroup"):
            await update.effective_message.reply_text("هذا المعرف ليس قناة أو مجموعة.")
            return True
        if not await bot_is_admin_in_chat(context, chat.id):
            await update.effective_message.reply_text(
                "يجب إضافة البوت مشرفًا في القناة/المجموعة أولًا، دون منحه صلاحيات نشر أو حذف غير لازمة. ثم أعد إرسال المعرف."
            )
            return True
        if not getattr(chat, "username", None):
            await update.effective_message.reply_text("النسخة الأولى تدعم القنوات والمجموعات العامة ذات @username فقط.")
            return True
        context.user_data["flow_data"] = {
            "chat_id": str(chat.id),
            "chat_title": chat.title or text,
            "public_link": f"https://t.me/{chat.username}",
        }
        context.user_data["flow"] = "campaign_target"
        await update.effective_message.reply_text("كم عدد الأعضاء المطلوبين؟ أرسل رقمًا من 1 إلى 100000.")
        return True

    if flow == "campaign_target":
        target = is_positive_int(text, 100000)
        if not target:
            await update.effective_message.reply_text("أرسل عددًا صحيحًا موجبًا لا يتجاوز 100000.")
            return True
        context.user_data["flow_data"]["target"] = target
        context.user_data["flow"] = "campaign_reward"
        await update.effective_message.reply_text("كم نقطة مكافأة لكل عضو؟ أرسل رقمًا من 1 إلى 1000.")
        return True

    if flow == "campaign_reward":
        reward = is_positive_int(text, 1000)
        if not reward:
            await update.effective_message.reply_text("أرسل عددًا صحيحًا موجبًا لا يتجاوز 1000.")
            return True
        data = context.user_data.get("flow_data", {})
        target = int(data["target"])
        budget = target * reward
        if budget > 1_000_000:
            await update.effective_message.reply_text("ميزانية الحملة كبيرة جدًا. خفّض العدد أو المكافأة.")
            return True
        ok, campaign_id, balance = await db.create_campaign(
            uid, data["chat_id"], data["chat_title"], data["public_link"], target, reward
        )
        context.user_data.pop("flow", None)
        context.user_data.pop("flow_data", None)
        if not ok:
            await update.effective_message.reply_text(f"رصيدك غير كافٍ. الميزانية المطلوبة {budget} نقطة، ورصيدك المتاح {balance} نقطة.")
            return True
        await update.effective_message.reply_text(
            f"✅ تم تسجيل الحملة رقم #{campaign_id}.\n\nالميزانية المحجوزة: {budget} نقطة.\nالرصيد المتبقي: {balance} نقطة.\n\nالحملة الآن قيد مراجعة المدير ولن تظهر للمستخدمين حتى اعتمادها."
        )
        return True
    return False
