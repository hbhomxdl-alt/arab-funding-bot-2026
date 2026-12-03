from __future__ import annotations

import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from campaigns import bot_is_admin_in_chat
from database import Database
from keyboards import admin_menu
from security import is_positive_int

logger = logging.getLogger(__name__)

_ADMIN_FLOWS = {
    "admin_user_id",
    "admin_user_amount",
    "admin_setting_value",
    "admin_required_add",
    "admin_gift_points",
    "admin_gift_uses",
}

_SETTING_KEYS = {
    "daily_reward",
    "referral_inviter_reward",
    "referral_new_user_reward",
    "default_campaign_reward",
}

_USER_ACTIONS = {"add", "deduct", "gift", "info", "ban", "unban"}

_CAMPAIGN_STATUS_LABELS = {
    "pending_review": "مراجعة",
    "active": "نشطة",
    "paused": "متوقفة",
    "completed": "مكتملة",
    "cancelled": "ملغاة",
    "rejected": "مرفوضة",
}

_CAMPAIGN_ACTION_TO_STATUS = {
    "activate": "active",
    "pause": "paused",
    "resume": "active",
    "cancel": "cancelled",
}

_MAX_USER_ID = 10_000_000_000
_MAX_ADMIN_POINTS = 1_000_000
_MAX_SETTING_VALUE = 10_000
_MAX_GIFT_POINTS = 1_000_000
_MAX_GIFT_USES = 100_000


def _get_admin_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    admin_id = context.application.bot_data.get("admin_id")
    try:
        return int(admin_id) if admin_id is not None else None
    except (TypeError, ValueError):
        return None


def _clear_admin_flow(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in ("flow", "flow_data", "admin_action", "target_user_id", "setting_key"):
        context.user_data.pop(key, None)


def _parse_setting_value(raw: str) -> int | None:
    cleaned = raw.strip()
    if cleaned == "0":
        return 0
    return is_positive_int(cleaned, _MAX_SETTING_VALUE)


async def _safe_answer_query(query, text: str | None = None, show_alert: bool = False) -> None:
    if not query:
        return
    try:
        await query.answer(text=text, show_alert=show_alert)
    except BadRequest:
        pass


async def _safe_edit_message(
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
        logger.warning("Failed to edit admin message: %s", exc)


async def _is_admin(query, context: ContextTypes.DEFAULT_TYPE) -> bool:
    admin_id = _get_admin_id(context)
    user_id = query.from_user.id if query and query.from_user else None
    if admin_id is None or user_id is None or user_id != admin_id:
        await _safe_answer_query(query, "هذه اللوحة مخصصة للمدير فقط.", show_alert=True)
        return False
    await _safe_answer_query(query)
    return True


def _settings_keyboard(maintenance: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("تعديل الهدية اليومية", callback_data="admin:setting:daily_reward"),
            InlineKeyboardButton("تحديد نقاط كل عضو", callback_data="admin:setting:default_campaign_reward"),
        ],
        [
            InlineKeyboardButton("تعديل مكافأة الداعي", callback_data="admin:setting:referral_inviter_reward"),
            InlineKeyboardButton("تعديل مكافأة المدعو", callback_data="admin:setting:referral_new_user_reward"),
        ],
        [
            InlineKeyboardButton("🎟 روابط الهدايا للتوزيع", callback_data="admin:gifts"),
        ],
        [
            InlineKeyboardButton("👥 متابعة الأعضاء (انضم/غادر/لم ينضم)", callback_data="admin:members_report"),
        ],
        [
            InlineKeyboardButton(
                f"الصيانة: {'مفعّلة' if maintenance else 'متوقفة'} 🔄",
                callback_data="admin:maintenance:toggle",
            ),
        ],
        [
            InlineKeyboardButton("➕ إضافة اشتراك إجباري", callback_data="admin:required:add"),
            InlineKeyboardButton("➖ إزالة اشتراك", callback_data="admin:required:list"),
        ],
        [
            InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home"),
        ],
    ])


