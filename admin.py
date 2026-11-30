from __future__ import annotations

import re

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import Database
from keyboards import admin_menu
from services.security import is_positive_int


async def _is_admin(query, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if query.from_user.id != context.application.bot_data["admin_id"]:
        await query.answer("هذه اللوحة مخصصة للمدير فقط.", show_alert=True)
        return False
    await query.answer()
    return True


def _settings_keyboard(maintenance: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("تعديل الهدية اليومية", callback_data="admin:setting:daily_reward"), InlineKeyboardButton("تعديل مكافأة الداعي", callback_data="admin:setting:referral_inviter_reward")],
        [InlineKeyboardButton("تعديل مكافأة المدعو", callback_data="admin:setting:referral_new_user_reward")],
        [InlineKeyboardButton(f"الصيانة: {'مفعّلة' if maintenance else 'متوقفة'} 🔄", callback_data="admin:maintenance:toggle")],
        [InlineKeyboardButton("➕ إضافة اشتراك إجباري", callback_data="admin:required:add"), InlineKeyboardButton("➖ إزالة اشتراك", callback_data="admin:required:list")],
        [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
    ])


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await _is_admin(query, context):
        return
    db: Database = context.application.bot_data["db"]
    data = query.data or ""

    if data == "admin:home":
        await query.edit_message_text("🛠 **لوحة تحكم المدير**\nاختر القسم:", parse_mode="Markdown", reply_markup=admin_menu())
        return

    if data == "admin:stats":
        stats = await db.admin_stats()
        await query.edit_message_text(
            "📊 **إحصائيات البوت**\n\n"
            f"👥 المستخدمون: {stats['users']}\n"
            f"💰 النقاط المتداولة والمحجوزة: {stats['points']}\n"
            f"🟢 الحملات النشطة: {stats['active']}\n"
            f"🕒 حملات قيد المراجعة: {stats['pending']}\n"
            f"✅ الحملات المكتملة: {stats['completed']}\n"
            f"🚫 المحظورون: {stats['banned']}",
            parse_mode="Markdown", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("تحديث", callback_data="admin:stats")], [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")]])
        )
        return

    if data == "admin:campaigns":
        campaigns = await db.list_campaigns(None, 12)
        if not campaigns:
            await query.edit_message_text("لا توجد حملات بعد.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")]]))
            return
        rows = []
        labels = {"pending_review": "مراجعة", "active": "نشطة", "paused": "متوقفة", "completed": "مكتملة", "cancelled": "ملغاة", "rejected": "مرفوضة"}
        for c in campaigns:
            rows.append([InlineKeyboardButton(
                f"#{c['campaign_id']} · {c['chat_title'][:18]} · {labels.get(c['status'], c['status'])} · {c['paid_members']}/{c['target_members']}",
                callback_data=f"admin:campaign:view:{c['campaign_id']}"
            )])
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")])
        await query.edit_message_text("📋 **إدارة الحملات**\nاختر حملة لعرض تفاصيلها وإدارتها:", parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("admin:campaign:view:"):
        campaign_id = int(data.rsplit(":", 1)[1])
        c = await db.get_campaign(campaign_id)
        if not c:
            await query.edit_message_text("الحملة غير موجودة.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ الحملات", callback_data="admin:campaigns")]]))
            return
        actions = []
        if c["status"] == "pending_review":
            actions.append(InlineKeyboardButton("✅ اعتماد وتفعيل", callback_data=f"admin:campaign:activate:{campaign_id}"))
            actions.append(InlineKeyboardButton("❌ رفض واسترداد", callback_data=f"admin:campaign:cancel:{campaign_id}"))
        elif c["status"] == "active":
            actions.append(InlineKeyboardButton("⏸ إيقاف مؤقت", callback_data=f"admin:campaign:pause:{campaign_id}"))
            actions.append(InlineKeyboardButton("🗑 إلغاء واسترداد", callback_data=f"admin:campaign:cancel:{campaign_id}"))
        elif c["status"] == "paused":
            actions.append(InlineKeyboardButton("▶️ استئناف", callback_data=f"admin:campaign:resume:{campaign_id}"))
            actions.append(InlineKeyboardButton("🗑 إلغاء واسترداد", callback_data=f"admin:campaign:cancel:{campaign_id}"))
        rows = [[button] for button in actions]
        rows.append([InlineKeyboardButton("فتح القناة/المجموعة", url=c["public_link"])])
        rows.append([InlineKeyboardButton("⬅️ الحملات", callback_data="admin:campaigns")])
        await query.edit_message_text(
            f"📣 تفاصيل الحملة #{campaign_id}\n\n"
            f"المالك: {c['owner_id']}\n"
            f"الوجهة: {c['chat_title']}\n"
            f"الحالة: {c['status']}\n"
            f"المطلوب: {c['target_members']}\n"
            f"المكتمل: {c['paid_members']}\n"
            f"المكافأة/عضو: {c['reward_per_member']}\n"
            f"المتبقي المحجوز: {c['funded_remaining']} نقطة",
            reply_markup=InlineKeyboardMarkup(rows)
        )
        return

    if data.startswith("admin:campaign:"):
        parts = data.split(":")
        action = parts[2]
        campaign_id = int(parts[3])
        status_map = {"activate": "active", "pause": "paused", "resume": "active", "cancel": "cancelled"}
        new_status = status_map.get(action)
        if new_status:
            changed = await db.update_campaign_status(campaign_id, new_status)
            await db.add_admin_log(query.from_user.id, f"campaign_{action}", f"campaign_id={campaign_id}")
            message = "تم تحديث الحملة." if changed else "تعذر تحديث الحملة."
            await query.edit_message_text(message, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("عرض الحملة", callback_data=f"admin:campaign:view:{campaign_id}")], [InlineKeyboardButton("قائمة الحملات", callback_data="admin:campaigns")]]))
        return

    if data == "admin:users":
        await query.edit_message_text(
            "👤 **إدارة المستخدمين**\nاختر العملية:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ إضافة نقاط", callback_data="admin:user:add"), InlineKeyboardButton("➖ خصم نقاط", callback_data="admin:user:deduct")],
                [InlineKeyboardButton("🎁 إرسال هدية", callback_data="admin:user:gift"), InlineKeyboardButton("🔎 فحص مستخدم", callback_data="admin:user:info")],
                [InlineKeyboardButton("🚫 حظر", callback_data="admin:user:ban"), InlineKeyboardButton("✅ فك الحظر", callback_data="admin:user:unban")],
                [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
            ])
        )
        return

    if data.startswith("admin:user:"):
        action = data.split(":", 2)[2]
        if action not in {"add", "deduct", "gift", "info", "ban", "unban"}:
            return
        context.user_data["flow"] = "admin_user_id"
        context.user_data["admin_action"] = action
        await query.edit_message_text("أرسل رقم Telegram ID للمستخدم. اكتب /cancel للإلغاء.")
        return

    if data == "admin:broadcast":
        context.user_data["flow"] = "broadcast" 
        await query.edit_message_text("📢 أرسل الآن الرسالة أو الصورة أو الوسائط التي تريد إذاعتها للمستخدمين الذين لم يوقفوا رسائل البوت.\n\nسيتم الإرسال تدريجيًا، ويمكن للمستخدم إيقاف الإذاعة باستخدام /stop.\nاكتب /cancel للإلغاء.")
        return

    if data == "admin:settings":
        daily = await db.get_setting("daily_reward", "5")
        inviter = await db.get_setting("referral_inviter_reward", "10")
        new_user = await db.get_setting("referral_new_user_reward", "5")
        maintenance = await db.get_setting("maintenance", "0") == "1"
        chats = await db.get_required_chats()
        await query.edit_message_text(
            f"⚙️ **إعدادات البوت**\n\nالهدية اليومية: {daily}\nمكافأة الداعي: {inviter}\nمكافأة المدعو: {new_user}\nوضع الصيانة: {'مفعّل' if maintenance else 'متوقف'}\nاشتراكات إجبارية مفعّلة: {len(chats)}",
            parse_mode="Markdown", reply_markup=_settings_keyboard(maintenance)
        )
        return

    if data.startswith("admin:setting:"):
        key = data.split(":", 2)[2]
        if key not in {"daily_reward", "referral_inviter_reward", "referral_new_user_reward"}:
            return
        context.user_data["flow"] = "admin_setting_value"
        context.user_data["setting_key"] = key
        await query.edit_message_text("أرسل القيمة الجديدة كعدد صحيح من 0 إلى 10000.")
        return

    if data == "admin:maintenance:toggle":
        current = await db.get_setting("maintenance", "0")
        new_value = "0" if current == "1" else "1"
        await db.set_setting("maintenance", new_value)
        await db.add_admin_log(query.from_user.id, "maintenance_toggle", new_value)
        daily = await db.get_setting("daily_reward", "5")
        inviter = await db.get_setting("referral_inviter_reward", "10")
        new_user = await db.get_setting("referral_new_user_reward", "5")
        chats = await db.get_required_chats()
        await query.edit_message_text(
            f"⚙️ **إعدادات البوت**\n\nالهدية اليومية: {daily}\nمكافأة الداعي: {inviter}\nمكافأة المدعو: {new_user}\nوضع الصيانة: {'مفعّل' if new_value == '1' else 'متوقف'}\nاشتراكات إجبارية مفعّلة: {len(chats)}",
            parse_mode="Markdown", reply_markup=_settings_keyboard(new_value == "1")
        )
        return

    if data == "admin:required:add":
        context.user_data["flow"] = "admin_required_add"
        await query.edit_message_text("أرسل معرف القناة أو المجموعة العامة مثل @mychannel. يجب أن يكون البوت مشرفًا فيها للتحقق من العضوية.")
        return

    if data == "admin:required:list":
        chats = await db.get_required_chats()
        rows = [[InlineKeyboardButton(f"إزالة {c['title'][:30]}", callback_data=f"admin:required:remove:{c['chat_id']}")] for c in chats]
        rows.append([InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")])
        await query.edit_message_text("اختر جهة لإزالتها من الاشتراك الإجباري:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("admin:required:remove:"):
        chat_id = data.split(":", 3)[3]
        await db.remove_required_chat(chat_id)
        await db.add_admin_log(query.from_user.id, "required_chat_remove", chat_id)
        await query.edit_message_text("تم تعطيل الاشتراك الإجباري لهذه الجهة.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")]]))
        return


