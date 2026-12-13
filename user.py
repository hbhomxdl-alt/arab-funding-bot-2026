from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from zoneinfo import ZoneInfo

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Update,
    WebAppInfo,
)
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from campaigns import user_is_member
from database import Database
from keyboards import main_menu
from membership import build_membership_keyboard, check_user_memberships
from security import is_positive_int

logger = logging.getLogger(__name__)

_TIMEZONE = ZoneInfo("Asia/Aden")
_DEFAULT_DAILY_REWARD = 5
_MAX_DAILY_REWARD = 100_000
_HOLD_HOURS = 24
_MAX_STARS_AMOUNT = 10_000
FUTURE_HUB_URL = "https://hbhomxdl-alt.github.io/arab-funding-bot-2026/future_hub.html"
ADMIN_USER_ID = 7443004715
_VALID_BGS = {"aurora", "particles", "cybergrid", "emerald", "sunset", "royal"}

SUPPORTED_LANGS: list[tuple[str, str]] = [
    ("ar", "🇸🇦 العربية"),
    ("en", "🇬🇧 English"),
    ("es", "🇪🇸 Español"),
    ("fr", "🇫🇷 Français"),
    ("ru", "🇷🇺 Русский"),
    ("tr", "🇹🇷 Türkçe"),
    ("id", "🇮🇩 Indonesia"),
    ("pt", "🇵🇹 Português"),
    ("fa", "🇮🇷 فارسی"),
    ("de", "🇩🇪 Deutsch"),
    ("zh", "🇨🇳 中文"),
    ("ko", "🇰🇷 한국어"),
    ("ja", "🇯🇵 日本語"),
]
_SUPPORTED_LANG_CODES = {code for code, _ in SUPPORTED_LANGS}

