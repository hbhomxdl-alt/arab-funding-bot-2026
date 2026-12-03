from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

DEFAULT_BUTTON_LABELS: dict[str, str] = {
    "earn": "💎 تجميع النقاط",
    "create_campaign": "🚀 تمويل قناتك أو مجموعتك",
    "transfer": "💸 تحويل النقاط",
    "account": "👤 معلومات حسابك",
    "invite": "🤝 ادعُ صديقاً",
    "top": "🏆 أفضل المشتركين",
    "shop": "🛒 الشحن والإعلانات",
    "daily": "🎁 الهدية اليومية",
    "my_campaigns": "📋 تمويلاتي",
}


def main_menu(is_admin: bool = False, labels: dict[str, str] | None = None) -> InlineKeyboardMarkup:
    lbl = dict(DEFAULT_BUTTON_LABELS)
    if isinstance(labels, dict):
        for k, v in labels.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                lbl[k] = v.strip()

    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(lbl["earn"], callback_data="campaigns:earn_hub"),
            InlineKeyboardButton(lbl["create_campaign"], callback_data="campaigns:create"),
        ],
        [
            InlineKeyboardButton(lbl["transfer"], callback_data="user:transfer"),
            InlineKeyboardButton(lbl["account"], callback_data="user:account"),
        ],
        [
            InlineKeyboardButton(lbl["invite"], callback_data="user:referral"),
            InlineKeyboardButton(lbl["top"], callback_data="user:top"),
        ],
        [
            InlineKeyboardButton(lbl["daily"], callback_data="user:daily"),
            InlineKeyboardButton(lbl["my_campaigns"], callback_data="campaigns:my"),
        ],
        [
            InlineKeyboardButton(lbl["shop"], callback_data="user:shop"),
        ],
        [
            InlineKeyboardButton("💼 المحفظة والحركات", callback_data="user:wallet"),
        ],
    ]

    if is_admin:
        rows.append([InlineKeyboardButton("🛠 لوحة التحكم", callback_data="admin:home")])

    return InlineKeyboardMarkup(rows)


def admin_menu(labels: dict[str, str] | None = None) -> InlineKeyboardMarkup:
    _ = labels
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 الإحصائيات", callback_data="admin:stats"),
            InlineKeyboardButton("📣 إدارة التمويل", callback_data="admin:campaigns"),
        ],
        [
            InlineKeyboardButton("👤 إدارة المستخدمين", callback_data="admin:users"),
            InlineKeyboardButton("📢 إذاعة", callback_data="admin:broadcast"),
        ],
        [
            InlineKeyboardButton("⚙️ الإعدادات", callback_data="admin:settings"),
        ],
    ])
