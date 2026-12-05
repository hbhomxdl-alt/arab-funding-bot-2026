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


def _get_contact_username(context: ContextTypes.DEFAULT_TYPE) -> str:
    raw = str(context.application.bot_data.get("contact_username") or "@Habib75h6rf55").strip()
    if not raw:
        return "@Habib75h6rf55"
    return raw if raw.startswith("@") else f"@{raw}"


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
                msg = "تعذر التحقق من الاشتراك؛ يرجى إبلاغ المدير." if api_error else "يجب الاشتراك في القناة والمجموعة الخاصة بالبوت أولًا."
            return False, msg, await build_membership_keyboard(db)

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
            rows.append([InlineKeyboardButton("✅ تحقق من الاشتراكات", callback_data="membership:check")])
            return False, "🔒 للمتابعة، يرجى الاشتراك في القنوات التالية:", InlineKeyboardMarkup(rows)

    return True, None, None


async def _render_slow_channel_item(
    query,
    db: Database,
    user_id: int,
    index: int,
) -> None:
    items = await db.list_available_campaigns_for_user(user_id, mode="slow", limit=25)
    back_rows = [
        [InlineKeyboardButton("🔄 تحديث", callback_data="campaigns:slow:0")],
        [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
    ]
    if not items:
        await _safe_edit(
            query,
            "لا يتوفر قنوات عد في وقت آخر ⏳",
            reply_markup=InlineKeyboardMarkup(back_rows),
        )
        return

    safe_idx = index % len(items)
    campaign = items[safe_idx]
    next_idx = (safe_idx + 1) % len(items)

    buttons: list[list[InlineKeyboardButton]] = []
    if campaign.get("public_link") and str(campaign["public_link"]).startswith(("https://", "http://")):
        buttons.append([InlineKeyboardButton("📺 افتح القناة/المجموعة", url=campaign["public_link"])])
    buttons.append([
        InlineKeyboardButton("✅ تحقق", callback_data=f"campaigns:verify_slow:{campaign['campaign_id']}:{next_idx}"),
        InlineKeyboardButton("⏭ التالي / تخطي", callback_data=f"campaigns:slow:{next_idx}"),
    ])
    buttons.append([InlineKeyboardButton("🚩 إبلاغ", callback_data=f"campaigns:report:{campaign['campaign_id']}:{next_idx}")])
    buttons.append([InlineKeyboardButton("🔄 تحديث", callback_data=f"campaigns:slow:{safe_idx}")])
    buttons.append([InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")])

    user_row = await db.get_user(user_id) or {}
    bal = int(user_row.get("balance") or 0)

    text = (
        "💫 **تجميع النقاط — الاشتراك البطيء**\n\n"
        f"📺 الجهة: **{campaign['chat_title']}**\n"
        f"✨ المكافأة: **+{campaign['reward_per_member']}** نقطة\n"
        f"📊 التقدم: `{campaign['paid_members']}/{campaign['target_members']}`\n\n"
        "**الخطوات:**\n"
        "1️⃣ افتح الرابط وانضم إلى القناة أو المجموعة.\n"
        "2️⃣ اضغط **تحقق** لاستلام النقاط أو **التالي / تخطي** للانتقال.\n\n"
        f"💎 رصيدك: `{bal}` نقطة"
    )
    await _safe_edit(query, text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(buttons))


async def _render_turbo_view(query, db: Database, user_id: int) -> None:
    items = await db.list_available_campaigns_for_user(user_id, mode="slow", limit=10)
    back_rows = [
        [InlineKeyboardButton("🔄 تحديث", callback_data="campaigns:turbo")],
        [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
    ]
    if not items:
        await _safe_edit(
            query,
            "لا يتوفر قنوات عد في وقت آخر ⏳",
            reply_markup=InlineKeyboardMarkup(back_rows),
        )
        return

    total_reward = sum(int(c["reward_per_member"] or 0) for c in items)
    user_row = await db.get_user(user_id) or {}
    bal = int(user_row.get("balance") or 0)

    rows: list[list[InlineKeyboardButton]] = []
    for c in items:
        if c.get("public_link") and str(c["public_link"]).startswith(("https://", "http://")):
            rows.append([InlineKeyboardButton(f"⚡ {str(c['chat_title'])[:26]} (+{c['reward_per_member']})", url=c["public_link"])])

    rows.append([InlineKeyboardButton("✅ تحقق من الاشتراكات", callback_data="campaigns:verify_turbo")])
    rows.append([InlineKeyboardButton("🔄 تحديث", callback_data="campaigns:turbo")])
    rows.append([InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")])

    text = (
        "⚡ **الاشتراك السريع (تيربو)**\n\n"
        f"📺 القنوات: `{len(items)}`\n"
        f"✨ المكافأة الإجمالية: `+{total_reward}` نقطة\n\n"
        "**الخطوات:**\n"
        "1️⃣ اشترك في القنوات والمجموعات أدناه.\n"
        "2️⃣ اضغط **تحقق من الاشتراكات** لصرف المكافآت دفعة واحدة.\n\n"
        f"💎 رصيدك: `{bal}` نقطة"
    )
    await _safe_edit(query, text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))


async def campaign_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await _safe_answer(query)
    if not query or not query.from_user:
        return

    user_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""
    admin_id = _get_admin_id(context)
    contact = _get_contact_username(context)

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

    if data == "campaigns:earn_hub":
        user_row = await db.get_user(user_id) or {}
        bal = int(user_row.get("balance") or 0)
        slow_rew = await db.get_setting("slow_join_reward", "20")
        ref_rew = await db.get_setting("referral_inviter_reward", "10")
        text = (
            f"💎 **رصيدك:** `{bal}` نقطة\n\n"
            "اختر طريقة تجميع النقاط 👇\n\n"
            f"📺 **قنوات** — اشتراك بطيء (`+{slow_rew}` نقطة لكل جهة)\n"
            "⚡ **تيربو** — اشتراك سريع حتى 10 قنوات/مجموعات دفعة واحدة\n"
            f"👥 **دعوة أصدقاء** — `+{ref_rew}` نقطة لكل صديق مفعّل"
        )
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("📺 قنوات", callback_data="campaigns:slow:0"),
                InlineKeyboardButton("⚡ تيربو", callback_data="campaigns:turbo"),
            ],
            [
                InlineKeyboardButton("👥 دعوة أصدقاء", callback_data="user:referral"),
            ],
            [
                InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home"),
            ],
        ])
        await _safe_edit(query, text, parse_mode="Markdown", reply_markup=markup)
        return

    if data.startswith("campaigns:slow:"):
        try:
            idx = int(data.rsplit(":", 1)[1])
        except ValueError:
            idx = 0
        await _render_slow_channel_item(query, db, user_id, idx)
        return

    if data == "campaigns:turbo":
        await _render_turbo_view(query, db, user_id)
        return

    if data.startswith("campaigns:report:"):
        parts = data.split(":")
        next_idx = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        await _safe_answer(query)
        await _render_slow_channel_item(query, db, user_id, next_idx)
        return

    if data.startswith("campaigns:verify_slow:"):
        parts = data.split(":")
        if len(parts) < 4:
            return
        campaign_id = int(parts[2])
        next_idx = int(parts[3]) if parts[3].isdigit() else 0

        campaign = await db.get_campaign(campaign_id)
        if not campaign or campaign["status"] != "active":
            await _safe_edit(
                query,
                "هذا التمويل لم يعد متاحًا.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")]]),
            )
            return

        if int(campaign["owner_id"]) == user_id:
            await _safe_edit(query, "لا يمكنك تنفيذ تمويلك بنفسك.")
            return

        is_m = await user_is_member(context, campaign["chat_id"], user_id)
        if is_m is not True:
            buttons = [
                [InlineKeyboardButton("📺 افتح القناة/المجموعة", url=campaign["public_link"])],
                [
                    InlineKeyboardButton("✅ تحقق", callback_data=f"campaigns:verify_slow:{campaign_id}:{next_idx}"),
                    InlineKeyboardButton("⏭ التالي / تخطي", callback_data=f"campaigns:slow:{next_idx}"),
                ],
                [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
            ]
            await _safe_edit(
                query,
                "لم يتم رصد اشتراكك بعد. انضم إلى القناة/المجموعة أولًا ثم اضغط تحقق أو التالي.",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return

        created = await db.create_claim(campaign_id, user_id)
        if not created:
            await _safe_edit(
                query,
                "تم تسجيل هذه المهمة مسبقًا أو اكتمل عدد الأعضاء المطلوب.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("⏭ التالي", callback_data=f"campaigns:slow:{next_idx}")],
                    [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
                ]),
            )
            return

        await _safe_edit(
            query,
            "✅ تم تأكيد اشتراكك وتسجيل مشاركتك بنجاح.\n"
            "ستُصرف المكافأة بعد 24 ساعة مع التحقق من بقائك مشتركًا (وفي حال المغادرة قبل 24 ساعة تُخصم نقاط الانضمام فقط).",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⏭ القناة التالية", callback_data=f"campaigns:slow:{next_idx}")],
                [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
            ]),
        )
        return

    if data == "campaigns:verify_turbo":
        items = await db.list_available_campaigns_for_user(user_id, mode="slow", limit=10)
        claimed_count = 0
        for c in items:
            if int(c["owner_id"]) == user_id:
                continue
            is_m = await user_is_member(context, c["chat_id"], user_id)
            if is_m is True:
                if await db.create_claim(int(c["campaign_id"]), user_id):
                    claimed_count += 1

        msg_txt = (
            f"✅ تم تسجيل اشتراكك في **{claimed_count}** قناة/مجموعة ضمن التيربو.\n"
            "تُراجع المكافآت خلال 24 ساعة وتُصرف تلقائيًا عند البقاء مشتركًا."
            if claimed_count > 0
            else "لم يتم رصد اشتراك جديد في قنوات التيربو. انضم إلى القنوات أولًا ثم أعد التحقق."
        )
        await _safe_edit(
            query,
            msg_txt,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⚡ تحديث التيربو", callback_data="campaigns:turbo")],
                [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
            ]),
        )
        return

    if data == "campaigns:create":
        forced_pts = await db.get_setting("forced_join_reward", "30")
        slow_pts = await db.get_setting("slow_join_reward", "20")
        user_row = await db.get_user(user_id) or {}
        bal = int(user_row.get("balance") or 0)

        text = (
            "🚀 **تمويل قناتك أو مجموعتك**\n\n"
            f"💎 رصيدك الحالي: `{bal}` نقطة\n"
            f"🔒 نقاط العضو في الاشتراك الإجباري: `{forced_pts}` نقطة\n"
            f"📺 نقاط العضو في الاشتراك البطيء: `{slow_pts}` نقطة\n\n"
            "اختر نوع التمويل المطلوب:"
        )
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"🔒 اشتراك إجباري ({forced_pts} نقطة/عضو)", callback_data="campaigns:pick_mode:forced")],
            [InlineKeyboardButton(f"📺 اشتراك بطيء ({slow_pts} نقطة/عضو)", callback_data="campaigns:pick_mode:slow")],
            [InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")],
        ])
        await _safe_edit(query, text, parse_mode="Markdown", reply_markup=markup)
        return

    if data.startswith("campaigns:pick_mode:"):
        mode = data.rsplit(":", 1)[1]
        if mode not in ("forced", "slow"):
            mode = "slow"
        fixed_reward = int(
            await db.get_setting("forced_join_reward" if mode == "forced" else "slow_join_reward", "30" if mode == "forced" else "20")
        )
        context.user_data["flow"] = "campaign_chat"
        context.user_data["flow_data"] = {"mode": mode, "fixed_reward": fixed_reward}
        mode_ar = "الاشتراك الإجباري" if mode == "forced" else "الاشتراك البطيء"

        await _safe_edit(
            query,
            f"➕ **إنشاء تمويل ({mode_ar})**\n\n"
            f"💎 نقاط كل عضو المحددة: `{fixed_reward}` نقطة\n"
            "أرسل معرف القناة أو المجموعة العامة بهذا الشكل: `@username`\n\n"
            "يجب أن يكون البوت مشرفًا فيها، واكتب /cancel للإلغاء.",
            parse_mode="Markdown",
        )
        return

    if data == "campaigns:my":
        my_list = await db.list_user_campaigns(user_id, limit=10)
        if not my_list:
            await _safe_edit(
                query,
                "📋 ليس لديك حملات تمويل حتى الآن.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")]]),
            )
            return

        lines = ["📋 **تمويلاتي**\n"]
        for c in my_list:
            m_txt = "إجباري" if c.get("campaign_mode") == "forced" else "بطيء"
            lines.append(
                f"• **#{c['campaign_id']}** ({c['chat_title']}) — {m_txt}\n"
                f"  الحالة: `{c['status']}` | الأعضاء: `{c['paid_members']}/{c['target_members']}` | المتبقي: `{c['funded_remaining']}` نقطة"
            )
        await _safe_edit(
            query,
            "\n".join(lines),
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 العودة إلى القائمة الرئيسية", callback_data="user:home")]]),
        )
        return