_USER_TEXTS: dict[str, dict[str, str]] = {
    "ar": {
        "home_title": "✨ **القائمة الرئيسية**",
        "back_home": "🏠 العودة إلى القائمة الرئيسية",
        "choose_lang": "🌐 **اختر لغة البوت المفضلة:**\nسيتم تطبيق اللغة مباشرة على القوائم والرسائل.",
        "lang_updated": "✅ تم تغيير لغة البوت إلى: **{lang_label}**",
        "banned": "🚫 حسابك موقوف عن استخدام البوت.",
        "maintenance": "🛠 البوت في وضع الصيانة حاليًا.",
        "sub_error": "تعذر التحقق من الاشتراك. تأكد من الانضمام وحاول مجددًا.",
        "sub_required": "يجب الاشتراك في القناة والمجموعة الخاصة بالبوت أولًا.",
        "forced_msg": "🔒 للمتابعة، يرجى الاشتراك في القنوات التالية:",
        "forced_check": "✅ تحقق من الاشتراكات",
        "sub_ok": "✅ تم التحقق من اشتراكك بنجاح.",
        "user_not_found": "تعذر العثور على بيانات حسابك.",
        "acc_title": "👤 **معلومات حسابك**\n",
        "acc_id": "🆔 الآيدي: `{uid}`",
        "acc_bal": "💎 الرصيد الحالي: `{bal}` نقطة",
        "acc_debt": "🔻 سالب نقاط الانضمام: `-{debt}` نقطة",
        "acc_refs": "👥 الإحالات المفعّلة: `{refs}`",
        "acc_daily": "🎁 الهدايا اليومية المستلمة: `{daily}`",
        "acc_txs": "💸 حركات التحويل: `{txs}`",
        "acc_spent": "📉 إجمالي النقاط المصروفة: `{spent}`",
        "acc_joined": "📅 تاريخ الانضمام: `{joined}`",
        "wal_bal": "💎 رصيدك: `{bal}` نقطة",
        "wal_debt": "🔻 سالب نقاط الانضمام المستحقة للخصم: `-{debt}` نقطة",
        "wal_recent": "آخر الحركات:",
        "wal_empty": "لا توجد حركات حتى الآن.",
        "wal_item": "• {kind}: {sign}{amount} نقطة — {note}",
        "tr_title": "💸 **تحويل النقاط**\n\n",
        "tr_bal": "💎 رصيدك الحالي: `{bal}` نقطة\n",
        "tr_min": "▫️ الحد الأدنى: `{t_min}` نقطة\n",
        "tr_max": "▫️ الحد الأقصى: `{t_max}` نقطة\n",
        "tr_fee": "▫️ العمولة: `{t_fee}` نقطة\n\n",
        "tr_ask_target": "أرسل الآن **آيدي المستلم (User ID)** أو **معرفه (@username)**.\nاكتب /cancel للإلغاء.",
        "tr_target_not_found": "لم يتم العثور على مستخدم بهذا الآيدي أو المعرف في البوت. أرسل قيمة صحيحة أو /cancel.",
        "tr_self": "لا يمكنك التحويل لنفسك. أرسل آيدي أو معرف مستخدم آخر.",
        "tr_ask_amount": "أرسل الآن عدد النقاط المراد تحويلها إلى `{target_id}`:\n(الحد الأدنى: `{t_min}` | الحد الأقصى: `{t_max}` | العمولة: `{t_fee}`)",
        "tr_bad_amount": "أرسل رقمًا صحيحًا بين `{t_min}` و `{t_max}`.",
        "tr_expired": "انتهت جلسة التحويل، أعد المحاولة.",
        "tr_done": "✅ تم تحويل `{amount}` نقطة إلى `{receiver_id}` (العمولة: `{t_fee}` نقطة).\n💎 رصيدك المتبقي: `{new_bal}` نقطة.",
        "tr_incoming": "💸 وصلك تحويل بقيمة `{amount}` نقطة من المستخدم `{uid}`.",
        "top_title": "🏆 **أفضل المشتركين والمراكز الخمسة**\n",
        "top_row_filled": "{medal} المركز {idx}: `{uid}` ({uname}) — دعوات: `{invites}` | جائزة المركز: `{pts}` نقطة (شرط/دعوات: `{req_inv}`)",
        "top_row_empty": "{medal} المركز {idx}: متاح — جائزة المركز: `{pts}` نقطة (دعوات: `{req_inv}`)",
        "shop_title": "🛒 **الشحن والإعلانات**\n\n",
        "shop_rate": "⭐ سعر النجمة حاليًا: **`{rate}` نقطة** لكل نجمة\n",
        "shop_b1": "• عند شحن النجوم تُمنح النقاط لرصيدك في البوت فورًا دون تأخير.\n",
        "shop_b2": "• أو يمكنك الشحن عبر **العملات الرقمية** بالتواصل المباشر مع صاحب البوت.\n\n",
        "shop_choose": "اختر طريقة الشحن المناسبة:",
        "shop_pkg": "⭐ {stars} نجوم ({pts} نقطة)",
        "shop_custom": "⭐ عدد نجوم مخصص",
        "shop_crypto_btn": "🪙 شحن عبر العملات الرقمية (تواصل خاص)",
        "stars_custom_title": "⭐ **شحن النجوم بعدد مخصص**\n\n",
        "stars_custom_body": "• كل `1` نجمة تساوي `{rate}` نقطة.\n• أرسل عدد النجوم المطلوب (رقم صحيح من `1` إلى `{max_stars}`).\nاكتب /cancel للإلغاء.",
        "stars_invalid": "قيمة النجوم غير صحيحة.",
        "stars_bad_input": "أرسل عدد نجوم صحيحًا من 1 إلى {max_stars} أو اكتب /cancel.",
        "stars_inv_title": "شحن {pts} نقطة ({stars} ⭐)",
        "stars_inv_desc": "شحن فوري لرصيدك داخل البوت بقيمة {pts} نقطة مقابل {stars} نجمة تيليجرام.",
        "stars_inv_label": "{stars} نجمة ({pts} نقطة)",
        "daily_claimed": "🎁 حصلت على `{reward}` نقاط. رصيدك الآن: `{balance}` نقطة.",
        "daily_debt": "\n🔻 لا يزال عليك سالب نقاط انضمام: `-{debt}` نقطة.",
        "daily_already": "استلمت هديتك اليومية من قبل. رصيدك الحالي: `{balance}` نقطة.",
        "ref_title": "🤝 **ادعُ صديقاً**\n\n",
        "ref_link": "🔗 رابط دعوتك الخاص:\n`{link}`\n\n",
        "ref_inviter": "• مكافأتك لكل صديق يفعّل حسابه: `{inv_reward}` نقطة\n",
        "ref_new": "• مكافأة صديقك عند الدخول: `{new_reward}` نقاط\n",
        "ref_count": "• عدد الأشخاص المدعوين عبر رابطك: `{refs}`",
        "hub_title": "🌌 **الشاشة المستقبلية (Future Hub)**\n\n",
        "hub_bal": "💎 رصيدك الحالي: `{bal}` نقطة\n",
        "hub_b1": "• عدّاد حي للنقاط وشريط تقدم للرتبة\n",
        "hub_b2": "• اختصارات فورية للشحن والهدية اليومية والدعوة\n\n",
        "hub_prompt": "اضغط على الزر بالأسفل لفتح الواجهة التفاعلية المتحركة:",
        "hub_open_btn": "🚀 تشغيل الشاشة المستقبلية",
    },
    "en": {
        "home_title": "✨ **Main Menu**",
        "back_home": "🏠 Back to Main Menu",
        "choose_lang": "🌐 **Choose your preferred bot language:**\nThe selected language applies directly to menus and messages.",
        "lang_updated": "✅ Bot language changed to: **{lang_label}**",
        "banned": "🚫 Your account is suspended from using the bot.",
        "maintenance": "🛠 The bot is currently under maintenance.",
        "sub_error": "Could not verify membership. Make sure you joined and try again.",
        "sub_required": "Please join the required bot channel and group first.",
        "forced_msg": "🔒 To continue, please join the following channels:",
        "forced_check": "✅ Verify Subscriptions",
        "sub_ok": "✅ Your subscription has been verified.",
        "user_not_found": "Could not find your account data.",
        "acc_title": "👤 **Account Information**\n",
        "acc_id": "🆔 User ID: `{uid}`",
        "acc_bal": "💎 Current Balance: `{bal}` points",
        "acc_debt": "🔻 Join Debt: `-{debt}` points",
        "acc_refs": "👥 Active Referrals: `{refs}`",
        "acc_daily": "🎁 Daily Gifts Claimed: `{daily}`",
        "acc_txs": "💸 Transfer Transactions: `{txs}`",
        "acc_spent": "📉 Total Points Spent: `{spent}`",
        "acc_joined": "📅 Joined Date: `{joined}`",
        "wal_bal": "💎 Balance: `{bal}` points",
        "wal_debt": "🔻 Pending Join Debt to Deduct: `-{debt}` points",
        "wal_recent": "Recent Transactions:",
        "wal_empty": "No transactions yet.",
        "wal_item": "• {kind}: {sign}{amount} pts — {note}",
        "tr_title": "💸 **Transfer Points**\n\n",
        "tr_bal": "💎 Current Balance: `{bal}` points\n",
        "tr_min": "▫️ Minimum: `{t_min}` points\n",
        "tr_max": "▫️ Maximum: `{t_max}` points\n",
        "tr_fee": "▫️ Fee: `{t_fee}` points\n\n",
        "tr_ask_target": "Send the recipient's **User ID** or **@username** now.\nType /cancel to cancel.",
        "tr_target_not_found": "No user found with that ID or username in the bot. Send a valid value or /cancel.",
        "tr_self": "You cannot transfer points to yourself. Send another user's ID or @username.",
        "tr_ask_amount": "Send the number of points to transfer to `{target_id}`:\n(Min: `{t_min}` | Max: `{t_max}` | Fee: `{t_fee}`)",
        "tr_bad_amount": "Send a valid number between `{t_min}` and `{t_max}`.",
        "tr_expired": "Transfer session expired. Please try again.",
        "tr_done": "✅ Transferred `{amount}` points to `{receiver_id}` (Fee: `{t_fee}` points).\n💎 Remaining Balance: `{new_bal}` points.",
        "tr_incoming": "💸 You received a transfer of `{amount}` points from user `{uid}`.",
        "top_title": "🏆 **Top Participants (Top 5)**\n",
        "top_row_filled": "{medal} Rank {idx}: `{uid}` ({uname}) — Invites: `{invites}` | Prize: `{pts}` pts (Req invites: `{req_inv}`)",
        "top_row_empty": "{medal} Rank {idx}: Open — Prize: `{pts}` pts (Invites: `{req_inv}`)",
        "shop_title": "🛒 **Top-Up & Ads**\n\n",
        "shop_rate": "⭐ Current Star Rate: **`{rate}` points** per star\n",
        "shop_b1": "• Stars top-ups credit your bot balance immediately.\n",
        "shop_b2": "• Or top up via **Crypto** by contacting the bot owner directly.\n\n",
        "shop_choose": "Choose a top-up option:",
        "shop_pkg": "⭐ {stars} Stars ({pts} pts)",
        "shop_custom": "⭐ Custom Stars Amount",
        "shop_crypto_btn": "🪙 Crypto Top-Up (Direct DM)",
        "stars_custom_title": "⭐ **Custom Stars Top-Up**\n\n",
        "stars_custom_body": "• `1` Star = `{rate}` points.\n• Send the number of stars (integer from `1` to `{max_stars}`).\nType /cancel to cancel.",
        "stars_invalid": "Invalid stars amount.",
        "stars_bad_input": "Send a valid integer from 1 to {max_stars} or type /cancel.",
        "stars_inv_title": "Top up {pts} points ({stars} ⭐)",
        "stars_inv_desc": "Instant bot balance top-up of {pts} points for {stars} Telegram Stars.",
        "stars_inv_label": "{stars} Stars ({pts} pts)",
        "daily_claimed": "🎁 You claimed `{reward}` points. Your balance is now `{balance}` points.",
        "daily_debt": "\n🔻 Remaining join debt: `-{debt}` points.",
        "daily_already": "You have already claimed your daily gift. Current balance: `{balance}` points.",
        "ref_title": "🤝 **Invite a Friend**\n\n",
        "ref_link": "🔗 Your personal invite link:\n`{link}`\n\n",
        "ref_inviter": "• Your reward per activated friend: `{inv_reward}` points\n",
        "ref_new": "• Friend's welcome reward: `{new_reward}` points\n",
        "ref_count": "• Total referrals via your link: `{refs}`",
        "hub_title": "🌌 **Future Hub**\n\n",
        "hub_bal": "💎 Current Balance: `{bal}` points\n",
        "hub_b1": "• Live points counter & rank progress bar\n",
        "hub_b2": "• Quick shortcuts for top-up, daily gift & referrals\n\n",
        "hub_prompt": "Tap the button below to launch the interactive interface:",
        "hub_open_btn": "🚀 Launch Future Hub",
    },
}