async def _render_settings_view(query, db: Database) -> None:
    daily = await db.get_setting("daily_reward", "5")
    campaign_reward = await db.get_setting("default_campaign_reward", "20")
    inviter = await db.get_setting("referral_inviter_reward", "10")
    new_user = await db.get_setting("referral_new_user_reward", "5")
    maintenance = (await db.get_setting("maintenance", "0")) == "1"
    chats = await db.get_required_chats()

    text = (
        "⚙️ **إعدادات البوت**\n\n"
        f"الهدية اليومية: {daily}\n"
        f"نقاط كل عضو (التمويل): {campaign_reward}\n"
        f"مكافأة الداعي: {inviter}\n"
        f"مكافأة المدعو: {new_user}\n"
        f"وضع الصيانة: {'مفعّل' if maintenance else 'متوقف'}\n"
        f"اشتراكات إجبارية مفعّلة: {len(chats)}"
    )
    await _safe_edit_message(query, text, parse_mode="Markdown", reply_markup=_settings_keyboard(maintenance))


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await _is_admin(query, context) or not query or not query.from_user:
        return

    actor_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""

    if data == "admin:home":
        _clear_admin_flow(context)
        await _safe_edit_message(
            query,
            "🛠 **لوحة تحكم المدير**\nاختر القسم:",
            parse_mode="Markdown",
            reply_markup=admin_menu(),
        )
        return

    if data == "admin:stats":
        stats = await db.admin_stats()
        text = (
            "📊 **إحصائيات البوت**\n\n"
            f"👥 المستخدمون: {stats['users']}\n"
            f"💰 النقاط المتداولة والمحجوزة: {stats['points']}\n"
            f"🟢 التمويل النشط: {stats['active']}\n"
            f"🕒 تمويل قيد المراجعة: {stats['pending']}\n"
            f"✅ التمويل المكتمل: {stats['completed']}\n"
            f"🚫 المحظورون: {stats['banned']}"
        )
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("تحديث", callback_data="admin:stats")],
            [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
        ])
        await _safe_edit_message(query, text, parse_mode="Markdown", reply_markup=markup)
        return

    if data == "admin:campaigns":
        campaigns = await db.list_campaigns(None, 12)
        if not campaigns:
            await _safe_edit_message(
                query,
                "لا توجد طلبات تمويل بعد.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")]]),
            )
            return

        rows: list[list[InlineKeyboardButton]] = []
        for c in campaigns:
            status_label = _CAMPAIGN_STATUS_LABELS.get(c["status"], c["status"])
            title = (c["chat_title"] or "بدون عنوان")[:18]
            label = f"#{c['campaign_id']} · {title} · {status_label} · {c['paid_members']}/{c['target_members']}"
            rows.append([InlineKeyboardButton(label, callback_data=f"admin:campaign:view:{c['campaign_id']}")])
        rows.append([InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")])

        await _safe_edit_message(
            query,
            "📋 **إدارة التمويل**\nاختر طلب تمويل لعرض تفاصيله وإدارته:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("admin:campaign:view:"):
        try:
            campaign_id = int(data.rsplit(":", 1)[1])
        except ValueError:
            return
        c = await db.get_campaign(campaign_id)
        if not c:
            await _safe_edit_message(
                query,
                "طلب التمويل غير موجود.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ التمويل", callback_data="admin:campaigns")]]),
            )
            return

        actions: list[InlineKeyboardButton] = []
        if c["status"] == "pending_review":
            actions.append(InlineKeyboardButton("✅ اعتماد وتفعيل", callback_data=f"admin:campaign:activate:{campaign_id}"))
            actions.append(InlineKeyboardButton("❌ رفض واسترداد", callback_data=f"admin:campaign:cancel:{campaign_id}"))
        elif c["status"] == "active":
            actions.append(InlineKeyboardButton("⏸ إيقاف مؤقت", callback_data=f"admin:campaign:pause:{campaign_id}"))
            actions.append(InlineKeyboardButton("🗑 إلغاء واسترداد", callback_data=f"admin:campaign:cancel:{campaign_id}"))
        elif c["status"] == "paused":
            actions.append(InlineKeyboardButton("▶️ استئناف", callback_data=f"admin:campaign:resume:{campaign_id}"))
            actions.append(InlineKeyboardButton("🗑 إلغاء واسترداد", callback_data=f"admin:campaign:cancel:{campaign_id}"))

        rows: list[list[InlineKeyboardButton]] = [[btn] for btn in actions]
        if c.get("public_link") and str(c["public_link"]).startswith(("https://", "http://")):
            rows.append([InlineKeyboardButton("فتح القناة/المجموعة", url=c["public_link"])])
        rows.append([InlineKeyboardButton("⬅️ التمويل", callback_data="admin:campaigns")])

        details = (
            f"📣 تفاصيل التمويل #{campaign_id}\n\n"
            f"المالك: {c['owner_id']}\n"
            f"الوجهة: {c['chat_title']}\n"
            f"الحالة: {c['status']}\n"
            f"المطلوب: {c['target_members']}\n"
            f"المكتمل: {c['paid_members']}\n"
            f"المكافأة/عضو: {c['reward_per_member']}\n"
            f"المتبقي المحجوز: {c['funded_remaining']} نقطة"
        )
        await _safe_edit_message(query, details, reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("admin:campaign:"):
        parts = data.split(":")
        if len(parts) < 4:
            return
        action = parts[2]
        try:
            campaign_id = int(parts[3])
        except ValueError:
            return
        new_status = _CAMPAIGN_ACTION_TO_STATUS.get(action)
        if not new_status:
            return

        changed = await db.update_campaign_status(campaign_id, new_status)
        await db.add_admin_log(actor_id, f"campaign_{action}", f"campaign_id={campaign_id}")
        message = "تم تحديث التمويل." if changed else "تعذر تحديث التمويل."
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("عرض التمويل", callback_data=f"admin:campaign:view:{campaign_id}")],
            [InlineKeyboardButton("قائمة التمويل", callback_data="admin:campaigns")],
        ])
        await _safe_edit_message(query, message, reply_markup=markup)
        return

    if data == "admin:users":
        _clear_admin_flow(context)
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("➕ إضافة نقاط", callback_data="admin:user:add"),
                InlineKeyboardButton("➖ خصم نقاط", callback_data="admin:user:deduct"),
            ],
            [
                InlineKeyboardButton("🎁 إرسال هدية", callback_data="admin:user:gift"),
                InlineKeyboardButton("🔎 فحص مستخدم", callback_data="admin:user:info"),
            ],
            [
                InlineKeyboardButton("🚫 حظر", callback_data="admin:user:ban"),
                InlineKeyboardButton("✅ فك الحظر", callback_data="admin:user:unban"),
            ],
            [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
        ])
        await _safe_edit_message(query, "👤 **إدارة المستخدمين**\nاختر العملية:", parse_mode="Markdown", reply_markup=markup)
        return

    if data.startswith("admin:user:"):
        action = data.split(":", 2)[2]
        if action not in _USER_ACTIONS:
            return
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_user_id"
        context.user_data["admin_action"] = action
        await _safe_edit_message(query, "أرسل رقم Telegram ID للمستخدم. اكتب /cancel للإلغاء.")
        return

    if data == "admin:broadcast":
        _clear_admin_flow(context)
        context.user_data["flow"] = "broadcast"
        await _safe_edit_message(
            query,
            "📢 أرسل الآن الرسالة أو الصورة أو الوسائط التي تريد إذاعتها للمستخدمين الذين لم يوقفوا رسائل البوت.\n\n"
            "سيتم الإرسال تدريجيًا، ويمكن للمستخدم إيقاف الإذاعة باستخدام /stop.\n"
            "اكتب /cancel للإلغاء.",
        )
        return

    if data == "admin:settings":
        _clear_admin_flow(context)
        await _render_settings_view(query, db)
        return

    if data == "admin:members_report":
        _clear_admin_flow(context)
        report = await db.members_participation_report(limit=6)
        lines = [
            "👥 **متابعة الأعضاء في القنوات والمجموعات**\n",
            f"✅ منضمون: `{report['joined_count']}`",
            f"🚪 غادروا: `{report['left_count']}`",
            f"⏳ لم ينضموا بعد: `{report['not_joined_count']}`",
            "\n**آخر المنضمين:**",
        ]
        if report["joined_items"]:
            for r in report["joined_items"]:
                uname = f"@{r['username']}" if r.get("username") else str(r["user_id"])
                lines.append(f"• `{r['user_id']}` ({uname}) — {r['chat_title']} [{r['status']}]")
        else:
            lines.append("• لا يوجد بعد.")

        lines.append("\n**آخر المغادرين:**")
        if report["left_items"]:
            for r in report["left_items"]:
                uname = f"@{r['username']}" if r.get("username") else str(r["user_id"])
                debt = int(r.get("join_debt") or 0)
                debt_txt = f" | سالب: -{debt}" if debt > 0 else ""
                lines.append(f"• `{r['user_id']}` ({uname}) — {r['chat_title']} ({r['points_val']} نقطة{debt_txt})")
        else:
            lines.append("• لا يوجد بعد.")

        lines.append("\n**أعضاء لم ينضموا بعد:**")
        if report["not_joined_items"]:
            for r in report["not_joined_items"]:
                uname = f"@{r['username']}" if r.get("username") else str(r["user_id"])
                lines.append(f"• `{r['user_id']}` ({uname}) — {r.get('first_name') or 'بدون اسم'}")
        else:
            lines.append("• لا يوجد بعد.")

        await _safe_edit_message(
            query,
            "\n".join(lines),
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")]]),
        )
        return

    if data == "admin:gifts":
        _clear_admin_flow(context)
        gifts = await db.list_gift_codes(6)
        lines = [
            "🎟 **روابط الهدايا للتوزيع**\n",
            "يمكنك إنشاء رابط هدية بنقاط محددة وعدد استخدامات ليحصل عليه المستخدمون عند فتح الرابط.",
        ]
        if gifts:
            lines.append("\nآخر روابط الهدايا:")
            for g in gifts:
                status_txt = "نشط" if int(g["active"]) == 1 and int(g["used_count"]) < int(g["max_uses"]) else "منتهي"
                lines.append(f"• `{g['code']}` — {g['points']} نقطة ({g['used_count']}/{g['max_uses']}) · {status_txt}")
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ إنشاء رابط هدية", callback_data="admin:gift:create")],
            [InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")],
        ])
        await _safe_edit_message(query, "\n".join(lines), parse_mode="Markdown", reply_markup=markup)
        return

    if data == "admin:gift:create":
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_gift_points"
        context.user_data["flow_data"] = {}
        await _safe_edit_message(
            query,
            "🎟 **إنشاء رابط هدية جديد**\n\n"
            "أرسل قيمة النقاط لكل مستفيد (رقم صحيح من 1 إلى 1000000).\n"
            "اكتب /cancel للإلغاء.",
            parse_mode="Markdown",
        )
        return

    if data.startswith("admin:setting:"):
        key = data.split(":", 2)[2]
        if key not in _SETTING_KEYS:
            return
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_setting_value"
        context.user_data["setting_key"] = key
        prompt = (
            "أرسل قيمة نقاط كل عضو الافتراضية (عدد صحيح من 1 إلى 10000)."
            if key == "default_campaign_reward"
            else "أرسل القيمة الجديدة كعدد صحيح من 0 إلى 10000."
        )
        await _safe_edit_message(query, prompt)
        return

    if data == "admin:maintenance:toggle":
        current = await db.get_setting("maintenance", "0")
        new_value = "0" if current == "1" else "1"
        await db.set_setting("maintenance", new_value)
        await db.add_admin_log(actor_id, "maintenance_toggle", new_value)
        await _render_settings_view(query, db)
        return

    if data == "admin:required:add":
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_required_add"
        await _safe_edit_message(
            query,
            "أرسل معرف القناة أو المجموعة العامة مثل @mychannel. يجب أن يكون البوت مشرفًا فيها للتحقق من العضوية.",
        )
        return

    if data == "admin:required:list":
        chats = await db.get_required_chats()
        rows = [
            [InlineKeyboardButton(f"إزالة {(c['title'] or c['chat_id'])[:30]}", callback_data=f"admin:required:remove:{c['chat_id']}")]
            for c in chats
        ]
        rows.append([InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")])
        await _safe_edit_message(query, "اختر جهة لإزالتها من الاشتراك الإجباري:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("admin:required:remove:"):
        chat_id = data.split(":", 3)[3]
        await db.remove_required_chat(chat_id)
        await db.add_admin_log(actor_id, "required_chat_remove", chat_id)
        await _safe_edit_message(
            query,
            "تم تعطيل الاشتراك الإجباري لهذه الجهة.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")]]),
        )
        return