async def auto_schedule_on_activation(db: Database, campaign_id: int, new_status: str) -> None:
    """جدولة تلقائية مطابقة لعدد الأعضاء المطلوب فقط عند تفعيل الحملة."""
    if new_status != "active":
        return
    sched_fn = getattr(db, "schedule_campaign_workers", None)
    if callable(sched_fn):
        try:
            scheduled, target = await sched_fn(campaign_id)
            logger.info("Auto-scheduled workers for campaign #%s: %s/%s", campaign_id, scheduled, target)
        except Exception:
            logger.exception("Failed auto-scheduling workers for campaign #%s", campaign_id)


async def handle_campaign_creation_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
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
    contact = _get_contact_username(context)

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
            await msg.reply_text("يلزم أن تكون القناة أو المجموعة عامة ولها @username.")
            return True

        if not await bot_is_admin_in_chat(context, chat.id):
            await msg.reply_text(
                "أضف البوت مشرفًا في القناة/المجموعة أولًا حتى يتمكن من التحقق من العضوية، ثم أعد إرسال المعرف."
            )
            return True

        flow_data = context.user_data.get("flow_data") or {}
        flow_data.update({
            "chat_id": str(chat.id),
            "chat_title": chat.title or text,
            "public_link": f"https://t.me/{chat.username}",
        })
        context.user_data["flow_data"] = flow_data
        context.user_data["flow"] = "campaign_target"
        await msg.reply_text("كم عدد الأعضاء المطلوب تمويلهم؟ أرسل رقمًا صحيحًا من 1 إلى 100000.")
        return True

    if flow == "campaign_target":
        target = is_positive_int(text, 100000)
        if not target:
            await msg.reply_text("أرسل عددًا صحيحًا موجبًا لا يتجاوز 100000.")
            return True

        flow_data = context.user_data.get("flow_data") or {}
        mode = str(flow_data.get("mode") or "slow")
        reward = int(flow_data.get("fixed_reward") or 0)
        if reward <= 0:
            reward = int(
                await db.get_setting("forced_join_reward" if mode == "forced" else "slow_join_reward", "30" if mode == "forced" else "20")
            )

        if not all(k in flow_data for k in ("chat_id", "chat_title", "public_link")):
            _clear_campaign_flow(context)
            await msg.reply_text("انتهت بيانات التمويل، ابدأ من جديد.")
            return True

        budget = target * reward
        if budget > _MAX_CAMPAIGN_BUDGET:
            await msg.reply_text("ميزانية التمويل كبيرة جدًا. خفّض عدد الأعضاء المطلوبين.")
            return True

        ok, campaign_id, balance = await db.create_campaign(
            uid,
            flow_data["chat_id"],
            flow_data["chat_title"],
            flow_data["public_link"],
            target,
            reward,
            campaign_mode=mode,
        )
        _clear_campaign_flow(context)

        if not ok:
            shortage = max(1, budget - balance)
            await msg.reply_text(
                f"❌ **نقاطك غير كافية**\n\n"
                f"• التكلفة المطلوبة لـ `{target}` عضو × `{reward}` نقطة = `{budget}` نقطة بالضبط.\n"
                f"• رصيدك الحالي: `{balance}` نقطة (ينقصك `{shortage}` نقطة).\n\n"
                "⭐ يمكنك **شحن النقاط عبر النجوم أو العملات الرقمية** للتمويل، أو التواصل للشحن مع مالك البوت "
                f"{contact} أو المطور الموضح في البوت.",
                parse_mode="Markdown",
            )
            return True

        await msg.reply_text(
            f"✅ تم تسجيل التمويل رقم `#{campaign_id}` بنجاح.\n\n"
            f"• عدد الأعضاء المطلوب: `{target}`\n"
            f"• نقاط كل عضو: `{reward}`\n"
            f"• التكلفة المحجوزة: `{budget}` نقطة\n"
            f"• رصيدك المتبقي: `{balance}` نقطة\n\n"
            "التمويل الآن قيد مراجعة الإدارة وسيُفعّل بعد الاعتماد.",
            parse_mode="Markdown",
        )
        return True

    return False
