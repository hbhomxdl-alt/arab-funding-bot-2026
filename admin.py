from __future__ import annotations

import asyncio
import json
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from campaigns import auto_schedule_on_activation, bot_is_admin_in_chat, resolve_user_lang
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
    "admin_rank_value",
    "admin_label_value",
    "admin_worker_max_limit",
    "admin_worker_schedule_campaign",
    "admin_worker_sync_profiles",
}

_SETTING_KEYS = {
    "daily_reward",
    "referral_inviter_reward",
    "referral_new_user_reward",
    "default_campaign_reward",
    "forced_join_reward",
    "slow_join_reward",
    "stars_points_rate",
    "transfer_min",
    "transfer_max",
    "transfer_fee",
}

_LABEL_NAMES = {
    "earn": "تجميع النقاط",
    "create_campaign": "تمويل قناتك أو مجموعتك",
    "transfer": "تحويل النقاط",
    "account": "معلومات حسابك",
    "invite": "ادعُ صديقاً",
    "top": "أفضل المشتركين",
    "shop": "الشحن والإعلانات",
    "daily": "الهدية اليومية",
    "my_campaigns": "تمويلاتي",
}

_COLOR_OPTIONS = ("default", "primary", "success", "danger")
_COLOR_LABELS = {
    "default": "افتراضي ⚪️",
    "primary": "أزرق 🔵",
    "success": "أخضر 🟢",
    "danger": "أحمر 🔴",
}