async def handle_admin_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not update.effective_user or not update.effective_message:
        return False

    admin_id = _get_admin_id(context)
    if admin_id is None or update.effective_user.id != admin_id:
        return False

    flow = context.user_data.get("flow")
    if flow not in _ADMIN_FLOWS:
        return False

    text = update.effective_message.text.strip() if update.effective_message.text else ""
    db: Database = context.application.bot_data["db"]
    msg = update.effective_message

    if flow == "admin_gift_points":
        points = is_positive_int(text, _MAX_GIFT_POINTS)
        if not points:
            await msg.reply_text("أرسل عدد نقاط صحيح موجب حتى 1000000.")
            return True

        flow_data = context.user_data.setdefault("flow_data", {})
        flow_data["points"] = points
        context.user_data["flow"] = "admin_gift_uses"
        await msg.reply_text("كم عدد الأشخاص المسموح لهم باستلام هذه الهدية؟ أرسل رقمًا من 1 إلى 100000.")
        return True

    if flow == "admin_gift_uses":
        max_uses = is_positive_int(text, _MAX_GIFT_USES)
        if not max_uses:
            await msg.reply_text("أرسل عدد استخدامات صحيح موجب حتى 100000.")
            return True

        flow_data = context.user_data.get("flow_data") or {}
        points = int(flow_data.get("points") or 0)
        if points <= 0:
            _clear_admin_flow(context)
            await msg.reply_text("انتهت جلسة إنشاء الهدية، حاول مجددًا.")
            return True

        code = await db.create_gift_code(admin_id, points, max_uses)
        await db.add_admin_log(admin_id, "gift_create", f"code={code}, points={points}, uses={max_uses}")
        _clear_admin_flow(context)

        me = await context.bot.get_me()
        bot_username = getattr(me, "username", None) or ""
        share_link = f"https://t.me/{bot_username}?start=gift_{code}" if bot_username else f"/start gift_{code}"

        await msg.reply_text(
            f"✅ **تم إنشاء رابط الهدية بنجاح**\n\n"
            f"🎁 قيمة الهدية: `{points}` نقطة\n"
            f"👥 عدد المستفيدين: `{max_uses}`\n"
            f"🔑 كود الهدية: `{code}`\n\n"
            f"🔗 رابط التوزيع:\n`{share_link}`",
            parse_mode="Markdown",
        )
        return True

    if flow == "admin_user_id":
        target_id = is_positive_int(text, _MAX_USER_ID)
        if not target_id:
            await msg.reply_text("أرسل Telegram ID صحيحًا كرقم موجب.")
            return True

        action = context.user_data.get("admin_action")
        user = await db.user_summary(target_id)
        if not user:
            await msg.reply_text("لم يتم العثور على مستخدم بهذا الرقم.")
            return True

        if action == "info":
            info_text = (
                "بيانات المستخدم:\n"
                f"ID: {user['user_id']}\n"
                f"الاسم: {user['first_name']}\n"
                f"Username: @{user['username'] or 'غير محدد'}\n"
                f"الرصيد: {user['balance']}\n"
                f"الإحالات: {user['referrals']}\n"
                f"محظور: {'نعم' if user['is_banned'] else 'لا'}\n"
                f"تاريخ التسجيل: {user['created_at']}"
            )
            await msg.reply_text(info_text)
            _clear_admin_flow(context)
            return True

        if action == "ban":
            if target_id == admin_id:
                await msg.reply_text("لا يمكن حظر حساب المدير الرئيسي من لوحة التحكم.")
                _clear_admin_flow(context)
                return True
            await db.ban_user(target_id, "بواسطة المدير")
            await db.add_admin_log(admin_id, "user_ban", str(target_id))
            await msg.reply_text(f"تم حظر المستخدم {target_id}.")
            _clear_admin_flow(context)
            return True

        if action == "unban":
            await db.unban_user(target_id)
            await db.add_admin_log(admin_id, "user_unban", str(target_id))
            await msg.reply_text(f"تم فك حظر المستخدم {target_id}.")
            _clear_admin_flow(context)
            return True

        context.user_data["target_user_id"] = target_id
        context.user_data["flow"] = "admin_user_amount"
        await msg.reply_text("أرسل عدد النقاط المطلوب إضافتها أو خصمها.")
        return True

    if flow == "admin_user_amount":
        amount = is_positive_int(text, _MAX_ADMIN_POINTS)
        if not amount:
            await msg.reply_text("أرسل عددًا صحيحًا موجبًا حتى 1000000.")
            return True

        action = context.user_data.get("admin_action")
        raw_target = context.user_data.get("target_user_id")
        if raw_target is None:
            _clear_admin_flow(context)
            await msg.reply_text("انتهت جلسة العملية، أعد اختيار المستخدم.")
            return True

        target_id = int(raw_target)
        signed = -amount if action == "deduct" else amount
        kind = "admin_deduct" if action == "deduct" else ("admin_gift" if action == "gift" else "admin_add")
        ok, balance = await db.change_points(
            target_id,
            signed,
            kind,
            f"عملية بواسطة المدير {admin_id}",
        )
        if ok:
            await db.add_admin_log(admin_id, kind, f"user={target_id}, amount={signed}")
            await msg.reply_text(f"تمت العملية. رصيد المستخدم الجديد: {balance} نقطة.")
            try:
                action_text = "إضافة" if signed > 0 else "خصم"
                await context.bot.send_message(
                    target_id,
                    f"تم {action_text} {amount} نقطة إلى حسابك بواسطة الإدارة. رصيدك الحالي: {balance} نقطة.",
                )
            except Exception:
                pass
        else:
            await msg.reply_text("تعذر تنفيذ العملية؛ تحقق من الرصيد أو الحساب.")

        _clear_admin_flow(context)
        return True

    if flow == "admin_setting_value":
        key = context.user_data.get("setting_key")
        if key not in _SETTING_KEYS:
            _clear_admin_flow(context)
            return True

        min_val = 1 if key == "default_campaign_reward" else 0
        value = _parse_setting_value(text)
        if value is None or value < min_val:
            await msg.reply_text(f"القيمة يجب أن تكون عددًا صحيحًا من {min_val} إلى 10000.")
            return True

        await db.set_setting(key, str(value))
        await db.add_admin_log(admin_id, "setting_update", f"{key}={value}")
        _clear_admin_flow(context)
        await msg.reply_text("تم تحديث الإعداد بنجاح.")
        return True

    if flow == "admin_required_add":
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", text):
            await msg.reply_text("أرسل معرفًا عامًا صحيحًا مثل @mychannel.")
            return True

        try:
            chat = await context.bot.get_chat(text)
        except Exception:
            await msg.reply_text("لم أتمكن من الوصول إلى هذه الجهة. تحقق من المعرف.")
            return True

        if chat.type not in ("channel", "group", "supergroup") or not getattr(chat, "username", None):
            await msg.reply_text("يجب أن تكون قناة أو مجموعة عامة ذات username.")
            return True

        if not await bot_is_admin_in_chat(context, chat.id):
            await msg.reply_text("أضف البوت مشرفًا أولًا حتى يتمكن من التحقق من اشتراك المستخدمين.")
            return True

        url = f"https://t.me/{chat.username}"
        await db.add_required_chat(str(chat.id), chat.title or text, url)
        await db.add_admin_log(admin_id, "required_chat_add", str(chat.id))
        _clear_admin_flow(context)
        await msg.reply_text(f"تمت إضافة {chat.title} إلى الاشتراك الإجباري.")
        return True

    return False