def _ut(lang: str, key: str, **kwargs: object) -> str:
    pack = _USER_TEXTS.get(lang) or (_USER_TEXTS["en"] if lang != "ar" else _USER_TEXTS["ar"])
    tpl = pack.get(key) or _USER_TEXTS["en"].get(key) or _USER_TEXTS["ar"].get(key, "")
    if kwargs:
        try:
            return tpl.format(**kwargs)
        except KeyError:
            return tpl
    return tpl


def _escape_md_inline(value: str) -> str:
    return value.replace("`", "").replace("*", "").replace("_", "")


def _get_admin_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    if ADMIN_USER_ID and int(ADMIN_USER_ID) > 0:
        return int(ADMIN_USER_ID)
    admin_id = context.application.bot_data.get("admin_id")
    try:
        return int(admin_id) if admin_id is not None else None
    except (TypeError, ValueError):
        return None


def _get_contact_username(context: ContextTypes.DEFAULT_TYPE) -> str:
    raw = str(context.application.bot_data.get("contact_username") or "@Habib75h6rf55").strip()
    if not raw:
        return "@Habib75h6rf55"
    return raw if raw.startswith("@") else f"@{raw}"


def _parse_daily_reward(raw_value: str) -> int:
    try:
        val = int(raw_value)
        return max(0, min(val, _MAX_DAILY_REWARD))
    except (TypeError, ValueError):
        return _DEFAULT_DAILY_REWARD