_POINT_NOTIFY_TEXTS: dict[str, dict[str, str]] = {
    "ar": {
        "add": "تم إضافة {amount} نقطة إلى حسابك بواسطة الإدارة. رصيدك الحالي: {balance} نقطة.",
        "deduct": "تم خصم {amount} نقطة من حسابك بواسطة الإدارة. رصيدك الحالي: {balance} نقطة.",
    },
    "en": {
        "add": "Admin added {amount} pts to your account. Current balance: {balance} pts.",
        "deduct": "Admin deducted {amount} pts from your account. Current balance: {balance} pts.",
    },
    "es": {
        "add": "La administración añadió {amount} pts a tu cuenta. Saldo actual: {balance} pts.",
        "deduct": "La administración descontó {amount} pts de tu cuenta. Saldo actual: {balance} pts.",
    },
    "fr": {
        "add": "L'admin a ajouté {amount} pts à votre compte. Solde actuel : {balance} pts.",
        "deduct": "L'admin a retiré {amount} pts de votre compte. Solde actuel : {balance} pts.",
    },
    "ru": {
        "add": "Администратор начислил {amount} балл. на ваш счёт. Текущий баланс: {balance} балл.",
        "deduct": "Администратор списал {amount} балл. с вашего счёта. Текущий баланс: {balance} балл.",
    },
    "tr": {
        "add": "Yönetici hesabınıza {amount} puan ekledi. Güncel bakiye: {balance} puan.",
        "deduct": "Yönetici hesabınızdan {amount} puan düşürdü. Güncel bakiye: {balance} puan.",
    },
    "id": {
        "add": "Admin menambahkan {amount} poin ke akun Anda. Saldo saat ini: {balance} poin.",
        "deduct": "Admin mengurangi {amount} poin dari akun Anda. Saldo saat ini: {balance} poin.",
    },
    "pt": {
        "add": "O admin adicionou {amount} pts à sua conta. Saldo atual: {balance} pts.",
        "deduct": "O admin removeu {amount} pts da sua conta. Saldo atual: {balance} pts.",
    },
    "fa": {
        "add": "مدیریت {amount} امتیاز به حساب شما اضافه کرد. موجودی فعلی: {balance} امتیاز.",
        "deduct": "مدیریت {amount} امتیاز از حساب شما کسر کرد. موجودی فعلی: {balance} امتیاز.",
    },
    "de": {
        "add": "Der Admin hat {amount} Pkt. gutgeschrieben. Aktuelles Guthaben: {balance} Pkt.",
        "deduct": "Der Admin hat {amount} Pkt. abgezogen. Aktuelles Guthaben: {balance} Pkt.",
    },
    "zh": {
        "add": "管理员已向您的账户增加 {amount} 积分。当前余额：{balance} 积分。",
        "deduct": "管理员已从您的账户扣除 {amount} 积分。当前余额：{balance} 积分。",
    },
    "ko": {
        "add": "관리자가 계정에 {amount} P를 지급했습니다. 현재 잔액: {balance} P.",
        "deduct": "관리자가 계정에서 {amount} P를 차감했습니다. 현재 잔액: {balance} P.",
    },
    "ja": {
        "add": "管理者が {amount} pt を付与しました。現在の残高：{balance} pt。",
        "deduct": "管理者が {amount} pt を差し引きました。現在の残高：{balance} pt。",
    },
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
_MAX_SETTING_VALUE = 100_000
_MAX_GIFT_POINTS = 1_000_000
_MAX_GIFT_USES = 100_000
_MAX_FAKE_ACCOUNTS_LIMIT = 30_000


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


async def _get_admin_lang(
    db: Database,
    user_id: int,
    tg_lang_code: str | None,
    context: ContextTypes.DEFAULT_TYPE,
) -> str:
    ctx_lang = context.user_data.get("lang") if isinstance(context.user_data, dict) else None
    if isinstance(ctx_lang, str) and ctx_lang.strip():
        return resolve_user_lang(ctx_lang)
    try:
        row = await db.get_user(user_id)
        if isinstance(row, dict) and row.get("lang"):
            return resolve_user_lang(str(row["lang"]))
    except Exception:
        logger.debug("Could not fetch admin user row for lang")
    return resolve_user_lang(tg_lang_code)


async def _get_button_colors_map(db: Database, context: ContextTypes.DEFAULT_TYPE) -> dict[str, str]:
    getter = getattr(db, "get_button_colors", None)
    if callable(getter):
        try:
            colors = await getter()
            if isinstance(colors, dict):
                context.application.bot_data["button_colors"] = colors
                return colors
        except Exception:
            logger.exception("Failed loading button colors from DB")
    cached = context.application.bot_data.get("button_colors")
    return cached if isinstance(cached, dict) else {}


async def _set_button_color_value(
    db: Database,
    context: ContextTypes.DEFAULT_TYPE,
    button_key: str,
    color_key: str,
) -> None:
    colors = dict(await _get_button_colors_map(db, context))
    colors[button_key] = color_key

    setter_many = getattr(db, "set_button_colors", None)
    setter_one = getattr(db, "set_button_color", None)
    if callable(setter_many):
        await setter_many(colors)
    elif callable(setter_one):
        await setter_one(button_key, color_key)
    else:
        await db.set_setting("button_colors", json.dumps(colors, ensure_ascii=False))

    context.application.bot_data["button_colors"] = colors


def _build_admin_home_markup(
    labels: dict[str, str],
    colors: dict[str, str],
    lang: str = "ar",
) -> InlineKeyboardMarkup:
    try:
        base_markup = admin_menu(labels, lang=lang, styles=colors)
    except TypeError:
        try:
            base_markup = admin_menu(labels, colors)
        except TypeError:
            base_markup = admin_menu(labels)

    extra_rows = [
        [
            InlineKeyboardButton("🕒 سجل الداخلين", callback_data="admin:visitors"),
            InlineKeyboardButton("📈 التضخم والنقاط", callback_data="admin:economy"),
        ],
        [
            InlineKeyboardButton("🏆 ترتيب الأرصدة (كبير → صغير)", callback_data="admin:balances_desc"),
        ],
    ]
    return InlineKeyboardMarkup(list(base_markup.inline_keyboard) + extra_rows)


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
            InlineKeyboardButton("🔒 نقاط عضو (إجباري)", callback_data="admin:setting:forced_join_reward"),
            InlineKeyboardButton("📺 نقاط عضو (بطيء)", callback_data="admin:setting:slow_join_reward"),
        ],
        [
            InlineKeyboardButton("⭐ نقاط لكل نجمة", callback_data="admin:setting:stars_points_rate"),
            InlineKeyboardButton("🎁 الهدية اليومية", callback_data="admin:setting:daily_reward"),
        ],
        [
            InlineKeyboardButton("🎯 نقاط التمويل الافتراضية", callback_data="admin:setting:default_campaign_reward"),
            InlineKeyboardButton("🤝 مكافأة الداعي / المدعو", callback_data="admin:setting:referral_inviter_reward"),
        ],
        [
            InlineKeyboardButton("🎁 مكافأة المدعو", callback_data="admin:setting:referral_new_user_reward"),
            InlineKeyboardButton("💳 عمولة التحويل", callback_data="admin:setting:transfer_fee"),
        ],
        [
            InlineKeyboardButton("⬇️ حد التحويل الأدنى", callback_data="admin:setting:transfer_min"),
            InlineKeyboardButton("⬆️ حد التحويل الأقصى", callback_data="admin:setting:transfer_max"),
        ],
        [
            InlineKeyboardButton("🏆 المراكز الـ 5 والدعوات", callback_data="admin:ranks_menu"),
        ],
        [
            InlineKeyboardButton("🤖 الحسابات المجدولة ودرع الحماية", callback_data="admin:workers_menu"),
        ],
        [
            InlineKeyboardButton("✏️ تعديل أسماء الأزرار", callback_data="admin:labels_menu"),
            InlineKeyboardButton("🎨 ألوان الأزرار", callback_data="admin:colors_menu"),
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


async def _render_colors_menu(
    query,
    db: Database,
    context: ContextTypes.DEFAULT_TYPE,
    selected_key: str | None = None,
) -> None:
    colors = await _get_button_colors_map(db, context)
    active_key = selected_key if selected_key in _LABEL_NAMES else next(iter(_LABEL_NAMES.keys()))
    current_color = colors.get(active_key, "default")

    lines = [
        "🎨 **إعدادات ألوان الأزرار**\n",
        f"• الزر المحدد: **{_LABEL_NAMES[active_key]}**",
        f"• اللون الحالي: **{_COLOR_LABELS.get(current_color, current_color)}**\n",
        "اختر الزر أولًا ثم اضغط على اللون المطلوب:",
    ]

    rows: list[list[InlineKeyboardButton]] = []
    label_items = list(_LABEL_NAMES.items())
    for i in range(0, len(label_items), 2):
        row: list[InlineKeyboardButton] = []
        for k, ar_name in label_items[i : i + 2]:
            c_name = _COLOR_LABELS.get(colors.get(k, "default"), "افتراضي")
            mark = "▪️ " if k == active_key else ""
            row.append(
                InlineKeyboardButton(
                    f"{mark}{ar_name[:12]} ({c_name.split()[0]})",
                    callback_data=f"admin:colors_menu:{k}",
                )
            )
        rows.append(row)

    color_row: list[InlineKeyboardButton] = []
    for c_key in _COLOR_OPTIONS:
        mark = "✅ " if current_color == c_key else ""
        color_row.append(
            InlineKeyboardButton(
                f"{mark}{_COLOR_LABELS[c_key]}",
                callback_data=f"admin:color_set:{active_key}:{c_key}",
            )
        )
    rows.append(color_row[:2])
    rows.append(color_row[2:])
    rows.append([InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")])

    await _safe_edit_message(query, "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))


async def _render_workers_menu(query, db: Database) -> None:
    stats = await db.get_worker_accounts_stats()
    auto_enabled = (await db.get_setting("fake_accounts_auto_enabled", "0")) == "1"

    text = (
        "🤖 **إعدادات الحسابات المجدولة ودرع الحماية**\n\n"
        f"• حالة التشغيل التلقائي: {'مفعّل ✅' if auto_enabled else 'متوقف ⏸'}\n"
        f"• الحد الأقصى المسموح في الإعدادات: `{stats['max_limit']}` (حتى 30,000)\n"
        f"• إجمالي الحسابات المربوطة: `{stats['total']}`\n"
        f"  - نشطة: `{stats['active']}` | محظورة/منتهية: `{stats['banned']}` | غير مصرحة: `{stats['unauthorized']}` | مراجعة: `{stats['needs_review']}`\n"
        f"• حسابات بدرع حماية مفعّل: `{stats['shielded']}`\n"
        f"• مهام مجدولة / منضمة حاليًا / غادرت: `{stats['scheduled_joins']}` / `{stats['active_stays']}` / `{stats['completed_leaves']}`\n"
        "• مدة البقاء قبل المغادرة التلقائية: `24 - 48` ساعة مع التفاعل على آخر منشور."
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"التشغيل: {'إيقاف ⏸' if auto_enabled else 'تفعيل ▶️'}",
                callback_data="admin:workers:toggle_auto",
            ),
            InlineKeyboardButton("🎯 ضبط الحد (حتى 30000)", callback_data="admin:workers:set_limit"),
        ],
        [
            InlineKeyboardButton("📌 جدولة حملة بالعدد المطلوب", callback_data="admin:workers:schedule_campaign"),
            InlineKeyboardButton("♻️ استعادة المقيدة المنتهية", callback_data="admin:workers:recover"),
        ],
        [
            InlineKeyboardButton("🖼 مزامنة الملفات الشخصية", callback_data="admin:workers:sync_profiles"),
        ],
        [
            InlineKeyboardButton("🔄 تحديث", callback_data="admin:workers_menu"),
            InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings"),
        ],
    ])
    await _safe_edit_message(query, text, parse_mode="Markdown", reply_markup=markup)


async def _render_settings_view(query, db: Database, context: ContextTypes.DEFAULT_TYPE | None = None) -> None:
    daily = await db.get_setting("daily_reward", "5")
    campaign_reward = await db.get_setting("default_campaign_reward", "20")
    forced_rew = await db.get_setting("forced_join_reward", "30")
    slow_rew = await db.get_setting("slow_join_reward", "20")
    stars_rate = await db.get_setting("stars_points_rate", "50")
    inviter = await db.get_setting("referral_inviter_reward", "10")
    new_user = await db.get_setting("referral_new_user_reward", "5")
    t_min = await db.get_setting("transfer_min", "10")
    t_max = await db.get_setting("transfer_max", "50000")
    t_fee = await db.get_setting("transfer_fee", "5")
    maintenance = (await db.get_setting("maintenance", "0")) == "1"
    chats = await db.get_required_chats()
    w_stats = await db.get_worker_accounts_stats()
    colors = await _get_button_colors_map(db, context) if context else {}
    colored_count = sum(1 for k in _LABEL_NAMES if colors.get(k, "default") != "default")

    text = (
        "⚙️ **إعدادات البوت**\n\n"
        f"• نقاط لكل نجمة (Stars): `{stars_rate}` نقطة\n"
        f"• نقاط عضو (اشتراك إجباري): `{forced_rew}`\n"
        f"• نقاط عضو (اشتراك بطيء): `{slow_rew}`\n"
        f"• الهدية اليومية: `{daily}`\n"
        f"• نقاط التمويل الافتراضية: `{campaign_reward}`\n"
        f"• مكافأة الداعي / المدعو: `{inviter}` / `{new_user}`\n"
        f"• التحويل (أدنى/أقصى/عمولة): `{t_min}` / `{t_max}` / `{t_fee}`\n"
        f"• حد الحسابات المجدولة: `{w_stats['max_limit']}` (مربوط: `{w_stats['total']}`)\n"
        f"• أزرار ملوّنة مخصصة: `{colored_count}/{len(_LABEL_NAMES)}`\n"
        f"• وضع الصيانة: {'مفعّل' if maintenance else 'متوقف'}\n"
        f"• اشتراكات إجبارية مفعّلة: `{len(chats)}`"
    )
    await _safe_edit_message(query, text, parse_mode="Markdown", reply_markup=_settings_keyboard(maintenance))


async def _render_visitors_view(query, db: Database) -> None:
    visitors = await db.recent_visitors(limit=15)
    lines = ["🕒 **سجل الداخلين إلى البوت (الاسم · ID · الوقت)**\n"]
    if not visitors:
        lines.append("• لا يوجد مستخدمون مسجلون بعد.")
    else:
        for idx, v in enumerate(visitors, start=1):
            name = (v.get("first_name") or v.get("username") or "بدون اسم").replace("*", "").replace("`", "")[:22]
            uid = v.get("user_id")
            seen = str(v.get("last_seen") or "")[:19].replace("T", " ")
            lines.append(f"{idx}. **{name}** | `{uid}`\n   🕒 `{seen}`")

    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 تحديث", callback_data="admin:visitors")],
        [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
    ])
    await _safe_edit_message(query, "\n".join(lines), parse_mode="Markdown", reply_markup=markup)


