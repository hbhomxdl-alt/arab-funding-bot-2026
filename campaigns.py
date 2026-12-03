from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from database import Database
from membership import build_membership_keyboard, check_user_memberships
from security import is_positive_int

logger = logging.getLogger(__name__)

_CAMPAIGN_FLOWS = {"campaign_chat", "campaign_target", "campaign_reward"}
_ALLOWED_CHAT_TYPES = ("channel", "group", "supergroup")
_ACTIVE_MEMBER_STATUSES = {"member", "administrator", "creator"}
_MAX_CAMPAIGN_BUDGET = 1_000_000
_HOLD_HOURS = 24


def _get_admin_id(context: ContextTypes.DEFAULT_TYPE) -> int | None:
    admin_id = context.application.bot_data.get("admin_id")
    try:
        return int(admin_id) if admin_id is not None else None
    except (TypeError, ValueError):
        return None


def _clear_campaign_flow(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("flow", None)
    context.user_data.pop("flow_data", None)


async def bot_is_admin_in_chat(context: ContextTypes.DEFAULT_TYPE, chat_id: int | str) -> bool:
    try:
        me = await context.bot.get_me()
        member = await context.bot.get_chat_member(chat_id=chat_id, user_id=me.id)
        return getattr(member, "status", None) in ("administrator", "creator")
    except TelegramError as exc:
        logger.warning("Failed to check bot admin status in %s: %s", chat_id, exc)
        return False


async def user_is_member(context: ContextTypes.DEFAULT_TYPE, chat_id: int | str, user_id: int) -> bool | None:
    try:
        member = await context.bot.get_chat_member(chat_id=chat_id, user_id=user_id)
        status = getattr(member, "status", None)
        if status in _ACTIVE_MEMBER_STATUSES:
            return True
        if status == "restricted":
            return bool(getattr(member, "is_member", False))
        return False
    except TelegramError as exc:
        logger.warning("Failed to check user %s membership in %s: %s", user_id, chat_id, exc)
        return None


async def _clawback_if_left_within_24h(
    db: Database,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    claim: dict,
) -> int:
    """If user left a paid campaign within 24h of payout, claw back only those joined points."""
    verified_raw = claim.get("verified_at")
    if not verified_raw:
        return 0
    try:
        verified_dt = datetime.fromisoformat(str(verified_raw))
        if verified_dt.tzinfo is None:
            verified_dt = verified_dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return 0

    if datetime.now(timezone.utc) - verified_dt > timedelta(hours=_HOLD_HOURS):
        return 0

    member_status = await user_is_member(context, claim["chat_id"], user_id)
    if member_status is not False:
        return 0

    clawback_fn = getattr(db, "clawback_join_reward", None)
    if not callable(clawback_fn):
        return 0

    amount = int(claim.get("reward_per_member") or 0)
    if amount <= 0:
        return 0

    deducted = await clawback_fn(
        claim_id=int(claim["claim_id"]),
        campaign_id=int(claim["campaign_id"]),
        user_id=user_id,
        amount=amount,
    )
    return int(deducted or 0)


async def process_due_claims(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Review pending claims after 24h and enforce 24h retention on recently paid claims."""
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        return

    cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=_HOLD_HOURS)).isoformat(timespec="seconds")
    try:
        due_claims = await db.get_due_claims(cutoff_iso)
    except Exception:
        logger.exception("Failed to fetch due campaign claims")
        return

    for claim in due_claims or []:
        try:
            claim_id = int(claim["claim_id"])
            campaign_id = int(claim["campaign_id"])
            user_id = int(claim["user_id"])
            reward = int(claim["reward_per_member"])
            chat_id = claim["chat_id"]

            member_status = await user_is_member(context, chat_id, user_id)
            if member_status is None:
                continue

            if member_status:
                await db.pay_claim(claim_id, campaign_id, user_id, reward)
            else:
                await db.reject_claim(claim_id)
        except Exception:
            logger.exception("Failed processing due claim %s", claim.get("claim_id"))

    list_recent_paid = getattr(db, "get_recent_paid_claims", None)
    if callable(list_recent_paid):
        try:
            recent_paid = await list_recent_paid(cutoff_iso)
            for claim in recent_paid or []:
                await _clawback_if_left_within_24h(db, context, int(claim["user_id"]), claim)
        except Exception:
            logger.exception("Failed checking 24h retention on recently paid claims")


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
        logger.warning("Failed to edit campaign message: %s", exc)


async def _check_access(
    user_id: int,
    admin_id: int | None,
    db: Database,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    maintenance_for_memberships: bool = False,
) -> tuple[bool, str | None, InlineKeyboardMarkup | None]:
    if await db.is_banned(user_id):
        return False, "🚫 حسابك موقوف عن استخدام البوت.", None

    if admin_id is None or user_id != admin_id:
        if (await db.get_setting("maintenance", "0")) == "1":
            return False, "🛠 البوت في وضع الصيانة حاليًا.", None

        ok, _, api_error = await check_user_memberships(user_id, context, db)
        if not ok:
            if maintenance_for_memberships:
                msg = "يجب استكمال الاشتراك الإجباري قبل متابعة إنشاء التمويل."
                if api_error:
                    msg += " تعذر التحقق من إحدى الجهات؛ يرجى إبلاغ المدير."
            else:
                msg = "تعذر التحقق من الاشتراك؛ يرجى إبلاغ المدير." if api_error else "يجب استكمال الاشتراك أولًا."
            return False, msg, await build_membership_keyboard(db)

    return True, None, None


async def campaign_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await _safe_answer(query)
    if not query or not query.from_user:
        return

    user_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""
    admin_id = _get_admin_id(context)

    allowed, denial_msg, denial_markup = await _check_access(user_id, admin_id, db, context)
    if not allowed:
        await _safe_edit(query, denial_msg or "تعذر متابعة الطلب.", reply_markup=denial_markup)
        return

    list_recent_paid = getattr(db, "get_recent_paid_claims", None)
    if callable(list_recent_paid):
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=_HOLD_HOURS)).isoformat(timespec="seconds")
        recent_paid = await list_recent_paid(cutoff_iso, user_id=user_id)
        for claim in recent_paid or []:
            await _clawback_if_left_within_24h(db, context, user_id, claim)

    if data == "campaigns:list":
        campaigns = await db.list_campaigns("active", 15)
        rows: list[list[InlineKeyboardButton]] = []
        for campaign in campaigns:
            if int(campaign["owner_id"]) == user_id:
                continue
            if int(campaign["paid_members"]) >= int(campaign["target_members"]):
                continue
            progress = f"{campaign['paid_members']}/{campaign['target_members']}"
            title = (campaign["chat_title"] or "بدون عنوان")[:22]
            rows.append([
                InlineKeyboardButton(
                    f"{title} · {campaign['reward_per_member']} نقطة · {progress}",
                    callback_data=f"campaigns:claim:{campaign['campaign_id']}",
                )
            ])

        if not rows:
            await _safe_edit(
                query,
                "لا توجد طلبات تمويل متاحة حاليًا.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")]]),
            )
            return

        rows.append([InlineKeyboardButton("⬅️ القائمة", callback_data="user:home")])
        await _safe_edit(
            query,
            "📣 التمويل المتاح\nاختر قناة أو مجموعة لفتح رابطها وطلب تنفيذ المهمة:",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data == "campaigns:create":
        context.user_data["flow"] = "campaign_chat"
        context.user_data["flow_data"] = {}
        await _safe_edit(
            query,
            "➕ **إنشاء تمويل جديد**\n\n"
            "أرسل معرف القناة أو المجموعة العامة بهذا الشكل: `@username`\n\n"
            "يجب أن يكون البوت مشرفًا في القناة/المجموعة حتى يستطيع التحقق من العضوية.\n"
            "اكتب /cancel للإلغاء.",
            parse_mode="Markdown",
        )
        return

    if data.startswith("campaigns:claim:"):
        try:
            campaign_id = int(data.rsplit(":", 1)[1])
        except ValueError:
            await _safe_edit(query, "معرف التمويل غير صحيح.")
            return

        campaign = await db.get_campaign(campaign_id)
        if not campaign or campaign["status"] != "active":
            await _safe_edit(query, "هذا التمويل لم يعد متاحًا.")
            return

        if int(campaign["owner_id"]) == user_id:
            await _safe_edit(query, "لا يمكنك تنفيذ تمويلك بنفسك.")
            return

        buttons: list[list[InlineKeyboardButton]] = []
        if campaign.get("public_link") and str(campaign["public_link"]).startswith(("https://", "http://")):
            buttons.append([InlineKeyboardButton("فتح القناة/المجموعة", url=campaign["public_link"])])
        buttons.append([InlineKeyboardButton("تحقّق من انضمامي ✅", callback_data=f"campaigns:verify:{campaign_id}")])
        buttons.append([InlineKeyboardButton("⬅️ التمويل", callback_data="campaigns:list")])

        await _safe_edit(
            query,
            f"📣 {campaign['chat_title']}\n\n"
            f"المكافأة: {campaign['reward_per_member']} نقطة\n"
            f"التقدم: {campaign['paid_members']}/{campaign['target_members']}\n\n"
            "1. افتح القناة أو المجموعة وانضم إليها.\n"
            "2. ارجع واضغط زر (تحقّق من انضمامي).\n"
            "3. تبقى المكافأة معلّقة 24 ساعة ثم يُعاد التحقق من عضويتك، وفي حال المغادرة قبل 24 ساعة تُخصم نقاط الانضمام فقط.",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return

    if data.startswith("campaigns:verify:"):
        try:
            campaign_id = int(data.rsplit(":", 1)[1])
        except ValueError:
            await _safe_edit(query, "معرف التمويل غير صحيح.")
            return

        campaign = await db.get_campaign(campaign_id)
        if not campaign or campaign["status"] != "active":
            await _safe_edit(query, "التمويل غير متاح الآن.")
            return

        if int(campaign["owner_id"]) == user_id:
            await _safe_edit(query, "لا يمكنك تنفيذ تمويلك بنفسك.")
            return

        limiter = context.application.bot_data.get("rate_limiter")
        if limiter is not None and not limiter.allow(user_id):
            await _safe_edit(query, "طلباتك سريعة جدًا. انتظر قليلًا ثم حاول مرة أخرى.")
            return

        member_status = await user_is_member(context, campaign["chat_id"], user_id)
        if member_status is None:
            await _safe_edit(query, "تعذر التحقق الآن. حاول لاحقًا.")
            return

        if not member_status:
            await _safe_edit(query, "لم نعثر على عضويتك. انضم أولًا ثم أعد المحاولة.")
            return

        created = await db.create_claim(campaign_id, user_id)
        back_markup = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ التمويل", callback_data="campaigns:list")]])
        if created:
            await _safe_edit(
                query,
                "✅ تم تسجيل مشاركتك بنجاح.\n\n"
                "مكافأتك الآن معلّقة لمدة 24 ساعة. سيعيد البوت التحقق تلقائيًا، ثم يضيف النقاط إلى رصيدك عند نجاح التحقق.",
                reply_markup=back_markup,
            )
        else:
            await _safe_edit(
                query,
                "تم تسجيل مطالبتك سابقًا، أو أن التمويل لم يعد متاحًا. لا يمكن تسجيل المطالبة أكثر من مرة لكل مستخدم.",
                reply_markup=back_markup,
            )


async def handle_campaign_creation_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Consume a text message when the user is in the campaign-creation flow."""
    if not update.effective_user or not update.effective_message:
        return False

    flow = context.user_data.get("flow")
    if flow not in _CAMPAIGN_FLOWS:
        return False

    msg = update.effective_message
    if not msg.text:
        await msg.reply_text("أرسل نصًا صالحًا أو اكتب /cancel للإلغاء.")
        return True

    uid = update.effective_user.id
    db: Database = context.application.bot_data["db"]
    admin_id = _get_admin_id(context)

    allowed, denial_msg, denial_markup = await _check_access(
        uid, admin_id, db, context, maintenance_for_memberships=True
    )
    if not allowed:
        _clear_campaign_flow(context)
        await msg.reply_text(denial_msg or "تعذر متابعة إنشاء التمويل.", reply_markup=denial_markup)
        return True

    text = msg.text.strip()

    if flow == "campaign_chat":
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", text):
            await msg.reply_text("صيغة غير صحيحة. أرسل معرفًا عامًا مثل @mychannel.")
            return True

        try:
            chat = await context.bot.get_chat(text)
        except Exception:
            await msg.reply_text("لم أتمكن من العثور على القناة/المجموعة. تأكد من المعرف وأنها عامة.")
            return True

        if chat.type not in _ALLOWED_CHAT_TYPES:
            await msg.reply_text("هذا المعرف ليس قناة أو مجموعة.")
            return True

        if not getattr(chat, "username", None):
            await msg.reply_text("النسخة الأولى تدعم القنوات والمجموعات العامة ذات @username فقط.")
            return True

        if not await bot_is_admin_in_chat(context, chat.id):
            await msg.reply_text(
                "يجب إضافة البوت مشرفًا في القناة/المجموعة أولًا، دون منحه صلاحيات نشر أو حذف غير لازمة. ثم أعد إرسال المعرف."
            )
            return True

        context.user_data["flow_data"] = {
            "chat_id": str(chat.id),
            "chat_title": chat.title or text,
            "public_link": f"https://t.me/{chat.username}",
        }
        context.user_data["flow"] = "campaign_target"
        await msg.reply_text("كم عدد الأعضاء المطلوبين؟ أرسل رقمًا من 1 إلى 100000.")
        return True

    if flow == "campaign_target":
        target = is_positive_int(text, 100000)
        if not target:
            await msg.reply_text("أرسل عددًا صحيحًا موجبًا لا يتجاوز 100000.")
            return True

        flow_data = context.user_data.setdefault("flow_data", {})
        flow_data["target"] = target
        context.user_data["flow"] = "campaign_reward"
        default_reward = await db.get_setting("default_campaign_reward", "20")
        await msg.reply_text(
            f"كم نقطة مكافأة لكل عضو؟ (القيمة الافتراضية المحددة: {default_reward})\n"
            "أرسل رقمًا من 1 إلى 1000."
        )
        return True

    if flow == "campaign_reward":
        reward = is_positive_int(text, 1000)
        if not reward:
            await msg.reply_text("أرسل عددًا صحيحًا موجبًا لا يتجاوز 1000.")
            return True

        data = context.user_data.get("flow_data") or {}
        if not all(k in data for k in ("chat_id", "chat_title", "public_link", "target")):
            _clear_campaign_flow(context)
            await msg.reply_text("انتهت بيانات التمويل، ابدأ إنشاء التمويل من جديد.")
            return True

        target = int(data["target"])
        budget = target * reward
        if budget > _MAX_CAMPAIGN_BUDGET:
            await msg.reply_text("ميزانية التمويل كبيرة جدًا. خفّض العدد أو المكافأة.")
            return True

        ok, campaign_id, balance = await db.create_campaign(
            uid,
            data["chat_id"],
            data["chat_title"],
            data["public_link"],
            target,
            reward,
        )
        _clear_campaign_flow(context)

        if not ok:
            await msg.reply_text(
                f"رصيدك غير كافٍ. الميزانية المطلوبة {budget} نقطة، ورصيدك المتاح {balance} نقطة."
            )
            return True

        await msg.reply_text(
            f"✅ تم تسجيل التمويل رقم #{campaign_id}.\n\n"
            f"الميزانية المحجوزة: {budget} نقطة.\n"
            f"الرصيد المتبقي: {balance} نقطة.\n\n"
            f"التمويل الآن قيد مراجعة المدير ولن يظهر للمستخدمين حتى اعتماده."
        )
        return True

    return False