def _normalize_lang_code(raw: str | None) -> str | None:
    if not raw:
        return None
    code = str(raw).strip().lower().replace("_", "-").split("-", 1)[0]
    return code if code in _SUPPORTED_LANG_CODES else None


def _get_user_lang(
    user_row: dict | None = None,
    tg_user=None,
    context: ContextTypes.DEFAULT_TYPE | None = None,
) -> str:
    if context and isinstance(context.user_data, dict):
        ctx_lang = _normalize_lang_code(context.user_data.get("lang"))
        if ctx_lang:
            return ctx_lang
    if isinstance(user_row, dict):
        db_lang = _normalize_lang_code(user_row.get("lang"))
        if db_lang:
            if context and isinstance(context.user_data, dict):
                context.user_data["lang"] = db_lang
            return db_lang
    if tg_user and getattr(tg_user, "language_code", None):
        tg_lang = _normalize_lang_code(tg_user.language_code)
        if tg_lang:
            if context and isinstance(context.user_data, dict):
                context.user_data["lang"] = tg_lang
            return tg_lang
    return "ar"


async def _persist_user_lang(db: Database, user_id: int, lang: str) -> None:
    for fn_name in ("set_user_lang", "update_user_lang", "set_lang"):
        fn = getattr(db, fn_name, None)
        if callable(fn):
            try:
                await fn(user_id, lang)
                return
            except Exception:
                logger.debug("Could not persist user lang via %s for %s", fn_name, user_id)
    set_setting_fn = getattr(db, "set_setting", None)
    if callable(set_setting_fn):
        try:
            await set_setting_fn(f"user_lang:{user_id}", lang)
        except Exception:
            logger.debug("Could not persist user lang setting for %s", user_id)


async def _get_button_colors(db: Database, context: ContextTypes.DEFAULT_TYPE) -> dict[str, str]:
    cached = context.application.bot_data.get("button_colors")
    if isinstance(cached, dict) and cached:
        return cached
    get_colors_fn = getattr(db, "get_button_colors", None)
    if callable(get_colors_fn):
        try:
            colors = await get_colors_fn()
            if isinstance(colors, dict):
                context.application.bot_data["button_colors"] = colors
                return colors
        except Exception:
            logger.debug("Could not fetch button colors")
    return {}


def _language_keyboard() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for i in range(0, len(SUPPORTED_LANGS), 2):
        pair = SUPPORTED_LANGS[i : i + 2]
        row = [
            InlineKeyboardButton(label, callback_data=f"user:set_lang:{code}")
            for code, label in pair
        ]
        rows.append(row)
    rows.append([InlineKeyboardButton("🏠 القائمة الرئيسية / Main Menu", callback_data="user:home")])
    return InlineKeyboardMarkup(rows)


async def _get_hub_bg(db: Database) -> str:
    raw = str(await db.get_setting("future_hub_bg", "aurora") or "aurora").strip().lower()
    return raw if raw in _VALID_BGS else "aurora"


async def _get_stars_rate(db: Database) -> int:
    raw = await db.get_setting("stars_points_rate", "50")
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 50


async def _send_stars_invoice(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    db: Database,
    stars_amount: int,
    lang: str = "ar",
) -> None:
    if not query or not query.from_user:
        return
    clean_stars = max(1, min(_MAX_STARS_AMOUNT, int(stars_amount)))
    rate = await _get_stars_rate(db)
    total_points = clean_stars * rate
    payload = f"stars:{query.from_user.id}:{clean_stars}"

    await context.bot.send_invoice(
        chat_id=query.message.chat_id if query.message else query.from_user.id,
        title=_ut(lang, "stars_inv_title", pts=total_points, stars=clean_stars),
        description=_ut(lang, "stars_inv_desc", pts=total_points, stars=clean_stars),
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[
            LabeledPrice(
                label=_ut(lang, "stars_inv_label", stars=clean_stars, pts=total_points),
                amount=clean_stars,
            )
        ],
    )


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
        chat_name = _escape_md_inline(str(claim.get("chat_title") or claim.get("chat_id") or "القناة/المجموعة"))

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
    user_row = await db.get_user(user_id)
    lang = _get_user_lang(user_row, getattr(query, "from_user", None), context)

    if await db.is_banned(user_id):
        await _safe_edit(query, _ut(lang, "banned"))
        return False

    if not is_admin and (await db.get_setting("maintenance", "0")) == "1":
        await _safe_edit(query, _ut(lang, "maintenance"))
        return False

    if not is_admin:
        ok, _, api_error = await check_user_memberships(user_id, context, db)
        if not ok:
            msg = _ut(lang, "sub_error") if api_error else _ut(lang, "sub_required")
            await _safe_edit(query, msg, reply_markup=await build_membership_keyboard(db))
            return False

        forced_list = await db.list_active_forced_campaigns(limit=15)
        missing_forced: list[InlineKeyboardButton] = []
        for fc in forced_list:
            if int(fc["owner_id"]) == user_id:
                continue
            is_m = await user_is_member(context, fc["chat_id"], user_id)
            if is_m is False:
                missing_forced.append(
                    InlineKeyboardButton(f"📢 {str(fc['chat_title'])[:28]}", url=fc["public_link"])
                )
        if missing_forced:
            rows = [[btn] for btn in missing_forced]
            rows.append([InlineKeyboardButton(_ut(lang, "forced_check"), callback_data="membership:check")])
            await _safe_edit(query, _ut(lang, "forced_msg"), reply_markup=InlineKeyboardMarkup(rows))
            return False

    return True