async def _render_economy_view(query, db: Database) -> None:
    eco = await db.economy_inflation_report()
    text = (
        "📈 **التضخم وإجمالي نقاط المستخدمين**\n\n"
        f"• إجمالي نقاط جميع المستخدمين: `{eco['users_points_sum']}` نقطة\n"
        f"• النقاط المحجوزة في التمويل: `{eco['funded_reserved']}` نقطة\n"
        f"• إجمالي النقاط الكلي في النظام: `{eco['grand_total_points']}` نقطة\n"
        f"• عدد الحسابات التي تملك نقاطًا: `{eco['users_with_points']}` / `{eco['total_users']}`\n"
        f"• متوسط النقاط لكل مستخدم: `{eco['avg_per_user']}` نقطة\n"
        f"• إجمالي سالب نقاط المغادرة: `{eco['total_join_debt']}` نقطة\n"
        f"• نسبة النقاط غير المحجوزة: `{eco['idle_ratio']}%`\n"
        f"• حالة التضخم: **{eco['inflation_state']}**"
    )
    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🏆 ترتيب الأرصدة (كبير → صغير)", callback_data="admin:balances_desc"),
            InlineKeyboardButton("🕒 سجل الداخلين", callback_data="admin:visitors"),
        ],
        [InlineKeyboardButton("🔄 تحديث", callback_data="admin:economy")],
        [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
    ])
    await _safe_edit_message(query, text, parse_mode="Markdown", reply_markup=markup)


