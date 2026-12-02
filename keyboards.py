from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def main_menu(is_admin: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("💰 رصيدي وسجل النقاط", callback_data="user:wallet"),
            InlineKeyboardButton("🎁 الهدية اليومية", callback_data="user:daily"),
        ],
        [
            InlineKeyboardButton("📣 الحملات المتاحة", callback_data="campaigns:list"),
            InlineKeyboardButton("➕ إنشاء حملة", callback_data="campaigns:create"),
        ],
        [
            InlineKeyboardButton("👥 رابط الإحالة", callback_data="user:referral"),
            InlineKeyboardButton("🛒 الشحن والإعلانات", callback_data="user:contact"),
        ],
        [
            InlineKeyboardButton("ℹ️ المساعدة", callback_data="user:help"),
        ],
    ]
    if is_admin:
        rows.append([InlineKeyboardButton("🛠 لوحة المدير", callback_data="admin:home")])
    return InlineKeyboardMarkup(rows)


def admin_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 الإحصائيات", callback_data="admin:stats"),
            InlineKeyboardButton("📋 إدارة الحملات", callback_data="admin:campaigns"),
        ],
        [
            InlineKeyboardButton("👤 إدارة المستخدمين", callback_data="admin:users"),
            InlineKeyboardButton("📢 إذاعة", callback_data="admin:broadcast"),
        ],
        [
            InlineKeyboardButton("⚙️ إعدادات البوت", callback_data="admin:settings"),
        ],
        [
            InlineKeyboardButton("⬅️ القائمة الرئيسية", callback_data="user:home"),
        ],
    ])


def back_admin() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ رجوع", callback_data="admin:home")]])


def back_home() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]])