async def open_future_hub(query, context: ContextTypes.DEFAULT_TYPE, db: Database, user_id: int) -> None:
    user = await db.get_user(user_id) or {}
    bal = int(user.get("balance") or 0)
    first_name = str(user.get("first_name") or "User").replace("&", "").replace("=", "")[:24]
    lang = _get_user_lang(user, getattr(query, "from_user", None), context)
    bg = await _get_hub_bg(db)
    admin_id = _get_admin_id(context)
    is_owner = 1 if admin_id is not None and int(user_id) == int(admin_id) else 0
    hub_url = f"{FUTURE_HUB_URL}?pts={bal}&name={first_name}&lang={lang}&bg={bg}&admin={is_owner}"

    text = (
        f"{_ut(lang, 'hub_title')}"
        f"{_ut(lang, 'hub_bal', bal=bal)}"
        f"{_ut(lang, 'hub_b1')}"
        f"{_ut(lang, 'hub_b2')}"
        f"{_ut(lang, 'hub_prompt')}"
    )
    rows = [
        [InlineKeyboardButton(_ut(lang, "hub_open_btn"), web_app=WebAppInfo(url=hub_url))],
        [InlineKeyboardButton(_ut(lang, "back_home"), callback_data="user:home")],
    ]
    await _safe_edit(query, text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))


async def handle_web_app_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or not msg.web_app_data:
        return

    db: Database = context.application.bot_data["db"]
    raw_data = msg.web_app_data.data or ""
    try:
        parsed = json.loads(raw_data)
    except Exception:
        parsed = {"action": raw_data}

    action = str(parsed.get("action") or "").strip()

    if action == "set_hub_bg":
        admin_id = _get_admin_id(context)
        if admin_id is None or int(user.id) != int(admin_id):
            await msg.reply_text("⛔ تغيير الخلفية متاح لصاحب البوت فقط.")
            return
        new_bg = str(parsed.get("bg") or "").strip().lower()
        if new_bg not in _VALID_BGS:
            await msg.reply_text("⚠️ اسم الخلفية غير صالح.")
            return
        await db.set_setting("future_hub_bg", new_bg)
        await msg.reply_text(
            f"🎨 تم تغيير خلفية الشاشة المستقبلية لجميع المستخدمين إلى: `{new_bg}`",
            parse_mode="Markdown",
        )
        return

    if action == "claim_daily_pulse":
        raw_reward = await db.get_setting("daily_reward", str(_DEFAULT_DAILY_REWARD))
        reward = _parse_daily_reward(raw_reward)
        day = datetime.now(_TIMEZONE).date().isoformat()
        ok, balance = await db.claim_daily(user.id, reward, day)
        if ok:
            await msg.reply_text(
                f"⚡ **نبضة الهدية اليومية مكتملة!**\n🎁 حصلت على `{reward}` نقاط.\n💎 رصيدك الآن: `{balance}` نقطة.",
                parse_mode="Markdown",
            )
        else:
            await msg.reply_text(
                f"⏳ استلمت هديتك اليومية بالفعل.\n💎 رصيدك الحالي: `{balance}` نقطة.",
                parse_mode="Markdown",
            )
        return

    if action == "open_stars_shop":
        rate = await _get_stars_rate(db)
        rows = [
            [
                InlineKeyboardButton(f"⭐ 5 نجوم ({5 * rate} نقطة)", callback_data="user:stars:5"),
                InlineKeyboardButton(f"⭐ 10 نجوم ({10 * rate} نقطة)", callback_data="user:stars:10"),
            ],
            [InlineKeyboardButton("⭐ عدد نجوم مخصص", callback_data="user:stars:custom")],
        ]
        await msg.reply_text(
            f"⭐ **الشحن الفوري بالنجوم**\nسعر النجمة حاليًا: `{rate}` نقطة.\nاختر الباقة:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if action == "open_crypto":
        contact = _get_contact_username(context)
        await msg.reply_text(
            "🪙 **الشحن عبر العملات الرقمية**\nتواصل خاص مع صاحب البوت لإتمام الشحن:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💬 تواصل خاص مع صاحب البوت", url=f"https://t.me/{contact.lstrip('@')}")]
            ]),
        )
        return

    if action == "open_referral":
        me = await context.bot.get_me()
        username = getattr(me, "username", None) or ""
        link = f"https://t.me/{username}?start=ref_{user.id}" if username else f"ref_{user.id}"
        await msg.reply_text(f"🤝 **رابط دعوتك الخاص:**\n`{link}`", parse_mode="Markdown")
        return

    await msg.reply_text("🌌 تم استقبال أمرك من الشاشة المستقبلية. اكتب /start لعرض القائمة الكاملة.")