async def _render_balances_desc_view(query, db: Database) -> None:
    rows = await db.users_by_balance_desc(limit=25, only_with_points=True)
    lines = ["🏆 **الحسابات التي تملك نقاطًا (من الكبير إلى الصغير)**\n"]
    if not rows:
        lines.append("• لا يوجد أي حساب يملك نقاطًا حاليًا.")
    else:
        for idx, r in enumerate(rows, start=1):
            name = (r.get("first_name") or r.get("username") or "بدون اسم").replace("*", "").replace("`", "")[:22]
            uid = r.get("user_id")
            bal = int(r.get("balance") or 0)
            lines.append(f"{idx}. **{name}** (`{uid}`) — 💎 `{bal}` نقطة")

    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📈 التضخم والإجمالي", callback_data="admin:economy"),
            InlineKeyboardButton("🔄 تحديث", callback_data="admin:balances_desc"),
        ],
        [InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")],
    ])
    await _safe_edit_message(query, "\n".join(lines), parse_mode="Markdown", reply_markup=markup)


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not await _is_admin(query, context) or not query or not query.from_user:
        return

    actor_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""
    admin_lang = await _get_admin_lang(db, actor_id, query.from_user.language_code, context)

    if data == "admin:home":
        _clear_admin_flow(context)
        labels = await db.get_button_labels()
        colors = await _get_button_colors_map(db, context)
        await _safe_edit_message(
            query,
            "🛠 **لوحة تحكم المدير**\nاختر القسم:",
            parse_mode="Markdown",
            reply_markup=_build_admin_home_markup(labels, colors, lang=admin_lang),
        )
        return

    if data == "admin:visitors":
        _clear_admin_flow(context)
        await _render_visitors_view(query, db)
        return

    if data == "admin:economy":
        _clear_admin_flow(context)
        await _render_economy_view(query, db)
        return

    if data == "admin:balances_desc":
        _clear_admin_flow(context)
        await _render_balances_desc_view(query, db)
        return

    if data == "admin:workers_menu":
        _clear_admin_flow(context)
        await _render_workers_menu(query, db)
        return

    if data == "admin:workers:toggle_auto":
        _clear_admin_flow(context)
        current = await db.get_setting("fake_accounts_auto_enabled", "0")
        new_val = "0" if current == "1" else "1"
        await db.set_setting("fake_accounts_auto_enabled", new_val)
        await db.add_admin_log(actor_id, "workers_auto_toggle", new_val)
        await _render_workers_menu(query, db)
        return

    if data == "admin:workers:set_limit":
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_worker_max_limit"
        await _safe_edit_message(
            query,
            f"أرسل الحد الأقصى المطلوب للحسابات (رقم صحيح من 0 إلى {_MAX_FAKE_ACCOUNTS_LIMIT}).\nاكتب /cancel للإلغاء.",
        )
        return

    if data == "admin:workers:schedule_campaign":
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_worker_schedule_campaign"
        await _safe_edit_message(
            query,
            "أرسل رقم الحملة (Campaign ID) لجدولة حسابات مطابقة لعدد الأعضاء المطلوب في الحملة فقط.\nاكتب /cancel للإلغاء.",
        )
        return

    if data == "admin:workers:recover":
        _clear_admin_flow(context)
        recovered = await db.recover_expired_worker_floods()
        await db.add_admin_log(actor_id, "workers_recover", f"recovered={recovered}")
        await _safe_answer_query(query, f"تمت استعادة {recovered} حساب.", show_alert=True)
        await _render_workers_menu(query, db)
        return

    if data == "admin:workers:sync_profiles":
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_worker_sync_profiles"
        await _safe_edit_message(
            query,
            "كم عدد الحسابات التي تريد مزامنة اسمها وصورتها الشخصية الآن؟ أرسل رقمًا من 1 إلى 100.\nاكتب /cancel للإلغاء.",
        )
        return

    if data == "admin:ranks_menu":
        _clear_admin_flow(context)
        cfg = await db.get_rank_config()
        lines = ["🏆 **إعدادات المراكز الخمسة والدعوات**\n"]
        rows: list[list[InlineKeyboardButton]] = []
        for pos in ("1", "2", "3", "4", "5"):
            lines.append(f"• المركز {pos}: جائزة `{cfg[pos]['points']}` نقطة | دعوات محددة: `{cfg[pos]['invites']}`")
            rows.append([
                InlineKeyboardButton(f"نقاط المركز {pos}", callback_data=f"admin:rank_set:{pos}:points"),
                InlineKeyboardButton(f"دعوات المركز {pos}", callback_data=f"admin:rank_set:{pos}:invites"),
            ])
        rows.append([InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")])
        await _safe_edit_message(query, "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("admin:rank_set:"):
        parts = data.split(":")
        if len(parts) < 4:
            return
        pos, field = parts[2], parts[3]
        if pos not in ("1", "2", "3", "4", "5") or field not in ("points", "invites"):
            return
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_rank_value"
        context.user_data["flow_data"] = {"pos": pos, "field": field}
        field_ar = "قيمة النقاط الممنوحة" if field == "points" else "عدد الدعوات المحدد"
        await _safe_edit_message(query, f"أرسل {field_ar} للمركز {pos} (رقم صحيح من 0 إلى 100000). اكتب /cancel للإلغاء.")
        return

    if data == "admin:labels_menu":
        _clear_admin_flow(context)
        labels = await db.get_button_labels()
        lines = ["✏️ **تعديل أسماء الأزرار**\nاختر الزر لتغيير اسمه الحالي:"]
        rows: list[list[InlineKeyboardButton]] = []
        for k, ar_name in _LABEL_NAMES.items():
            current_txt = labels.get(k, ar_name)
            lines.append(f"• {ar_name}: `{current_txt}`")
            rows.append([InlineKeyboardButton(f"تعديل: {ar_name}", callback_data=f"admin:label_edit:{k}")])
        rows.append([InlineKeyboardButton("⬅️ إعدادات", callback_data="admin:settings")])
        await _safe_edit_message(query, "\n".join(lines), parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data == "admin:colors_menu" or data.startswith("admin:colors_menu:"):
        _clear_admin_flow(context)
        selected_key = data.split(":", 2)[2] if data.startswith("admin:colors_menu:") else None
        await _render_colors_menu(query, db, context, selected_key=selected_key)
        return

    if data.startswith("admin:color_set:"):
        parts = data.split(":")
        if len(parts) < 4:
            return
        btn_key, color_key = parts[2], parts[3]
        if btn_key not in _LABEL_NAMES or color_key not in _COLOR_OPTIONS:
            return
        _clear_admin_flow(context)
        await _set_button_color_value(db, context, btn_key, color_key)
        await db.add_admin_log(actor_id, "button_color_update", f"{btn_key}={color_key}")
        await _render_colors_menu(query, db, context, selected_key=btn_key)
        return

    if data.startswith("admin:label_edit:"):
        k = data.split(":", 2)[2]
        if k not in _LABEL_NAMES:
            return
        _clear_admin_flow(context)
        context.user_data["flow"] = "admin_label_value"
        context.user_data["flow_data"] = {"label_key": k}
        await _safe_edit_message(query, f"أرسل الاسم الجديد لزر ({_LABEL_NAMES[k]}). اكتب /cancel للإلغاء.")
        return

    if data == "admin:stats":
        stats = await db.admin_stats()
        eco = await db.economy_inflation_report()
        text = (
            "📊 **إحصائيات البوت**\n\n"
            f"👥 المستخدمون: {stats['users']}\n"
            f"💰 النقاط المتداولة والمحجوزة: {stats['points']}\n"
            f"💎 إجمالي أرصدة المستخدمين: {eco['users_points_sum']}\n"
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

        rows = []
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

        rows = [[btn] for btn in actions]
        if c.get("public_link") and str(c["public_link"]).startswith(("https://", "http://")):
            rows.append([InlineKeyboardButton("فتح القناة/المجموعة", url=c["public_link"])])
        rows.append([InlineKeyboardButton("⬅️ التمويل", callback_data="admin:campaigns")])

        details = (
            f"📣 تفاصيل التمويل #{campaign_id}\n\n"
            f"المالك: {c['owner_id']}\n"
            f"الوجهة: {c['chat_title']}\n"
            f"النوع: {c.get('campaign_mode') or 'slow'}\n"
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
        if changed and new_status == "active":
            await auto_schedule_on_activation(db, campaign_id, new_status)
        await db.add_admin_log(actor_id, f"campaign_{action}", f"campaign_id={campaign_id}")
        message = (
            "تم تحديث التمويل وجدولة الحسابات المطلوبة."
            if (changed and new_status == "active")
            else ("تم تحديث التمويل." if changed else "تعذر تحديث التمويل.")
        )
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
        await _render_settings_view(query, db, context)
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
        min_val = (
            1
            if key
            in (
                "default_campaign_reward",
                "forced_join_reward",
                "slow_join_reward",
                "stars_points_rate",
                "transfer_min",
                "transfer_max",
            )
            else 0
        )
        hint = " (كم نقطة تمنح لكل نجمة واحدة)" if key == "stars_points_rate" else ""
        await _safe_edit_message(query, f"أرسل القيمة الجديدة كعدد صحيح من {min_val} إلى {_MAX_SETTING_VALUE}{hint}.")
        return

    if data == "admin:maintenance:toggle":
        current = await db.get_setting("maintenance", "0")
        new_value = "0" if current == "1" else "1"
        await db.set_setting("maintenance", new_value)
        await db.add_admin_log(actor_id, "maintenance_toggle", new_value)
        await _render_settings_view(query, db, context)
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

    if flow == "admin_worker_max_limit":
        cleaned = text.strip()
        val = 0 if cleaned == "0" else is_positive_int(cleaned, _MAX_FAKE_ACCOUNTS_LIMIT)
        if val is None:
            await msg.reply_text(f"أرسل رقمًا صحيحًا من 0 إلى {_MAX_FAKE_ACCOUNTS_LIMIT}.")
            return True
        saved = await db.set_fake_accounts_max_limit(val)
        await db.add_admin_log(admin_id, "workers_max_limit", str(saved))
        _clear_admin_flow(context)
        await msg.reply_text(f"✅ تم تحديث الحد الأقصى للحسابات إلى: {saved}")
        return True

    if flow == "admin_worker_schedule_campaign":
        camp_id = is_positive_int(text, 100_000_000)
        if not camp_id:
            await msg.reply_text("أرسل رقم حملة صحيحًا موجبًا.")
            return True
        camp = await db.get_campaign(camp_id)
        if not camp:
            await msg.reply_text("لم يتم العثور على حملة بهذا الرقم.")
            return True
        scheduled, target = await db.schedule_campaign_workers(camp_id)
        await db.add_admin_log(admin_id, "workers_schedule_campaign", f"camp={camp_id}, scheduled={scheduled}/{target}")
        _clear_admin_flow(context)
        await msg.reply_text(
            f"✅ تمت جدولة `{scheduled}` حسابًا من أصل `{target}` مطلوبين للحملة #{camp_id}.\n"
            f"سيتم الانضمام والتفاعل على آخر منشور ثم المغادرة تلقائيًا خلال 24 - 48 ساعة.",
            parse_mode="Markdown",
        )
        return True

    if flow == "admin_worker_sync_profiles":
        limit_val = is_positive_int(text, 100)
        if not limit_val:
            await msg.reply_text("أرسل رقمًا صحيحًا من 1 إلى 100.")
            return True
        _clear_admin_flow(context)
        await msg.reply_text(f"⏳ جارٍ مزامنة الملفات الشخصية لعدد `{limit_val}` حساب في الخلفية...", parse_mode="Markdown")

        async def _sync_bg():
            from app import run_profile_sync_batch

            done = await run_profile_sync_batch(db, limit=limit_val)
            try:
                await msg.reply_text(f"✅ اكتملت مزامنة الملفات الشخصية. الحسابات المحدّثة: `{done}`.", parse_mode="Markdown")
            except Exception:
                pass

        asyncio.create_task(_sync_bg())
        return True

    if flow == "admin_rank_value":
        val = _parse_setting_value(text)
        if val is None:
            await msg.reply_text("أرسل رقمًا صحيحًا من 0 إلى 100000.")
            return True
        fdata = context.user_data.get("flow_data") or {}
        pos = str(fdata.get("pos") or "")
        field = str(fdata.get("field") or "")
        _clear_admin_flow(context)
        await db.set_rank_value(pos, field, val)
        await db.add_admin_log(admin_id, "rank_update", f"pos={pos}, field={field}, val={val}")
        await msg.reply_text("✅ تم تحديث إعداد المركز بنجاح.")
        return True

    if flow == "admin_label_value":
        if not text or len(text) > 64:
            await msg.reply_text("أرسل اسمًا نصيًا لا يتجاوز 64 حرفًا.")
            return True
        fdata = context.user_data.get("flow_data") or {}
        lkey = str(fdata.get("label_key") or "")
        _clear_admin_flow(context)
        if lkey:
            await db.set_button_label(lkey, text)
            await db.add_admin_log(admin_id, "label_update", f"{lkey}={text}")
            await msg.reply_text("✅ تم تحديث اسم الزر بنجاح.")
        return True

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
                user_row = await db.get_user(target_id) or {}
                u_lang = resolve_user_lang(user_row.get("language_code") or user_row.get("lang"))
                notify_pack = _POINT_NOTIFY_TEXTS.get(u_lang) or _POINT_NOTIFY_TEXTS["ar"]
                tpl = notify_pack["deduct"] if signed < 0 else notify_pack["add"]
                await context.bot.send_message(
                    target_id,
                    tpl.format(amount=amount, balance=balance),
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

        min_val = (
            1
            if key
            in (
                "default_campaign_reward",
                "forced_join_reward",
                "slow_join_reward",
                "stars_points_rate",
                "transfer_min",
                "transfer_max",
            )
            else 0
        )
        value = _parse_setting_value(text)
        if value is None or value < min_val:
            await msg.reply_text(f"القيمة يجب أن تكون عددًا صحيحًا من {min_val} إلى {_MAX_SETTING_VALUE}.")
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
