from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

VALID_BUTTON_STYLES = ("default", "primary", "success", "danger")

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
    "future_hub": "🌌 الشاشة المستقبلية",
    "lang": "🌐 اللغة / Language",
}

DEFAULT_BUTTON_STYLES: dict[str, str] = {
    "earn": "success",
    "create_campaign": "primary",
    "transfer": "primary",
    "account": "primary",
    "invite": "success",
    "top": "primary",
    "shop": "danger",
    "daily": "success",
    "my_campaigns": "primary",
    "future_hub": "primary",
    "lang": "default",
    "wallet": "primary",
    "admin_panel": "danger",
    "admin_stats": "primary",
    "admin_campaigns": "success",
    "admin_users": "primary",
    "admin_broadcast": "danger",
    "admin_settings": "primary",
}

BUTTON_TRANSLATIONS: dict[str, dict[str, str]] = {
    "ar": {
        **DEFAULT_BUTTON_LABELS,
        "wallet": "💼 المحفظة والحركات",
        "admin_panel": "🛠 لوحة التحكم",
        "admin_stats": "📊 الإحصائيات",
        "admin_campaigns": "📣 إدارة التمويل",
        "admin_users": "👤 إدارة المستخدمين",
        "admin_broadcast": "📢 إذاعة",
        "admin_settings": "⚙️ الإعدادات",
    },
    "en": {
        "earn": "💎 Earn Points",
        "create_campaign": "🚀 Fund Channel / Group",
        "transfer": "💸 Transfer Points",
        "account": "👤 Account Info",
        "invite": "🤝 Invite a Friend",
        "top": "🏆 Top Members",
        "shop": "🛒 Top-up & Ads",
        "daily": "🎁 Daily Gift",
        "my_campaigns": "📋 My Campaigns",
        "future_hub": "🌌 Future Hub",
        "lang": "🌐 Language",
        "wallet": "💼 Wallet & History",
        "admin_panel": "🛠 Admin Panel",
        "admin_stats": "📊 Statistics",
        "admin_campaigns": "📣 Manage Campaigns",
        "admin_users": "👤 Manage Users",
        "admin_broadcast": "📢 Broadcast",
        "admin_settings": "⚙️ Settings",
    },
    "es": {
        "earn": "💎 Ganar puntos",
        "create_campaign": "🚀 Financiar canal o grupo",
        "transfer": "💸 Transferir puntos",
        "account": "👤 Info de cuenta",
        "invite": "🤝 Invitar amigo",
        "top": "🏆 Mejores miembros",
        "shop": "🛒 Recargas y anuncios",
        "daily": "🎁 Regalo diario",
        "my_campaigns": "📋 Mis campañas",
        "future_hub": "🌌 Centro futuro",
        "lang": "🌐 Idioma",
        "wallet": "💼 Billetera y movimientos",
        "admin_panel": "🛠 Panel de control",
        "admin_stats": "📊 Estadísticas",
        "admin_campaigns": "📣 Gestionar campañas",
        "admin_users": "👤 Gestionar usuarios",
        "admin_broadcast": "📢 Difusión",
        "admin_settings": "⚙️ Ajustes",
    },
    "fr": {
        "earn": "💎 Gagner des points",
        "create_campaign": "🚀 Financer canal / groupe",
        "transfer": "💸 Transférer des points",
        "account": "👤 Infos du compte",
        "invite": "🤝 Inviter un ami",
        "top": "🏆 Meilleurs membres",
        "shop": "🛒 Recharge & pubs",
        "daily": "🎁 Cadeau quotidien",
        "my_campaigns": "📋 Mes campagnes",
        "future_hub": "🌌 Hub futur",
        "lang": "🌐 Langue",
        "wallet": "💼 Portefeuille & historique",
        "admin_panel": "🛠 Panneau admin",
        "admin_stats": "📊 Statistiques",
        "admin_campaigns": "📣 Gérer campagnes",
        "admin_users": "👤 Gérer utilisateurs",
        "admin_broadcast": "📢 Diffusion",
        "admin_settings": "⚙️ Paramètres",
    },
    "ru": {
        "earn": "💎 Заработать баллы",
        "create_campaign": "🚀 Продвигать канал / группу",
        "transfer": "💸 Перевод баллов",
        "account": "👤 Данные аккаунта",
        "invite": "🤝 Пригласить друга",
        "top": "🏆 Топ участников",
        "shop": "🛒 Пополнение и реклама",
        "daily": "🎁 Ежедневный бонус",
        "my_campaigns": "📋 Мои кампании",
        "future_hub": "🌌 Будущий хаб",
        "lang": "🌐 Язык",
        "wallet": "💼 Кошелёк и история",
        "admin_panel": "🛠 Панель управления",
        "admin_stats": "📊 Статистика",
        "admin_campaigns": "📣 Управление кампаниями",
        "admin_users": "👤 Управление пользователями",
        "admin_broadcast": "📢 Рассылка",
        "admin_settings": "⚙️ Настройки",
    },
    "tr": {
        "earn": "💎 Puan Kazan",
        "create_campaign": "🚀 Kanal / Grup Fonla",
        "transfer": "💸 Puan Transferi",
        "account": "👤 Hesap Bilgileri",
        "invite": "🤝 Arkadaş Davet Et",
        "top": "🏆 En İyiler",
        "shop": "🛒 Yükleme ve Reklam",
        "daily": "🎁 Günlük Hediye",
        "my_campaigns": "📋 Kampanyalarım",
        "future_hub": "🌌 Gelecek Merkezi",
        "lang": "🌐 Dil",
        "wallet": "💼 Cüzdan ve Hareketler",
        "admin_panel": "🛠 Yönetim Paneli",
        "admin_stats": "📊 İstatistikler",
        "admin_campaigns": "📣 Kampanya Yönetimi",
        "admin_users": "👤 Kullanıcı Yönetimi",
        "admin_broadcast": "📢 Duyuru",
        "admin_settings": "⚙️ Ayarlar",
    },
    "id": {
        "earn": "💎 Kumpulkan Poin",
        "create_campaign": "🚀 Danai Kanal / Grup",
        "transfer": "💸 Transfer Poin",
        "account": "👤 Info Akun",
        "invite": "🤝 Undang Teman",
        "top": "🏆 Anggota Terbaik",
        "shop": "🛒 Top-up & Iklan",
        "daily": "🎁 Hadiah Harian",
        "my_campaigns": "📋 Kampanye Saya",
        "future_hub": "🌌 Pusat Masa Depan",
        "lang": "🌐 Bahasa",
        "wallet": "💼 Dompet & Riwayat",
        "admin_panel": "🛠 Panel Admin",
        "admin_stats": "📊 Statistik",
        "admin_campaigns": "📣 Kelola Kampanye",
        "admin_users": "👤 Kelola Pengguna",
        "admin_broadcast": "📢 Siaran",
        "admin_settings": "⚙️ Pengaturan",
    },
    "pt": {
        "earn": "💎 Ganhar pontos",
        "create_campaign": "🚀 Impulsionar canal / grupo",
        "transfer": "💸 Transferir pontos",
        "account": "👤 Info da conta",
        "invite": "🤝 Convidar amigo",
        "top": "🏆 Top membros",
        "shop": "🛒 Recarga e anúncios",
        "daily": "🎁 Presente diário",
        "my_campaigns": "📋 Minhas campanhas",
        "future_hub": "🌌 Hub futuro",
        "lang": "🌐 Idioma",
        "wallet": "💼 Carteira e histórico",
        "admin_panel": "🛠 Painel admin",
        "admin_stats": "📊 Estatísticas",
        "admin_campaigns": "📣 Gerir campanhas",
        "admin_users": "👤 Gerir usuários",
        "admin_broadcast": "📢 Transmissão",
        "admin_settings": "⚙️ Configurações",
    },
    "fa": {
        "earn": "💎 کسب امتیاز",
        "create_campaign": "🚀 حمایت از کانال / گروه",
        "transfer": "💸 انتقال امتیاز",
        "account": "👤 اطلاعات حساب",
        "invite": "🤝 دعوت از دوست",
        "top": "🏆 برترین اعضا",
        "shop": "🛒 شارژ و تبلیغات",
        "daily": "🎁 هدیه روزانه",
        "my_campaigns": "📋 حمایت‌های من",
        "future_hub": "🌌 هاب آینده",
        "lang": "🌐 زبان",
        "wallet": "💼 کیف پول و تراکنش‌ها",
        "admin_panel": "🛠 پنل مدیریت",
        "admin_stats": "📊 آمارها",
        "admin_campaigns": "📣 مدیریت حمایت‌ها",
        "admin_users": "👤 مدیریت کاربران",
        "admin_broadcast": "📢 همگانی",
        "admin_settings": "⚙️ تنظیمات",
    },
    "de": {
        "earn": "💎 Punkte sammeln",
        "create_campaign": "🚀 Kanal / Gruppe fördern",
        "transfer": "💸 Punkte senden",
        "account": "👤 Kontoinfo",
        "invite": "🤝 Freund einladen",
        "top": "🏆 Top-Mitglieder",
        "shop": "🛒 Aufladen & Werbung",
        "daily": "🎁 Tägliches Geschenk",
        "my_campaigns": "📋 Meine Kampagnen",
        "future_hub": "🌌 Future Hub",
        "lang": "🌐 Sprache",
        "wallet": "💼 Wallet & Verlauf",
        "admin_panel": "🛠 Admin-Panel",
        "admin_stats": "📊 Statistiken",
        "admin_campaigns": "📣 Kampagnen verwalten",
        "admin_users": "👤 Nutzer verwalten",
        "admin_broadcast": "📢 Broadcast",
        "admin_settings": "⚙️ Einstellungen",
    },
    "zh": {
        "earn": "💎 赚取积分",
        "create_campaign": "🚀 推广频道 / 群组",
        "transfer": "💸 转移积分",
        "account": "👤 账户信息",
        "invite": "🤝 邀请好友",
        "top": "🏆 排行榜",
        "shop": "🛒 充值与广告",
        "daily": "🎁 每日奖励",
        "my_campaigns": "📋 我的推广",
        "future_hub": "🌌 未来中心",
        "lang": "🌐 语言",
        "wallet": "💼 钱包与记录",
        "admin_panel": "🛠 管理面板",
        "admin_stats": "📊 统计数据",
        "admin_campaigns": "📣 管理推广",
        "admin_users": "👤 管理用户",
        "admin_broadcast": "📢 群发广播",
        "admin_settings": "⚙️ 系统设置",
    },
    "ko": {
        "earn": "💎 포인트 적립",
        "create_campaign": "🚀 채널 / 그룹 홍보",
        "transfer": "💸 포인트 전송",
        "account": "👤 계정 정보",
        "invite": "🤝 친구 초대",
        "top": "🏆 상위 멤버",
        "shop": "🛒 충전 및 광고",
        "daily": "🎁 일일 선물",
        "my_campaigns": "📋 내 캠페인",
        "future_hub": "🌌 퓨처 허브",
        "lang": "🌐 언어",
        "wallet": "💼 지갑 및 내역",
        "admin_panel": "🛠 관리자 패널",
        "admin_stats": "📊 통계",
        "admin_campaigns": "📣 캠페인 관리",
        "admin_users": "👤 사용자 관리",
        "admin_broadcast": "📢 전체 공지",
        "admin_settings": "⚙️ 설정",
    },
    "ja": {
        "earn": "💎 ポイント獲得",
        "create_campaign": "🚀 チャンネル / グループ宣伝",
        "transfer": "💸 ポイント送金",
        "account": "👤 アカウント情報",
        "invite": "🤝 友達を招待",
        "top": "🏆 トップメンバー",
        "shop": "🛒 チャージ＆広告",
        "daily": "🎁 デイリーギフト",
        "my_campaigns": "📋 自分のキャンペーン",
        "future_hub": "🌌 フューチャーハブ",
        "lang": "🌐 言語",
        "wallet": "💼 ウォレット＆履歴",
        "admin_panel": "🛠 管理パネル",
        "admin_stats": "📊 統計",
        "admin_campaigns": "📣 キャンペーン管理",
        "admin_users": "👤 ユーザー管理",
        "admin_broadcast": "📢 一斉送信",
        "admin_settings": "⚙️ 設定",
    },
}