async def membership_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await _safe_answer(query)
    if not query or not query.from_user:
        return

    db: Database = context.application.bot_data["db"]
    user_id = query.from_user.id
    admin_id = _get_admin_id(context)
    is_admin = admin_id is not None and user_id == admin_id
    labels = await db.get_button_labels()
    colors = await _get_button_colors(db, context)
    user_row = await db.get_user(user_id)
    lang = _get_user_lang(user_row, query.from_user, context)

    if await db.is_banned(user_id):
        await _safe_edit(query, _ut(lang, "banned"))
        return

    ok, _, api_error = await check_user_memberships(user_id, context, db)
    if not ok:
        text = _ut(lang, "sub_required")
        if api_error:
            text += f"\n{_ut(lang, 'sub_error')}"
        await _safe_edit(query, text, reply_markup=await build_membership_keyboard(db))
        return

    forced_list = await db.list_active_forced_campaigns(limit=15)
    missing_forced: list[InlineKeyboardButton] = []
    for fc in forced_list:
        if int(fc["owner_id"]) == user_id:
            continue
        is_m = await user_is_member(context, fc["chat_id"], user_id)
        if is_m is False:
            missing_forced.append(
                InlineKeyboardButton(f"📢 {str(fc['chat_title'])[:28]}", url=fc["public_link"])
            )
    if missing_forced:
        rows = [[btn] for btn in missing_forced]
        rows.append([InlineKeyboardButton(_ut(lang, "forced_check"), callback_data="membership:check")])
        await _safe_edit(query, _ut(lang, "forced_msg"), reply_markup=InlineKeyboardMarkup(rows))
        return

    await db.activate_referral(user_id)
    leave_notice = await check_and_notify_24h_leaves(db, context, user_id)
    prefix = f"{leave_notice}\n\n" if leave_notice else ""
    await _safe_edit(
        query,
        f"{prefix}{_ut(lang, 'sub_ok')}",
        parse_mode="Markdown",
        reply_markup=main_menu(is_admin, labels, lang, styles=colors),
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
    labels = await db.get_button_labels()
    colors = await _get_button_colors(db, context)
    user_row = await db.get_user(user_id)
    lang = _get_user_lang(user_row, query.from_user, context)

    if data == "user:lang":
        await _safe_edit(
            query,
            _ut(lang, "choose_lang"),
            parse_mode="Markdown",
            reply_markup=_language_keyboard(),
        )
        return

    if data.startswith("user:set_lang:"):
        chosen = _normalize_lang_code(data.split(":", 2)[2]) or "ar"
        context.user_data["lang"] = chosen
        await _persist_user_lang(db, user_id, chosen)
        lang_label = dict(SUPPORTED_LANGS).get(chosen, chosen)
        notice = _ut(chosen, "lang_updated", lang_label=lang_label)
        await _safe_edit(
            query,
            f"{notice}\n\n{_ut(chosen, 'home_title')}",
            parse_mode="Markdown",
            reply_markup=main_menu(is_admin, labels, chosen, styles=colors),
        )
        return

    if not await _gate(query, context, user_id):
        return

    leave_notice = await check_and_notify_24h_leaves(db, context, user_id)
    back_home = InlineKeyboardMarkup([[InlineKeyboardButton(_ut(lang, "back_home"), callback_data="user:home")]])

    if data == "user:home":
        home_text = f"{leave_notice}\n\n{_ut(lang, 'home_title')}" if leave_notice else _ut(lang, "home_title")
        await _safe_edit(query, home_text, parse_mode="Markdown", reply_markup=main_menu(is_admin, labels, lang, styles=colors))
        return

    if data == "user:future_hub":
        await open_future_hub(query, context, db, user_id)
        return

    if data == "user:account":
        user = user_row or await db.get_user(user_id)
        if not user:
            await _safe_edit(query, _ut(lang, "user_not_found"), reply_markup=back_home)
            return
        summary = await db.user_summary(user_id) or {}
        debt = int(user.get("join_debt") or 0)
        txs = await db.get_transactions(user_id, 50)
        daily_cnt = sum(1 for t in txs if t.get("kind") == "daily")
        transfer_cnt = sum(1 for t in txs if str(t.get("kind") or "").startswith("transfer_"))
        spent_total = sum(abs(int(t.get("amount") or 0)) for t in txs if int(t.get("amount") or 0) < 0)

        lines = [
            _ut(lang, "acc_title"),
            _ut(lang, "acc_id", uid=user["user_id"]),
            _ut(lang, "acc_bal", bal=user["balance"]),
        ]
        if debt > 0:
            lines.append(_ut(lang, "acc_debt", debt=debt))
        lines.extend([
            _ut(lang, "acc_refs", refs=int(summary.get("referrals") or 0)),
            _ut(lang, "acc_daily", daily=daily_cnt),
            _ut(lang, "acc_txs", txs=transfer_cnt),
            _ut(lang, "acc_spent", spent=spent_total),
            _ut(lang, "acc_joined", joined=str(user.get("created_at") or "")[:10]),
        ])
        if leave_notice:
            lines = [leave_notice, "", *lines]
        await _safe_edit(query, "\n".join(lines), parse_mode="Markdown", reply_markup=back_home)
        return

    if data == "user:wallet":
        user = user_row or await db.get_user(user_id)
        if not user:
            await _safe_edit(query, _ut(lang, "user_not_found"), reply_markup=back_home)
            return
        debt = int(user.get("join_debt") or 0)
        transactions = await db.get_transactions(user_id, 8)
        lines = [_ut(lang, "wal_bal", bal=user["balance"])]
        if debt > 0:
            lines.append(_ut(lang, "wal_debt", debt=debt))
        lines.extend(["", _ut(lang, "wal_recent")])
        if not transactions:
            lines.append(_ut(lang, "wal_empty"))
        for tx in transactions:
            amount = int(tx["amount"])
            sign = "+" if amount > 0 else ""
            note = _escape_md_inline(str(tx.get("note") or "")[:70])
            lines.append(_ut(lang, "wal_item", kind=tx["kind"], sign=sign, amount=amount, note=note))
        if leave_notice:
            lines = [leave_notice, "", *lines]
        await _safe_edit(query, "\n".join(lines), parse_mode="Markdown", reply_markup=back_home)
        return

    if data == "user:transfer":
        t_min = await db.get_setting("transfer_min", "10")
        t_max = await db.get_setting("transfer_max", "50000")
        t_fee = await db.get_setting("transfer_fee", "5")
        user = user_row or await db.get_user(user_id) or {}
        bal = int(user.get("balance") or 0)
        context.user_data["flow"] = "user_transfer_target"
        context.user_data["flow_data"] = {}
        body = (
            f"{_ut(lang, 'tr_title')}"
            f"{_ut(lang, 'tr_bal', bal=bal)}"
            f"{_ut(lang, 'tr_min', t_min=t_min)}"
            f"{_ut(lang, 'tr_max', t_max=t_max)}"
            f"{_ut(lang, 'tr_fee', t_fee=t_fee)}"
            f"{_ut(lang, 'tr_ask_target')}"
        )
        await _safe_edit(query, body, parse_mode="Markdown", reply_markup=back_home)
        return

    if data == "user:top":
        top_rows = await db.top_participants(5)
        rank_cfg = await db.get_rank_config()
        medals = {"1": "🥇", "2": "🥈", "3": "🥉", "4": "4️⃣", "5": "5️⃣"}
        lines = [_ut(lang, "top_title")]
        for idx in range(1, 6):
            key = str(idx)
            r_pts = rank_cfg[key]["points"]
            r_inv = rank_cfg[key]["invites"]
            if idx <= len(top_rows):
                item = top_rows[idx - 1]
                uname = _escape_md_inline(f"@{item['username']}" if item.get("username") else str(item["user_id"]))
                lines.append(
                    _ut(
                        lang,
                        "top_row_filled",
                        medal=medals[key],
                        idx=idx,
                        uid=item["user_id"],
                        uname=uname,
                        invites=item["invites_count"],
                        pts=r_pts,
                        req_inv=r_inv,
                    )
                )
            else:
                lines.append(
                    _ut(
                        lang,
                        "top_row_empty",
                        medal=medals[key],
                        idx=idx,
                        pts=r_pts,
                        req_inv=r_inv,
                    )
                )
        await _safe_edit(query, "\n".join(lines), parse_mode="Markdown", reply_markup=back_home)
        return

    if data == "user:shop":
        contact = _get_contact_username(context)
        rate = await _get_stars_rate(db)
        body = (
            f"{_ut(lang, 'shop_title')}"
            f"{_ut(lang, 'shop_rate', rate=rate)}"
            f"{_ut(lang, 'shop_b1')}"
            f"{_ut(lang, 'shop_b2')}"
            f"{_ut(lang, 'shop_choose')}"
        )
        rows: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    _ut(lang, "shop_pkg", stars=5, pts=5 * rate),
                    callback_data="user:stars:5",
                ),
                InlineKeyboardButton(
                    _ut(lang, "shop_pkg", stars=10, pts=10 * rate),
                    callback_data="user:stars:10",
                ),
            ],
            [
                InlineKeyboardButton(_ut(lang, "shop_custom"), callback_data="user:stars:custom"),
            ],
            [
                InlineKeyboardButton(
                    _ut(lang, "shop_crypto_btn"),
                    url=f"https://t.me/{contact.lstrip('@')}",
                )
            ],
            [InlineKeyboardButton(_ut(lang, "back_home"), callback_data="user:home")],
        ]
        await _safe_edit(query, body, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("user:stars:"):
        arg = data.split(":", 2)[2]
        if arg == "custom":
            rate = await _get_stars_rate(db)
            context.user_data["flow"] = "user_stars_custom"
            context.user_data["flow_data"] = {}
            body = (
                f"{_ut(lang, 'stars_custom_title')}"
                f"{_ut(lang, 'stars_custom_body', rate=rate, max_stars=_MAX_STARS_AMOUNT)}"
            )
            await _safe_edit(query, body, parse_mode="Markdown", reply_markup=back_home)
            return

        stars_val = is_positive_int(arg, _MAX_STARS_AMOUNT)
        if not stars_val:
            await _safe_edit(query, _ut(lang, "stars_invalid"), reply_markup=back_home)
            return
        await _send_stars_invoice(query, context, db, stars_val, lang=lang)
        return

    if data == "user:daily":
        raw_reward = await db.get_setting("daily_reward", str(_DEFAULT_DAILY_REWARD))
        reward = _parse_daily_reward(raw_reward)
        day = datetime.now(_TIMEZONE).date().isoformat()
        ok, balance = await db.claim_daily(user_id, reward, day)
        user_now = await db.get_user(user_id) or {}
        debt_now = int(user_now.get("join_debt") or 0)

        if ok:
            text = _ut(lang, "daily_claimed", reward=reward, balance=balance)
            if debt_now > 0:
                text += _ut(lang, "daily_debt", debt=debt_now)
        else:
            text = _ut(lang, "daily_already", balance=balance)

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
            f"{_ut(lang, 'ref_title')}"
            f"{_ut(lang, 'ref_link', link=link)}"
            f"{_ut(lang, 'ref_inviter', inv_reward=inviter_reward)}"
            f"{_ut(lang, 'ref_new', new_reward=new_reward)}"
            f"{_ut(lang, 'ref_count', refs=referrals_count)}"
        )
        if leave_notice:
            text = f"{leave_notice}\n\n{text}"
        await _safe_edit(query, text, parse_mode="Markdown", reply_markup=back_home)
        return