async def handle_admin_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not update.effective_user or not update.effective_message:
        return False
    if update.effective_user.id != context.application.bot_data["admin_id"]:
        return False
    flow = context.user_data.get("flow")
    if flow not in {"admin_user_id", "admin_user_amount", "admin_setting_value", "admin_required_add"}:
        return False
    text = update.effective_message.text.strip() if update.effective_message.text else ""
    db: Database = context.application.bot_data["db"]

    if flow == "admin_user_id":
        try:
            target_id = int(text)
            if target_id <= 0:
                raise ValueError
        except ValueError:
            await update.effective_message.reply_text("أرسل Telegram ID صحيحًا كرقم موجب.")
            return True
        action = context.user_data.get("admin_action")
        user = await db.user_summary(target_id)
        if not user:
            await update.effective_message.reply_text("لم يتم العثور على مستخدم بهذا الرقم.")
            return True
        if action == "info":
            await update.effective_message.reply_text(
                f"بيانات المستخدم:\nID: {user['user_id']}\nالاسم: {user['first_name']}\nUsername: @{user['username'] or 'غير محدد'}\nالرصيد: {user['balance']}\nالإحالات: {user['referrals']}\nمحظور: {'نعم' if user['is_banned'] else 'لا'}\nتاريخ التسجيل: {user['created_at']}"
            )
            context.user_data.pop("flow", None)
            context.user_data.pop("admin_action", None)
            return True
        if action == "ban":
            if target_id == context.application.bot_data["admin_id"]:
                await update.effective_message.reply_text("لا يمكن حظر حساب المدير الرئيسي من لوحة التحكم.")
                context.user_data.pop("flow", None)
                return True
            await db.ban_user(target_id, "بواسطة المدير")
            await db.add_admin_log(update.effective_user.id, "user_ban", str(target_id))
            await update.effective_message.reply_text(f"تم حظر المستخدم {target_id}.")
            context.user_data.pop("flow", None)
            return True
        if action == "unban":
            await db.unban_user(target_id)
            await db.add_admin_log(update.effective_user.id, "user_unban", str(target_id))
            await update.effective_message.reply_text(f"تم فك حظر المستخدم {target_id}.")
            context.user_data.pop("flow", None)
            return True
        context.user_data["target_user_id"] = target_id
        context.user_data["flow"] = "admin_user_amount"
        await update.effective_message.reply_text("أرسل عدد النقاط المطلوب إضافتها أو خصمها.")
        return True

    if flow == "admin_user_amount":
        amount = is_positive_int(text, 1_000_000)
        if not amount:
            await update.effective_message.reply_text("أرسل عددًا صحيحًا موجبًا حتى 1000000.")
            return True
        action = context.user_data.get("admin_action")
        target_id = int(context.user_data.get("target_user_id"))
        signed = -amount if action == "deduct" else amount
        kind = "admin_deduct" if action == "deduct" else ("admin_gift" if action == "gift" else "admin_add")
        ok, balance = await db.change_points(target_id, signed, kind, f"عملية بواسطة المدير {update.effective_user.id}")
        if ok:
            await db.add_admin_log(update.effective_user.id, kind, f"user={target_id}, amount={signed}")
            await update.effective_message.reply_text(f"تمت العملية. رصيد المستخدم الجديد: {balance} نقطة.")
            try:
                action_text = "إضافة" if signed > 0 else "خصم"
                await context.bot.send_message(target_id, f"تم {action_text} {amount} نقطة إلى حسابك بواسطة الإدارة. رصيدك الحالي: {balance} نقطة.")
            except Exception:
                pass
        else:
            await update.effective_message.reply_text("تعذر تنفيذ العملية؛ تحقق من الرصيد أو الحساب.")
        context.user_data.pop("flow", None)
        context.user_data.pop("admin_action", None)
        context.user_data.pop("target_user_id", None)
        return True

    if flow == "admin_setting_value":
        try:
            value = int(text)
            if value < 0 or value > 10000:
                raise ValueError
        except ValueError:
            await update.effective_message.reply_text("القيمة يجب أن تكون عددًا صحيحًا من 0 إلى 10000.")
            return True
        key = context.user_data.get("setting_key")
        await db.set_setting(key, str(value))
        await db.add_admin_log(update.effective_user.id, "setting_update", f"{key}={value}")
        context.user_data.pop("flow", None)
        context.user_data.pop("setting_key", None)
        await update.effective_message.reply_text("تم تحديث الإعداد بنجاح.")
        return True

    if flow == "admin_required_add":
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", text):
            await update.effective_message.reply_text("أرسل معرفًا عامًا صحيحًا مثل @mychannel.")
            return True
        try:
            chat = await context.bot.get_chat(text)
        except Exception:
            await update.effective_message.reply_text("لم أتمكن من الوصول إلى هذه الجهة. تحقق من المعرف.")
            return True
        if chat.type not in ("channel", "group", "supergroup") or not getattr(chat, "username", None):
            await update.effective_message.reply_text("يجب أن تكون قناة أو مجموعة عامة ذات username.")
            return True
        from services.campaigns import bot_is_admin_in_chat
        if not await bot_is_admin_in_chat(context, chat.id):
            await update.effective_message.reply_text("أضف البوت مشرفًا أولًا حتى يتمكن من التحقق من اشتراك المستخدمين.")
            return True
        url = f"https://t.me/{chat.username}"
        await db.add_required_chat(str(chat.id), chat.title or text, url)
        await db.add_admin_log(update.effective_user.id, "required_chat_add", str(chat.id))
        context.user_data.pop("flow", None)
        await update.effective_message.reply_text(f"تمت إضافة {chat.title} إلى الاشتراك الإجباري.")
        return True
    return False