def _normalize_lang(lang: str | None) -> str:
    if not lang:
        return "ar"
    code = lang.strip().lower().replace("_", "-")
    base = code.split("-", 1)[0]
    return base if base in BUTTON_TRANSLATIONS else "ar"


def _normalize_style(style: str | None) -> str:
    if not style:
        return "default"
    clean = style.strip().lower()
    return clean if clean in VALID_BUTTON_STYLES else "default"


def _btn_text(key: str, lang: str, custom_labels: dict[str, str] | None) -> str:
    norm_lang = _normalize_lang(lang)
    lang_pack = BUTTON_TRANSLATIONS.get(norm_lang, BUTTON_TRANSLATIONS["ar"])
    ar_pack = BUTTON_TRANSLATIONS["ar"]
    text = lang_pack.get(key) or ar_pack.get(key, key)

    if isinstance(custom_labels, dict):
        custom_val = custom_labels.get(key)
        default_ar_val = DEFAULT_BUTTON_LABELS.get(key)
        if isinstance(custom_val, str) and custom_val.strip():
            clean_custom = custom_val.strip()
            if norm_lang == "ar" or clean_custom != default_ar_val:
                text = clean_custom

    return text


def _build_button(text: str, callback_data: str, style: str) -> InlineKeyboardButton:
    if style != "default":
        try:
            return InlineKeyboardButton(
                text=text,
                callback_data=callback_data,
                api_kwargs={"style": style},
            )
        except TypeError:
            logger.debug("InlineKeyboardButton rejected api_kwargs style=%s; falling back", style)
    return InlineKeyboardButton(text=text, callback_data=callback_data)