async def handle_user_flow_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not update.effective_user or not update.effective_message or not update.effective_message.text:
        return False

    flow = context.user_data.get("flow")
    if flow not in ("user_transfer_target", "user_transfer_amount", "user_stars_custom"):
        return False

    msg = update.effective_message
    text = msg.text.strip()
    uid = update.effective_user.id
    db: Database = context.application.bot_data["db"]
    user_row = await db.get_user(uid)
    lang = _get_user_lang(user_row, update.effective_user, context)

    if flow == "user_stars_custom":
        stars_val = is_positive_int(text, _MAX_STARS_AMOUNT)
        if not stars_val:
            await msg.reply_text(_ut(lang, "stars_bad_input", max_stars=_MAX_STARS_AMOUNT))
            return True

        context.user_data.pop("flow", None)
        context.user_data.pop("flow_data", None)
        rate = await _get_stars_rate(db)
        total_points = stars_val * rate
        payload = f"stars:{uid}:{stars_val}"
        await context.bot.send_invoice(
            chat_id=msg.chat_id,
            title=_ut(lang, "stars_inv_title", pts=total_points, stars=stars_val),
            description=_ut(lang, "stars_inv_desc", pts=total_points, stars=stars_val),
            payload=payload,
            provider_token="",
            currency="XTR",
            prices=[
                LabeledPrice(
                    label=_ut(lang, "stars_inv_label", stars=stars_val, pts=total_points),
                    amount=stars_val,
                )
            ],
        )
        return True

    if flow == "user_transfer_target":
        target_user: dict | None = None
        if text.startswith("@"):
            target_user = await db.get_user_by_username(text)
        else:
            parsed_id = is_positive_int(text, 10_000_000_000)
            if parsed_id:
                target_user = await db.get_user(parsed_id)

        if not target_user:
            await msg.reply_text(_ut(lang, "tr_target_not_found"))
            return True

        if int(target_user["user_id"]) == uid:
            await msg.reply_text(_ut(lang, "tr_self"))
            return True

        context.user_data["flow_data"] = {"receiver_id": int(target_user["user_id"])}
        context.user_data["flow"] = "user_transfer_amount"
        t_min = await db.get_setting("transfer_min", "10")
        t_max = await db.get_setting("transfer_max", "50000")
        t_fee = await db.get_setting("transfer_fee", "5")
        await msg.reply_text(
            _ut(
                lang,
                "tr_ask_amount",
                target_id=target_user["user_id"],
                t_min=t_min,
                t_max=t_max,
                t_fee=t_fee,
            ),
            parse_mode="Markdown",
        )
        return True

    if flow == "user_transfer_amount":
        t_min = max(1, int(await db.get_setting("transfer_min", "10") or "10"))
        t_max = max(t_min, int(await db.get_setting("transfer_max", "50000") or "50000"))
        t_fee = max(0, int(await db.get_setting("transfer_fee", "5") or "5"))

        amount = is_positive_int(text, t_max)
        if not amount or amount < t_min:
            await msg.reply_text(_ut(lang, "tr_bad_amount", t_min=t_min, t_max=t_max), parse_mode="Markdown")
            return True

        flow_data = context.user_data.get("flow_data") or {}
        receiver_id = int(flow_data.get("receiver_id") or 0)
        context.user_data.pop("flow", None)
        context.user_data.pop("flow_data", None)

        if receiver_id <= 0:
            await msg.reply_text(_ut(lang, "tr_expired"))
            return True

        ok, status_msg, new_bal = await db.transfer_points(uid, receiver_id, amount, t_fee)
        if not ok:
            await msg.reply_text(f"❌ {status_msg}")
            return True

        await msg.reply_text(
            _ut(
                lang,
                "tr_done",
                amount=amount,
                receiver_id=receiver_id,
                t_fee=t_fee,
                new_bal=new_bal,
            ),
            parse_mode="Markdown",
        )
        try:
            recv_row = await db.get_user(receiver_id)
            recv_lang = _get_user_lang(recv_row, None, None)
            await context.bot.send_message(
                receiver_id,
                _ut(recv_lang, "tr_incoming", amount=amount, uid=uid),
                parse_mode="Markdown",
            )
        except Exception:
            pass
        return True

    return False