def _styled_inline_btn(
    key: str,
    callback_data: str,
    lang: str,
    custom_labels: dict[str, str] | None,
    custom_styles: dict[str, str] | None,
) -> InlineKeyboardButton:
    text = _btn_text(key, lang, custom_labels)
    raw_style = custom_styles.get(key) if isinstance(custom_styles, dict) else None
    style = _normalize_style(raw_style or DEFAULT_BUTTON_STYLES.get(key, "default"))
    return _build_button(text=text, callback_data=callback_data, style=style)


def main_menu(
    is_admin: bool = False,
    labels: dict[str, str] | None = None,
    lang: str = "ar",
    styles: dict[str, str] | None = None,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            _styled_inline_btn("earn", "campaigns:earn_hub", lang, labels, styles),
            _styled_inline_btn("create_campaign", "campaigns:create", lang, labels, styles),
        ],
        [
            _styled_inline_btn("transfer", "user:transfer", lang, labels, styles),
            _styled_inline_btn("account", "user:account", lang, labels, styles),
        ],
        [
            _styled_inline_btn("invite", "user:referral", lang, labels, styles),
            _styled_inline_btn("top", "user:top", lang, labels, styles),
        ],
        [
            _styled_inline_btn("daily", "user:daily", lang, labels, styles),
            _styled_inline_btn("my_campaigns", "campaigns:my", lang, labels, styles),
        ],
        [
            _styled_inline_btn("future_hub", "user:future_hub", lang, labels, styles),
            _styled_inline_btn("lang", "user:lang", lang, labels, styles),
        ],
        [
            _styled_inline_btn("shop", "user:shop", lang, labels, styles),
        ],
        [
            _styled_inline_btn("wallet", "user:wallet", lang, labels, styles),
        ],
    ]

    if is_admin:
        rows.append([_styled_inline_btn("admin_panel", "admin:home", lang, labels, styles)])

    return InlineKeyboardMarkup(rows)


def admin_menu(
    labels: dict[str, str] | None = None,
    lang: str = "ar",
    styles: dict[str, str] | None = None,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            _styled_inline_btn("admin_stats", "admin:stats", lang, labels, styles),
            _styled_inline_btn("admin_campaigns", "admin:campaigns", lang, labels, styles),
        ],
        [
            _styled_inline_btn("admin_users", "admin:users", lang, labels, styles),
            _styled_inline_btn("admin_broadcast", "admin:broadcast", lang, labels, styles),
        ],
        [
            _styled_inline_btn("admin_settings", "admin:settings", lang, labels, styles),
        ],
    ])
