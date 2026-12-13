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

SUPPORTED_LANGUAGES = (
    "ar",
    "en",
    "es",
    "fr",
    "ru",
    "tr",
    "id",
    "pt",
    "fa",
    "de",
    "zh",
    "ko",
    "ja",
)

TRANSLATIONS: dict[str, dict[str, str]] = {
    "ar": {
        "banned": "🚫 حسابك موقوف عن استخدام البوت.",
        "maintenance": "🛠 البوت في وضع الصيانة حاليًا.",
        "membership_create_req": "يجب استكمال الاشتراك الإجباري قبل متابعة إنشاء التمويل.",
        "membership_api_err_create": " تعذر التحقق من إحدى الجهات؛ يرجى إبلاغ المدير.",
        "membership_api_err": "تعذر التحقق من الاشتراك؛ يرجى إبلاغ المدير.",
        "membership_req": "يجب الاشتراك في القناة والمجموعة الخاصة بالبوت أولًا.",
        "forced_channels": "🔒 للمتابعة، يرجى الاشتراك في القنوات التالية:",
        "check_subs_btn": "✅ تحقق من الاشتراكات",
        "unable_continue": "تعذر متابعة الطلب.",
        "unable_create": "تعذر متابعة إنشاء التمويل.",
        "refresh_btn": "🔄 تحديث",
        "home_btn": "🏠 العودة إلى القائمة الرئيسية",
        "no_channels": "لا تتوفر قنوات متاحة حاليًا، جرّب لاحقًا ⏳",
        "open_chat_btn": "📺 افتح القناة/المجموعة",
        "verify_btn": "✅ تحقق",
        "next_skip_btn": "⏭ التالي / تخطي",
        "report_btn": "🚩 إبلاغ",
        "slow_title": "💫 **تجميع النقاط — الاشتراك البطيء**\n\n",
        "entity_label": "📺 الجهة: **{title}**\n",
        "reward_label": "✨ المكافأة: **+{reward}** نقطة\n",
        "progress_label": "📊 التقدم: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**الخطوات:**\n"
            "1️⃣ افتح الرابط وانضم إلى القناة أو المجموعة.\n"
            "2️⃣ اضغط **تحقق** لاستلام النقاط أو **التالي / تخطي** للانتقال.\n\n"
        ),
        "balance_line": "💎 رصيدك: `{bal}` نقطة",
        "turbo_title": "⚡ **الاشتراك السريع (تيربو)**\n\n",
        "turbo_channels": "📺 القنوات: `{count}`\n",
        "turbo_total_reward": "✨ المكافأة الإجمالية: `+{total}` نقطة\n\n",
        "turbo_steps": (
            "**الخطوات:**\n"
            "1️⃣ اشترك في القنوات والمجموعات أدناه.\n"
            "2️⃣ اضغط **تحقق من الاشتراكات** لصرف المكافآت دفعة واحدة.\n\n"
        ),
        "earn_hub_body": (
            "💎 **رصيدك:** `{bal}` نقطة\n\n"
            "اختر طريقة تجميع النقاط 👇\n\n"
            "📺 **قنوات** — اشتراك بطيء (`+{slow_rew}` نقطة لكل جهة)\n"
            "⚡ **تيربو** — اشتراك سريع حتى 10 قنوات/مجموعات دفعة واحدة\n"
            "👥 **دعوة أصدقاء** — `+{ref_rew}` نقطة لكل صديق مفعّل"
        ),
        "earn_channels_btn": "📺 قنوات",
        "earn_turbo_btn": "⚡ تيربو",
        "earn_invite_btn": "👥 دعوة أصدقاء",
        "campaign_unavailable": "هذا التمويل لم يعد متاحًا.",
        "self_campaign_err": "لا يمكنك تنفيذ تمويلك بنفسك.",
        "not_joined_yet": "لم يتم رصد اشتراكك بعد. انضم إلى القناة/المجموعة أولًا ثم اضغط تحقق أو التالي.",
        "claim_already_or_full": "تم تسجيل هذه المهمة مسبقًا أو اكتمل عدد الأعضاء المطلوب.",
        "next_btn": "⏭ التالي",
        "claim_recorded": (
            "✅ تم تأكيد اشتراكك وتسجيل مشاركتك بنجاح.\n"
            "ستُصرف المكافأة بعد 24 ساعة مع التحقق من بقائك مشتركًا (وفي حال المغادرة قبل 24 ساعة تُخصم نقاط الانضمام فقط)."
        ),
        "next_channel_btn": "⏭ القناة التالية",
        "turbo_claimed_ok": (
            "✅ تم تسجيل اشتراكك في **{count}** قناة/مجموعة ضمن التيربو.\n"
            "تُراجع المكافآت خلال 24 ساعة وتُصرف تلقائيًا عند البقاء مشتركًا."
        ),
        "turbo_none_found": "لم يتم رصد اشتراك جديد في قنوات التيربو. انضم إلى القنوات أولًا ثم أعد التحقق.",
        "turbo_refresh_btn": "⚡ تحديث التيربو",
        "create_title": (
            "🚀 **تمويل قناتك أو مجموعتك**\n\n"
            "💎 رصيدك الحالي: `{bal}` نقطة\n"
            "🔒 نقاط العضو في الاشتراك الإجباري: `{forced_pts}` نقطة\n"
            "📺 نقاط العضو في الاشتراك البطيء: `{slow_pts}` نقطة\n\n"
            "اختر نوع التمويل المطلوب:"
        ),
        "mode_forced_btn": "🔒 اشتراك إجباري ({pts} نقطة/عضو)",
        "mode_slow_btn": "📺 اشتراك بطيء ({pts} نقطة/عضو)",
        "mode_forced_ar": "الاشتراك الإجباري",
        "mode_slow_ar": "الاشتراك البطيء",
        "ask_chat_username": (
            "➕ **إنشاء تمويل ({mode_label})**\n\n"
            "💎 نقاط كل عضو المحددة: `{reward}` نقطة\n"
            "أرسل معرف القناة أو المجموعة العامة بهذا الشكل: `@username`\n\n"
            "يجب أن يكون البوت مشرفًا فيها، واكتب /cancel للإلغاء."
        ),
        "no_campaigns_yet": "📋 ليس لديك حملات تمويل حتى الآن.",
        "my_campaigns_header": "📋 **تمويلاتي**\n",
        "mode_short_forced": "إجباري",
        "mode_short_slow": "بطيء",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  الحالة: `{status}` | الأعضاء: `{paid}/{target}` | المتبقي: `{rem}` نقطة"
        ),
        "send_valid_text": "أرسل نصًا صالحًا أو اكتب /cancel للإلغاء.",
        "invalid_username_fmt": "صيغة غير صحيحة. أرسل معرفًا عامًا مثل @mychannel.",
        "chat_not_found": "لم أتمكن من العثور على القناة/المجموعة. تأكد من المعرف وأنها عامة.",
        "not_channel_or_group": "هذا المعرف ليس قناة أو مجموعة.",
        "must_be_public": "يلزم أن تكون القناة أو المجموعة عامة ولها @username.",
        "bot_must_be_admin": "أضف البوت مشرفًا في القناة/المجموعة أولًا حتى يتمكن من التحقق من العضوية، ثم أعد إرسال المعرف.",
        "ask_target_count": "كم عدد الأعضاء المطلوب تمويلهم؟ أرسل رقمًا صحيحًا من 1 إلى 100000.",
        "invalid_target_num": "أرسل عددًا صحيحًا موجبًا لا يتجاوز 100000.",
        "flow_expired": "انتهت بيانات التمويل، ابدأ من جديد.",
        "budget_too_high": "ميزانية التمويل كبيرة جدًا. خفّض عدد الأعضاء المطلوبين.",
        "insufficient_balance": (
            "❌ **نقاطك غير كافية**\n\n"
            "• التكلفة المطلوبة لـ `{target}` عضو × `{reward}` نقطة = `{budget}` نقطة بالضبط.\n"
            "• رصيدك الحالي: `{balance}` نقطة (ينقصك `{shortage}` نقطة).\n\n"
            "⭐ يمكنك **شحن النقاط عبر النجوم أو العملات الرقمية** للتمويل، أو التواصل للشحن مع مالك البوت "
            "{contact} أو المطور الموضح في البوت."
        ),
        "campaign_created": (
            "✅ تم تسجيل التمويل رقم `#{cid}` بنجاح.\n\n"
            "• عدد الأعضاء المطلوب: `{target}`\n"
            "• نقاط كل عضو: `{reward}`\n"
            "• التكلفة المحجوزة: `{budget}` نقطة\n"
            "• رصيدك المتبقي: `{balance}` نقطة\n\n"
            "التمويل الآن قيد مراجعة الإدارة وسيُفعّل بعد الاعتماد."
        ),
    },
    "en": {
        "banned": "🚫 Your account is suspended from using the bot.",
        "maintenance": "🛠 The bot is currently under maintenance.",
        "membership_create_req": "Complete required channel/group memberships before continuing campaign creation.",
        "membership_api_err_create": " Could not verify at least one membership; please notify the admin.",
        "membership_api_err": "Could not verify membership; please notify the admin.",
        "membership_req": "Please join the required bot channel and group first.",
        "forced_channels": "🔒 To continue, please join the following channels:",
        "check_subs_btn": "✅ Verify Subscriptions",
        "unable_continue": "Unable to continue request.",
        "unable_create": "Unable to continue campaign creation.",
        "refresh_btn": "🔄 Refresh",
        "home_btn": "🏠 Main Menu",
        "no_channels": "No channels available right now. Check back later ⏳",
        "open_chat_btn": "📺 Open Channel / Group",
        "verify_btn": "✅ Verify",
        "next_skip_btn": "⏭ Next / Skip",
        "report_btn": "🚩 Report",
        "slow_title": "💫 **Earn Points — Slow Join**\n\n",
        "entity_label": "📺 Target: **{title}**\n",
        "reward_label": "✨ Reward: **+{reward}** pts\n",
        "progress_label": "📊 Progress: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Steps:**\n"
            "1️⃣ Open the link and join the channel or group.\n"
            "2️⃣ Tap **Verify** to claim points or **Next / Skip** to move on.\n\n"
        ),
        "balance_line": "💎 Balance: `{bal}` pts",
        "turbo_title": "⚡ **Fast Join (Turbo)**\n\n",
        "turbo_channels": "📺 Channels: `{count}`\n",
        "turbo_total_reward": "✨ Total reward: `+{total}` pts\n\n",
        "turbo_steps": (
            "**Steps:**\n"
            "1️⃣ Join the channels and groups below.\n"
            "2️⃣ Tap **Verify Subscriptions** to claim rewards together.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Balance:** `{bal}` pts\n\n"
            "Choose how to earn points 👇\n\n"
            "📺 **Channels** — slow join (`+{slow_rew}` pts per target)\n"
            "⚡ **Turbo** — fast join up to 10 channels/groups at once\n"
            "👥 **Invite Friends** — `+{ref_rew}` pts per active friend"
        ),
        "earn_channels_btn": "📺 Channels",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Invite Friends",
        "campaign_unavailable": "This campaign is no longer available.",
        "self_campaign_err": "You cannot complete your own campaign.",
        "not_joined_yet": "Your membership was not detected yet. Join the channel/group first, then tap Verify or Next.",
        "claim_already_or_full": "This task was already claimed or the target member count is full.",
        "next_btn": "⏭ Next",
        "claim_recorded": (
            "✅ Subscription verified and participation recorded.\n"
            "Reward is paid after 24 hours if you stay joined (leaving within 24 hours deducts the join reward)."
        ),
        "next_channel_btn": "⏭ Next Channel",
        "turbo_claimed_ok": (
            "✅ Verified your join in **{count}** channel(s)/group(s) in Turbo.\n"
            "Rewards are reviewed over 24 hours and paid automatically when you stay joined."
        ),
        "turbo_none_found": "No new Turbo joins detected. Join the channels first, then verify again.",
        "turbo_refresh_btn": "⚡ Refresh Turbo",
        "create_title": (
            "🚀 **Fund Your Channel or Group**\n\n"
            "💎 Current balance: `{bal}` pts\n"
            "🔒 Forced join reward per member: `{forced_pts}` pts\n"
            "📺 Slow join reward per member: `{slow_pts}` pts\n\n"
            "Choose the campaign type:"
        ),
        "mode_forced_btn": "🔒 Forced Join ({pts} pts/member)",
        "mode_slow_btn": "📺 Slow Join ({pts} pts/member)",
        "mode_forced_ar": "Forced Join",
        "mode_slow_ar": "Slow Join",
        "ask_chat_username": (
            "➕ **Create Campaign ({mode_label})**\n\n"
            "💎 Reward per member: `{reward}` pts\n"
            "Send the public channel or group username like: `@username`\n\n"
            "The bot must be an admin there. Send /cancel to abort."
        ),
        "no_campaigns_yet": "📋 You have no funding campaigns yet.",
        "my_campaigns_header": "📋 **My Campaigns**\n",
        "mode_short_forced": "Forced",
        "mode_short_slow": "Slow",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Status: `{status}` | Members: `{paid}/{target}` | Remaining: `{rem}` pts"
        ),
        "send_valid_text": "Send valid text or type /cancel to abort.",
        "invalid_username_fmt": "Invalid format. Send a public username like @mychannel.",
        "chat_not_found": "Could not find the channel/group. Make sure the username is public.",
        "not_channel_or_group": "This username is not a channel or group.",
        "must_be_public": "The channel or group must be public with a @username.",
        "bot_must_be_admin": "Add the bot as an admin in the channel/group first so it can verify membership, then resend.",
        "ask_target_count": "How many members do you want to fund? Send a whole number from 1 to 100000.",
        "invalid_target_num": "Send a positive whole number up to 100000.",
        "flow_expired": "Campaign setup expired. Please start over.",
        "budget_too_high": "Campaign budget is too high. Lower the requested member count.",
        "insufficient_balance": (
            "❌ **Insufficient Points**\n\n"
            "• Required cost for `{target}` members × `{reward}` pts = `{budget}` pts.\n"
            "• Current balance: `{balance}` pts (short by `{shortage}` pts).\n\n"
            "⭐ You can **top up points via Stars or Crypto** for funding, or contact the bot owner "
            "{contact} or the developer listed in the bot."
        ),
        "campaign_created": (
            "✅ Campaign `#{cid}` submitted successfully.\n\n"
            "• Target members: `{target}`\n"
            "• Reward per member: `{reward}`\n"
            "• Reserved cost: `{budget}` pts\n"
            "• Remaining balance: `{balance}` pts\n\n"
            "Your campaign is pending admin review and will activate once approved."
        ),
    },
    "es": {
        "banned": "🚫 Tu cuenta está suspendida para usar el bot.",
        "maintenance": "🛠 El bot está en mantenimiento actualmente.",
        "membership_create_req": "Completa las suscripciones obligatorias antes de crear una campaña.",
        "membership_api_err_create": " No se pudo verificar al menos una suscripción; avisa al admin.",
        "membership_api_err": "No se pudo verificar la suscripción; avisa al admin.",
        "membership_req": "Únete primero al canal y grupo del bot.",
        "forced_channels": "🔒 Para continuar, únete a los siguientes canales:",
        "check_subs_btn": "✅ Verificar suscripciones",
        "unable_continue": "No se pudo continuar.",
        "unable_create": "No se pudo continuar con la campaña.",
        "refresh_btn": "🔄 Actualizar",
        "home_btn": "🏠 Menú principal",
        "no_channels": "No hay canales disponibles ahora. Vuelve más tarde ⏳",
        "open_chat_btn": "📺 Abrir canal / grupo",
        "verify_btn": "✅ Verificar",
        "next_skip_btn": "⏭ Siguiente / Omitir",
        "report_btn": "🚩 Reportar",
        "slow_title": "💫 **Ganar puntos — Suscripción lenta**\n\n",
        "entity_label": "📺 Destino: **{title}**\n",
        "reward_label": "✨ Recompensa: **+{reward}** pts\n",
        "progress_label": "📊 Progreso: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Pasos:**\n"
            "1️⃣ Abre el enlace y únete al canal o grupo.\n"
            "2️⃣ Pulsa **Verificar** para cobrar o **Siguiente / Omitir** para avanzar.\n\n"
        ),
        "balance_line": "💎 Saldo: `{bal}` pts",
        "turbo_title": "⚡ **Suscripción rápida (Turbo)**\n\n",
        "turbo_channels": "📺 Canales: `{count}`\n",
        "turbo_total_reward": "✨ Recompensa total: `+{total}` pts\n\n",
        "turbo_steps": (
            "**Pasos:**\n"
            "1️⃣ Únete a los canales y grupos de abajo.\n"
            "2️⃣ Pulsa **Verificar suscripciones** para reclamar todo.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Saldo:** `{bal}` pts\n\n"
            "Elige cómo ganar puntos 👇\n\n"
            "📺 **Canales** — suscripción lenta (`+{slow_rew}` pts por destino)\n"
            "⚡ **Turbo** — rápido hasta 10 canales/grupos a la vez\n"
            "👥 **Invitar amigos** — `+{ref_rew}` pts por amigo activo"
        ),
        "earn_channels_btn": "📺 Canales",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Invitar amigos",
        "campaign_unavailable": "Esta campaña ya no está disponible.",
        "self_campaign_err": "No puedes completar tu propia campaña.",
        "not_joined_yet": "Aún no se detecta tu unión. Únete primero y luego pulsa Verificar o Siguiente.",
        "claim_already_or_full": "Esta tarea ya fue reclamada o se completó el cupo.",
        "next_btn": "⏭ Siguiente",
        "claim_recorded": (
            "✅ Suscripción verificada y participación registrada.\n"
            "Se paga tras 24 h si sigues unido (salir antes de 24 h descuenta la recompensa)."
        ),
        "next_channel_btn": "⏭ Siguiente canal",
        "turbo_claimed_ok": (
            "✅ Se registró tu unión en **{count}** canal(es)/grupo(s) en Turbo.\n"
            "Se revisa en 24 h y se acredita al mantenerte unido."
        ),
        "turbo_none_found": "No se detectaron uniones nuevas en Turbo. Únete primero y verifica.",
        "turbo_refresh_btn": "⚡ Actualizar Turbo",
        "create_title": (
            "🚀 **Financiar tu canal o grupo**\n\n"
            "💎 Saldo actual: `{bal}` pts\n"
            "🔒 Recompensa suscripción obligatoria: `{forced_pts}` pts/miembro\n"
            "📺 Recompensa suscripción lenta: `{slow_pts}` pts/miembro\n\n"
            "Elige el tipo de campaña:"
        ),
        "mode_forced_btn": "🔒 Obligatoria ({pts} pts/miembro)",
        "mode_slow_btn": "📺 Lenta ({pts} pts/miembro)",
        "mode_forced_ar": "Obligatoria",
        "mode_slow_ar": "Lenta",
        "ask_chat_username": (
            "➕ **Crear campaña ({mode_label})**\n\n"
            "💎 Recompensa por miembro: `{reward}` pts\n"
            "Envía el usuario público del canal o grupo así: `@username`\n\n"
            "El bot debe ser admin allí. Escribe /cancel para cancelar."
        ),
        "no_campaigns_yet": "📋 Aún no tienes campañas de financiación.",
        "my_campaigns_header": "📋 **Mis campañas**\n",
        "mode_short_forced": "Obligatoria",
        "mode_short_slow": "Lenta",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Estado: `{status}` | Miembros: `{paid}/{target}` | Restante: `{rem}` pts"
        ),
        "send_valid_text": "Envía un texto válido o escribe /cancel para cancelar.",
        "invalid_username_fmt": "Formato inválido. Envía un usuario público como @mychannel.",
        "chat_not_found": "No se encontró el canal/grupo. Verifica que sea público.",
        "not_channel_or_group": "Ese usuario no corresponde a un canal o grupo.",
        "must_be_public": "El canal o grupo debe ser público y tener @username.",
        "bot_must_be_admin": "Añade el bot como admin en el canal/grupo primero y reenvía el usuario.",
        "ask_target_count": "¿Cuántos miembros deseas financiar? Envía un número entero de 1 a 100000.",
        "invalid_target_num": "Envía un número entero positivo hasta 100000.",
        "flow_expired": "La configuración expiró. Empieza de nuevo.",
        "budget_too_high": "El presupuesto es muy alto. Reduce la cantidad de miembros.",
        "insufficient_balance": (
            "❌ **Puntos insuficientes**\n\n"
            "• Costo necesario para `{target}` miembros × `{reward}` pts = `{budget}` pts.\n"
            "• Saldo actual: `{balance}` pts (te faltan `{shortage}` pts).\n\n"
            "⭐ Puedes **recargar puntos con Stars o Cripto** para financiar, o contactar al dueño del bot "
            "{contact} o al desarrollador indicado en el bot."
        ),
        "campaign_created": (
            "✅ Campaña `#{cid}` registrada con éxito.\n\n"
            "• Miembros objetivo: `{target}`\n"
            "• Recompensa por miembro: `{reward}`\n"
            "• Costo reservado: `{budget}` pts\n"
            "• Saldo restante: `{balance}` pts\n\n"
            "La campaña está en revisión del admin y se activará al aprobarse."
        ),
    },
    "fr": {
        "banned": "🚫 Votre compte est suspendu pour l'utilisation du bot.",
        "maintenance": "🛠 Le bot est actuellement en maintenance.",
        "membership_create_req": "Validez les abonnements obligatoires avant de créer une campagne.",
        "membership_api_err_create": " Vérification impossible pour au moins un canal ; prévenez l'admin.",
        "membership_api_err": "Vérification impossible ; prévenez l'admin.",
        "membership_req": "Rejoignez d'abord le canal et le groupe du bot.",
        "forced_channels": "🔒 Pour continuer, veuillez rejoindre les canaux suivants :",
        "check_subs_btn": "✅ Vérifier les abonnements",
        "unable_continue": "Impossible de poursuivre.",
        "unable_create": "Impossible de poursuivre la création.",
        "refresh_btn": "🔄 Actualiser",
        "home_btn": "🏠 Menu principal",
        "no_channels": "Aucune chaîne disponible pour le moment ⏳",
        "open_chat_btn": "📺 Ouvrir canal / groupe",
        "verify_btn": "✅ Vérifier",
        "next_skip_btn": "⏭ Suivant / Passer",
        "report_btn": "🚩 Signaler",
        "slow_title": "💫 **Gagner des points — Adhésion lente**\n\n",
        "entity_label": "📺 Cible : **{title}**\n",
        "reward_label": "✨ Récompense : **+{reward}** pts\n",
        "progress_label": "📊 Progression : `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Étapes :**\n"
            "1️⃣ Ouvrez le lien et rejoignez le canal ou le groupe.\n"
            "2️⃣ Appuyez sur **Vérifier** ou **Suivant / Passer**.\n\n"
        ),
        "balance_line": "💎 Solde : `{bal}` pts",
        "turbo_title": "⚡ **Adhésion rapide (Turbo)**\n\n",
        "turbo_channels": "📺 Canaux : `{count}`\n",
        "turbo_total_reward": "✨ Récompense totale : `+{total}` pts\n\n",
        "turbo_steps": (
            "**Étapes :**\n"
            "1️⃣ Rejoignez les canaux et groupes ci-dessous.\n"
            "2️⃣ Appuyez sur **Vérifier les abonnements**.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Solde :** `{bal}` pts\n\n"
            "Choisissez comment gagner des points 👇\n\n"
            "📺 **Canaux** — adhésion lente (`+{slow_rew}` pts par cible)\n"
            "⚡ **Turbo** — rapide jusqu'à 10 canaux/groupes\n"
            "👥 **Inviter des amis** — `+{ref_rew}` pts par ami actif"
        ),
        "earn_channels_btn": "📺 Canaux",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Inviter des amis",
        "campaign_unavailable": "Cette campagne n'est plus disponible.",
        "self_campaign_err": "Vous ne pouvez pas valider votre propre campagne.",
        "not_joined_yet": "Adhésion non détectée. Rejoignez d'abord puis appuyez sur Vérifier ou Suivant.",
        "claim_already_or_full": "Déjà validé ou quota de membres atteint.",
        "next_btn": "⏭ Suivant",
        "claim_recorded": (
            "✅ Abonnement vérifié et participation enregistrée.\n"
            "Paiement après 24 h si vous restez membre (départ sous 24 h = retrait des points)."
        ),
        "next_channel_btn": "⏭ Canal suivant",
        "turbo_claimed_ok": (
            "✅ Participation enregistrée sur **{count}** canal(aux)/groupe(s) en Turbo.\n"
            "Paiement automatique après 24 h si vous restez abonné."
        ),
        "turbo_none_found": "Aucune nouvelle adhésion Turbo détectée. Rejoignez d'abord puis vérifiez.",
        "turbo_refresh_btn": "⚡ Actualiser Turbo",
        "create_title": (
            "🚀 **Financer votre canal ou groupe**\n\n"
            "💎 Solde actuel : `{bal}` pts\n"
            "🔒 Adhésion obligatoire : `{forced_pts}` pts/membre\n"
            "📺 Adhésion lente : `{slow_pts}` pts/membre\n\n"
            "Choisissez le type de campagne :"
        ),
        "mode_forced_btn": "🔒 Obligatoire ({pts} pts/membre)",
        "mode_slow_btn": "📺 Lente ({pts} pts/membre)",
        "mode_forced_ar": "Obligatoire",
        "mode_slow_ar": "Lente",
        "ask_chat_username": (
            "➕ **Créer une campagne ({mode_label})**\n\n"
            "💎 Récompense par membre : `{reward}` pts\n"
            "Envoyez le @username public du canal ou groupe.\n\n"
            "Le bot doit y être admin. Envoyez /cancel pour annuler."
        ),
        "no_campaigns_yet": "📋 Vous n'avez pas encore de campagne.",
        "my_campaigns_header": "📋 **Mes campagnes**\n",
        "mode_short_forced": "Obligatoire",
        "mode_short_slow": "Lente",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Statut : `{status}` | Membres : `{paid}/{target}` | Restant : `{rem}` pts"
        ),
        "send_valid_text": "Envoyez un texte valide ou /cancel pour annuler.",
        "invalid_username_fmt": "Format invalide. Envoyez un @username public comme @mychannel.",
        "chat_not_found": "Canal/groupe introuvable. Vérifiez qu'il est public.",
        "not_channel_or_group": "Ce nom n'est ni un canal ni un groupe.",
        "must_be_public": "Le canal ou groupe doit être public avec un @username.",
        "bot_must_be_admin": "Ajoutez le bot comme admin dans le canal/groupe puis renvoyez le @username.",
        "ask_target_count": "Combien de membres financer ? Envoyez un entier de 1 à 100000.",
        "invalid_target_num": "Envoyez un entier positif jusqu'à 100000.",
        "flow_expired": "Session expirée, recommencez.",
        "budget_too_high": "Budget trop élevé. Réduisez le nombre de membres.",
        "insufficient_balance": (
            "❌ **Points insuffisants**\n\n"
            "• Coût requis pour `{target}` membres × `{reward}` pts = `{budget}` pts.\n"
            "• Solde actuel : `{balance}` pts (manque `{shortage}` pts).\n\n"
            "⭐ Vous pouvez **recharger en Stars ou Crypto** pour financer, ou contacter le propriétaire "
            "{contact} ou le développeur indiqué dans le bot."
        ),
        "campaign_created": (
            "✅ Campagne `#{cid}` enregistrée.\n\n"
            "• Membres ciblés : `{target}`\n"
            "• Récompense / membre : `{reward}`\n"
            "• Coût réservé : `{budget}` pts\n"
            "• Solde restant : `{balance}` pts\n\n"
            "En attente de validation admin."
        ),
    },
    "ru": {
        "banned": "🚫 Ваш аккаунт заблокирован для использования бота.",
        "maintenance": "🛠 Бот временно на обслуживании.",
        "membership_create_req": "Пройдите обязательную подписку перед созданием кампании.",
        "membership_api_err_create": " Не удалось проверить подписку; сообщите администратору.",
        "membership_api_err": "Не удалось проверить подписку; сообщите администратору.",
        "membership_req": "Сначала вступите в канал и группу бота.",
        "forced_channels": "🔒 Чтобы продолжить, подпишитесь на следующие каналы:",
        "check_subs_btn": "✅ Проверить подписки",
        "unable_continue": "Не удалось продолжить.",
        "unable_create": "Не удалось продолжить создание.",
        "refresh_btn": "🔄 Обновить",
        "home_btn": "🏠 Главное меню",
        "no_channels": "Сейчас нет доступных каналов ⏳",
        "open_chat_btn": "📺 Открыть канал / группу",
        "verify_btn": "✅ Проверить",
        "next_skip_btn": "⏭ Далее / Пропустить",
        "report_btn": "🚩 Жалоба",
        "slow_title": "💫 **Заработок баллов — Плавный вход**\n\n",
        "entity_label": "📺 Цель: **{title}**\n",
        "reward_label": "✨ Награда: **+{reward}** балл.\n",
        "progress_label": "📊 Прогресс: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Шаги:**\n"
            "1️⃣ Откройте ссылку и вступите в канал или группу.\n"
            "2️⃣ Нажмите **Проверить** или **Далее / Пропустить**.\n\n"
        ),
        "balance_line": "💎 Баланс: `{bal}` балл.",
        "turbo_title": "⚡ **Быстрый вход (Turbo)**\n\n",
        "turbo_channels": "📺 Каналов: `{count}`\n",
        "turbo_total_reward": "✨ Общая награда: `+{total}` балл.\n\n",
        "turbo_steps": (
            "**Шаги:**\n"
            "1️⃣ Вступите в каналы и группы ниже.\n"
            "2️⃣ Нажмите **Проверить подписки**.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Баланс:** `{bal}` балл.\n\n"
            "Выберите способ заработка баллов 👇\n\n"
            "📺 **Каналы** — плавный вход (`+{slow_rew}` за цель)\n"
            "⚡ **Turbo** — быстро до 10 каналов/групп\n"
            "👥 **Пригласить друзей** — `+{ref_rew}` за активного друга"
        ),
        "earn_channels_btn": "📺 Каналы",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Пригласить друзей",
        "campaign_unavailable": "Эта кампания больше недоступна.",
        "self_campaign_err": "Нельзя выполнять собственную кампанию.",
        "not_joined_yet": "Вступление не обнаружено. Сначала вступите и нажмите Проверить или Далее.",
        "claim_already_or_full": "Задание уже выполнено или лимит участников исчерпан.",
        "next_btn": "⏭ Далее",
        "claim_recorded": (
            "✅ Подписка подтверждена, участие записано.\n"
            "Награда начисляется через 24 часа при сохранении подписки (выход до 24 ч списывает награду)."
        ),
        "next_channel_btn": "⏭ Следующий канал",
        "turbo_claimed_ok": (
            "✅ Засчитано вступление в **{count}** канал(ов)/групп(у) в Turbo.\n"
            "Награды проверяются 24 часа и выплачиваются при сохранении подписки."
        ),
        "turbo_none_found": "Новых вступлений в Turbo не найдено. Сначала вступите и проверьте.",
        "turbo_refresh_btn": "⚡ Обновить Turbo",
        "create_title": (
            "🚀 **Продвижение канала или группы**\n\n"
            "💎 Текущий баланс: `{bal}` балл.\n"
            "🔒 Обязательная подписка: `{forced_pts}` балл./уч.\n"
            "📺 Плавный вход: `{slow_pts}` балл./уч.\n\n"
            "Выберите тип кампании:"
        ),
        "mode_forced_btn": "🔒 Обязательная ({pts} балл./уч.)",
        "mode_slow_btn": "📺 Плавная ({pts} балл./уч.)",
        "mode_forced_ar": "Обязательная",
        "mode_slow_ar": "Плавная",
        "ask_chat_username": (
            "➕ **Создание кампании ({mode_label})**\n\n"
            "💎 Награда за участника: `{reward}` балл.\n"
            "Отправьте публичный @username канала или группы.\n\n"
            "Бот должен быть админом. Для отмены отправьте /cancel."
        ),
        "no_campaigns_yet": "📋 У вас пока нет кампаний продвижения.",
        "my_campaigns_header": "📋 **Мои кампании**\n",
        "mode_short_forced": "Обяз.",
        "mode_short_slow": "Плавн.",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Статус: `{status}` | Участники: `{paid}/{target}` | Остаток: `{rem}` балл."
        ),
        "send_valid_text": "Отправьте текст или /cancel для отмены.",
        "invalid_username_fmt": "Неверный формат. Укажите публичный @username, например @mychannel.",
        "chat_not_found": "Канал/группа не найдены. Убедитесь, что они публичные.",
        "not_channel_or_group": "Это не канал и не группа.",
        "must_be_public": "Канал или группа должны быть публичными с @username.",
        "bot_must_be_admin": "Добавьте бота в админы канала/группы и отправьте @username снова.",
        "ask_target_count": "Сколько участников нужно привлечь? Введите целое число от 1 до 100000.",
        "invalid_target_num": "Введите положительное целое число до 100000.",
        "flow_expired": "Время оформления вышло, начните заново.",
        "budget_too_high": "Слишком большой бюджет. Уменьшите число участников.",
        "insufficient_balance": (
            "❌ **Недостаточно баллов**\n\n"
            "• Нужно для `{target}` уч. × `{reward}` балл. = `{budget}` балл.\n"
            "• Текущий баланс: `{balance}` балл. (не хватает `{shortage}`).\n\n"
            "⭐ Вы можете **пополнить баллы через Stars или Крипту** для продвижения или написать владельцу "
            "{contact} либо разработчику, указанному в боте."
        ),
        "campaign_created": (
            "✅ Кампания `#{cid}` создана.\n\n"
            "• Цель участников: `{target}`\n"
            "• Награда за участника: `{reward}`\n"
            "• Зарезервировано: `{budget}` балл.\n"
            "• Остаток баланса: `{balance}` балл.\n\n"
            "Ожидает проверки администратором."
        ),
    },
    "tr": {
        "banned": "🚫 Botu kullanma hesabınız askıya alındı.",
        "maintenance": "🛠 Bot şu anda bakımda.",
        "membership_create_req": "Kampanya oluşturmadan önce zorunlu abonelikleri tamamlayın.",
        "membership_api_err_create": " En az bir üyelik doğrulanamadı; yöneticiye bildirin.",
        "membership_api_err": "Üyelik doğrulanamadı; yöneticiye bildirin.",
        "membership_req": "Önce botun kanal ve grubuna katılın.",
        "forced_channels": "🔒 Devam etmek için lütfen şu kanallara katılın:",
        "check_subs_btn": "✅ Abonelikleri Doğrula",
        "unable_continue": "İsteğe devam edilemedi.",
        "unable_create": "Kampanya oluşturma sürdürülemedi.",
        "refresh_btn": "🔄 Yenile",
        "home_btn": "🏠 Ana Menü",
        "no_channels": "Şu an uygun kanal yok, daha sonra tekrar deneyin ⏳",
        "open_chat_btn": "📺 Kanal / Grubu Aç",
        "verify_btn": "✅ Doğrula",
        "next_skip_btn": "⏭ Sonraki / Atla",
        "report_btn": "🚩 Bildir",
        "slow_title": "💫 **Puan Kazan — Yavaş Katılım**\n\n",
        "entity_label": "📺 Hedef: **{title}**\n",
        "reward_label": "✨ Ödül: **+{reward}** puan\n",
        "progress_label": "📊 İlerleme: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Adımlar:**\n"
            "1️⃣ Bağlantıyı açıp kanal veya gruba katılın.\n"
            "2️⃣ **Doğrula** veya **Sonraki / Atla** butonuna basın.\n\n"
        ),
        "balance_line": "💎 Bakiye: `{bal}` puan",
        "turbo_title": "⚡ **Hızlı Katılım (Turbo)**\n\n",
        "turbo_channels": "📺 Kanallar: `{count}`\n",
        "turbo_total_reward": "✨ Toplam ödül: `+{total}` puan\n\n",
        "turbo_steps": (
            "**Adımlar:**\n"
            "1️⃣ Aşağıdaki kanal ve gruplara katılın.\n"
            "2️⃣ **Abonelikleri Doğrula** butonuna basın.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Bakiye:** `{bal}` puan\n\n"
            "Puan kazanma yöntemini seçin 👇\n\n"
            "📺 **Kanallar** — yavaş katılım (`+{slow_rew}` puan / hedef)\n"
            "⚡ **Turbo** — tek seferde 10 kanala/gruba kadar hızlı\n"
            "👥 **Arkadaş Davet Et** — aktif arkadaş başına `+{ref_rew}` puan"
        ),
        "earn_channels_btn": "📺 Kanallar",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Arkadaş Davet Et",
        "campaign_unavailable": "Bu kampanya artık aktif değil.",
        "self_campaign_err": "Kendi kampanyanızı tamamlayamazsınız.",
        "not_joined_yet": "Katılımınız henüz görünmüyor. Önce katılıp Doğrula veya Sonraki'ye basın.",
        "claim_already_or_full": "Bu görev zaten alındı veya hedef sayı doldu.",
        "next_btn": "⏭ Sonraki",
        "claim_recorded": (
            "✅ Katılımınız doğrulandı ve kaydedildi.\n"
            "24 saat kalırsanız ödül ödenir (24 saat içinde ayrılırsanız puan düşülür)."
        ),
        "next_channel_btn": "⏭ Sonraki Kanal",
        "turbo_claimed_ok": (
            "✅ Turbo'da **{count}** kanal/grup katılımı kaydedildi.\n"
            "24 saat içinde kontrol edilip otomatik ödenir."
        ),
        "turbo_none_found": "Yeni Turbo katılımı bulunamadı. Önce katılıp tekrar doğrulayın.",
        "turbo_refresh_btn": "⚡ Turbo'yu Yenile",
        "create_title": (
            "🚀 **Kanal veya Grubunuzu Fonlayın**\n\n"
            "💎 Mevcut bakiye: `{bal}` puan\n"
            "🔒 Zorunlu katılım: `{forced_pts}` puan/üye\n"
            "📺 Yavaş katılım: `{slow_pts}` puan/üye\n\n"
            "Kampanya türünü seçin:"
        ),
        "mode_forced_btn": "🔒 Zorunlu ({pts} puan/üye)",
        "mode_slow_btn": "📺 Yavaş ({pts} puan/üye)",
        "mode_forced_ar": "Zorunlu Katılım",
        "mode_slow_ar": "Yavaş Katılım",
        "ask_chat_username": (
            "➕ **Kampanya Oluştur ({mode_label})**\n\n"
            "💎 Üye başı ödül: `{reward}` puan\n"
            "Herkese açık kanal veya grup kullanıcı adını şöyle gönderin: `@username`\n\n"
            "Bot orada yönetici olmalıdır. İptal için /cancel yazın."
        ),
        "no_campaigns_yet": "📋 Henüz fonlama kampanyanız yok.",
        "my_campaigns_header": "📋 **Kampanyalarım**\n",
        "mode_short_forced": "Zorunlu",
        "mode_short_slow": "Yavaş",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Durum: `{status}` | Üyeler: `{paid}/{target}` | Kalan: `{rem}` puan"
        ),
        "send_valid_text": "Geçerli bir metin gönderin veya /cancel yazın.",
        "invalid_username_fmt": "Geçersiz biçim. @mychannel gibi genel kullanıcı adı gönderin.",
        "chat_not_found": "Kanal/grup bulunamadı. Genel olduğundan emin olun.",
        "not_channel_or_group": "Bu kullanıcı adı kanal veya gruba ait değil.",
        "must_be_public": "Kanal veya grup genel olmalı ve @username içermelidir.",
        "bot_must_be_admin": "Önce botu kanal/gruba yönetici ekleyin ve tekrar gönderin.",
        "ask_target_count": "Kaç üye fonlansın? 1 ile 100000 arasında tam sayı gönderin.",
        "invalid_target_num": "100000'e kadar pozitif tam sayı gönderin.",
        "flow_expired": "Oturum süresi doldu, baştan başlayın.",
        "budget_too_high": "Bütçe çok yüksek. Üye sayısını azaltın.",
        "insufficient_balance": (
            "❌ **Yetersiz Puan**\n\n"
            "• `{target}` üye × `{reward}` puan = `{budget}` puan gerekli.\n"
            "• Mevcut bakiye: `{balance}` puan (`{shortage}` puan eksik).\n\n"
            "⭐ Fonlama için **Stars veya Kripto ile puan yükleyebilir** ya da bot sahibi "
            "{contact} veya bottaki geliştirici ile iletişime geçebilirsiniz."
        ),
        "campaign_created": (
            "✅ `#{cid}` numaralı kampanya kaydedildi.\n\n"
            "• Hedef üye: `{target}`\n"
            "• Üye başı ödül: `{reward}`\n"
            "• Ayrılan tutar: `{budget}` puan\n"
            "• Kalan bakiye: `{balance}` puan\n\n"
            "Yönetici onayından sonra aktif olacaktır."
        ),
    },
    "id": {
        "banned": "🚫 Akun Anda diblokir dari penggunaan bot.",
        "maintenance": "🛠 Bot sedang dalam pemeliharaan.",
        "membership_create_req": "Selesaikan langganan wajib sebelum membuat kampanye.",
        "membership_api_err_create": " Gagal memeriksa minimal satu langganan; beri tahu admin.",
        "membership_api_err": "Gagal memeriksa langganan; beri tahu admin.",
        "membership_req": "Gabung ke kanal dan grup bot terlebih dahulu.",
        "forced_channels": "🔒 Untuk melanjutkan, silakan bergabung ke kanal berikut:",
        "check_subs_btn": "✅ Cek Langganan",
        "unable_continue": "Tidak dapat melanjutkan.",
        "unable_create": "Tidak dapat melanjutkan pembuatan kampanye.",
        "refresh_btn": "🔄 Segarkan",
        "home_btn": "🏠 Menu Utama",
        "no_channels": "Belum ada kanal tersedia saat ini ⏳",
        "open_chat_btn": "📺 Buka Kanal / Grup",
        "verify_btn": "✅ Verifikasi",
        "next_skip_btn": "⏭ Berikutnya / Lewati",
        "report_btn": "🚩 Laporkan",
        "slow_title": "💫 **Kumpulkan Poin — Gabung Lambat**\n\n",
        "entity_label": "📺 Target: **{title}**\n",
        "reward_label": "✨ Hadiah: **+{reward}** poin\n",
        "progress_label": "📊 Progres: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Langkah:**\n"
            "1️⃣ Buka tautan dan gabung ke kanal atau grup.\n"
            "2️⃣ Tekan **Verifikasi** atau **Berikutnya / Lewati**.\n\n"
        ),
        "balance_line": "💎 Saldo: `{bal}` poin",
        "turbo_title": "⚡ **Gabung Cepat (Turbo)**\n\n",
        "turbo_channels": "📺 Kanal: `{count}`\n",
        "turbo_total_reward": "✨ Total hadiah: `+{total}` poin\n\n",
        "turbo_steps": (
            "**Langkah:**\n"
            "1️⃣ Gabung ke kanal dan grup di bawah.\n"
            "2️⃣ Tekan **Cek Langganan** untuk klaim bersama.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Saldo:** `{bal}` poin\n\n"
            "Pilih cara mengumpulkan poin 👇\n\n"
            "📺 **Kanal** — gabung lambat (`+{slow_rew}` poin / target)\n"
            "⚡ **Turbo** — cepat hingga 10 kanal/grup sekaligus\n"
            "👥 **Undang Teman** — `+{ref_rew}` poin / teman aktif"
        ),
        "earn_channels_btn": "📺 Kanal",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Undang Teman",
        "campaign_unavailable": "Kampanye ini sudah tidak tersedia.",
        "self_campaign_err": "Anda tidak bisa mengerjakan kampanye sendiri.",
        "not_joined_yet": "Keanggotaan belum terdeteksi. Gabung dulu lalu tekan Verifikasi atau Berikutnya.",
        "claim_already_or_full": "Tugas sudah diklaim atau kuota anggota sudah penuh.",
        "next_btn": "⏭ Berikutnya",
        "claim_recorded": (
            "✅ Keanggotaan terverifikasi dan partisipasi tercatat.\n"
            "Hadiah cair setelah 24 jam jika tetap bergabung (keluar <24 jam akan memotong poin)."
        ),
        "next_channel_btn": "⏭ Kanal Berikutnya",
        "turbo_claimed_ok": (
            "✅ Tercatat bergabung di **{count}** kanal/grup pada Turbo.\n"
            "Hadiah dicek dalam 24 jam dan cair otomatis jika tetap bergabung."
        ),
        "turbo_none_found": "Belum ada gabungan baru di Turbo. Gabung dulu lalu cek lagi.",
        "turbo_refresh_btn": "⚡ Segarkan Turbo",
        "create_title": (
            "🚀 **Danai Kanal atau Grup Anda**\n\n"
            "💎 Saldo saat ini: `{bal}` poin\n"
            "🔒 Gabung wajib: `{forced_pts}` poin/anggota\n"
            "📺 Gabung lambat: `{slow_pts}` poin/anggota\n\n"
            "Pilih jenis kampanye:"
        ),
        "mode_forced_btn": "🔒 Wajib ({pts} poin/anggota)",
        "mode_slow_btn": "📺 Lambat ({pts} poin/anggota)",
        "mode_forced_ar": "Gabung Wajib",
        "mode_slow_ar": "Gabung Lambat",
        "ask_chat_username": (
            "➕ **Buat Kampanye ({mode_label})**\n\n"
            "💎 Hadiah per anggota: `{reward}` poin\n"
            "Kirim username publik kanal atau grup seperti: `@username`\n\n"
            "Bot harus jadi admin di sana. Kirim /cancel untuk batal."
        ),
        "no_campaigns_yet": "📋 Anda belum memiliki kampanye pendanaan.",
        "my_campaigns_header": "📋 **Kampanye Saya**\n",
        "mode_short_forced": "Wajib",
        "mode_short_slow": "Lambat",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Status: `{status}` | Anggota: `{paid}/{target}` | Sisa: `{rem}` poin"
        ),
        "send_valid_text": "Kirim teks yang valid atau /cancel untuk batal.",
        "invalid_username_fmt": "Format tidak valid. Kirim @username publik seperti @mychannel.",
        "chat_not_found": "Kanal/grup tidak ditemukan. Pastikan bersifat publik.",
        "not_channel_or_group": "Username ini bukan kanal atau grup.",
        "must_be_public": "Kanal atau grup harus publik dan punya @username.",
        "bot_must_be_admin": "Jadikan bot admin di kanal/grup dulu lalu kirim ulang username.",
        "ask_target_count": "Berapa anggota yang ingin didanai? Kirim angka bulat 1 sampai 100000.",
        "invalid_target_num": "Kirim angka bulat positif maksimal 100000.",
        "flow_expired": "Sesi berakhir, silakan mulai ulang.",
        "budget_too_high": "Anggaran terlalu besar. Kurangi jumlah anggota.",
        "insufficient_balance": (
            "❌ **Poin Tidak Cukup**\n\n"
            "• Biaya untuk `{target}` anggota × `{reward}` poin = `{budget}` poin.\n"
            "• Saldo saat ini: `{balance}` poin (kurang `{shortage}` poin).\n\n"
            "⭐ Anda bisa **top-up poin via Stars atau Kripto** untuk pendanaan, atau hubungi pemilik bot "
            "{contact} maupun pengembang di bot."
        ),
        "campaign_created": (
            "✅ Kampanye `#{cid}` berhasil dibuat.\n\n"
            "• Target anggota: `{target}`\n"
            "• Hadiah / anggota: `{reward}`\n"
            "• Dana ditahan: `{budget}` poin\n"
            "• Sisa saldo: `{balance}` poin\n\n"
            "Menunggu persetujuan admin untuk aktif."
        ),
    },
    "pt": {
        "banned": "🚫 Sua conta está suspensa para usar o bot.",
        "maintenance": "🛠 O bot está em manutenção no momento.",
        "membership_create_req": "Conclua as inscrições obrigatórias antes de criar uma campanha.",
        "membership_api_err_create": " Falha ao verificar ao menos uma inscrição; avise o admin.",
        "membership_api_err": "Falha ao verificar inscrição; avise o admin.",
        "membership_req": "Entre primeiro no canal e grupo do bot.",
        "forced_channels": "🔒 Para continuar, entre nos canais a seguir:",
        "check_subs_btn": "✅ Verificar inscrições",
        "unable_continue": "Não foi possível continuar.",
        "unable_create": "Não foi possível continuar a criação.",
        "refresh_btn": "🔄 Atualizar",
        "home_btn": "🏠 Menu principal",
        "no_channels": "Nenhum canal disponível no momento ⏳",
        "open_chat_btn": "📺 Abrir canal / grupo",
        "verify_btn": "✅ Verificar",
        "next_skip_btn": "⏭ Próximo / Pular",
        "report_btn": "🚩 Denunciar",
        "slow_title": "💫 **Ganhar pontos — Entrada lenta**\n\n",
        "entity_label": "📺 Destino: **{title}**\n",
        "reward_label": "✨ Recompensa: **+{reward}** pts\n",
        "progress_label": "📊 Progresso: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Passos:**\n"
            "1️⃣ Abra o link e entre no canal ou grupo.\n"
            "2️⃣ Toque em **Verificar** ou **Próximo / Pular**.\n\n"
        ),
        "balance_line": "💎 Saldo: `{bal}` pts",
        "turbo_title": "⚡ **Entrada rápida (Turbo)**\n\n",
        "turbo_channels": "📺 Canais: `{count}`\n",
        "turbo_total_reward": "✨ Recompensa total: `+{total}` pts\n\n",
        "turbo_steps": (
            "**Passos:**\n"
            "1️⃣ Entre nos canais e grupos abaixo.\n"
            "2️⃣ Toque em **Verificar inscrições**.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Saldo:** `{bal}` pts\n\n"
            "Escolha como ganhar pontos 👇\n\n"
            "📺 **Canais** — entrada lenta (`+{slow_rew}` pts por alvo)\n"
            "⚡ **Turbo** — rápido até 10 canais/grupos\n"
            "👥 **Convidar amigos** — `+{ref_rew}` pts por amigo ativo"
        ),
        "earn_channels_btn": "📺 Canais",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Convidar amigos",
        "campaign_unavailable": "Esta campanha não está mais disponível.",
        "self_campaign_err": "Você não pode concluir sua própria campanha.",
        "not_joined_yet": "Entrada não detectada. Entre primeiro e toque em Verificar ou Próximo.",
        "claim_already_or_full": "Tarefa já reivindicada ou limite atingido.",
        "next_btn": "⏭ Próximo",
        "claim_recorded": (
            "✅ Inscrição verificada e participação registrada.\n"
            "Pago após 24 h se permanecer (sair em <24 h desconta os pontos)."
        ),
        "next_channel_btn": "⏭ Próximo canal",
        "turbo_claimed_ok": (
            "✅ Entrada registrada em **{count}** canal(is)/grupo(s) no Turbo.\n"
            "Revisado em 24 h e pago automaticamente se permanecer."
        ),
        "turbo_none_found": "Nenhuma nova entrada no Turbo. Entre primeiro e verifique.",
        "turbo_refresh_btn": "⚡ Atualizar Turbo",
        "create_title": (
            "🚀 **Impulsionar seu canal ou grupo**\n\n"
            "💎 Saldo atual: `{bal}` pts\n"
            "🔒 Entrada obrigatória: `{forced_pts}` pts/membro\n"
            "📺 Entrada lenta: `{slow_pts}` pts/membro\n\n"
            "Escolha o tipo de campanha:"
        ),
        "mode_forced_btn": "🔒 Obrigatória ({pts} pts/membro)",
        "mode_slow_btn": "📺 Lenta ({pts} pts/membro)",
        "mode_forced_ar": "Obrigatória",
        "mode_slow_ar": "Lenta",
        "ask_chat_username": (
            "➕ **Criar campanha ({mode_label})**\n\n"
            "💎 Recompensa por membro: `{reward}` pts\n"
            "Envie o @username público do canal ou grupo.\n\n"
            "O bot deve ser admin lá. Envie /cancel para cancelar."
        ),
        "no_campaigns_yet": "📋 Você ainda não tem campanhas.",
        "my_campaigns_header": "📋 **Minhas campanhas**\n",
        "mode_short_forced": "Obrig.",
        "mode_short_slow": "Lenta",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Status: `{status}` | Membros: `{paid}/{target}` | Restante: `{rem}` pts"
        ),
        "send_valid_text": "Envie um texto válido ou /cancel para cancelar.",
        "invalid_username_fmt": "Formato inválido. Envie um @username público como @mychannel.",
        "chat_not_found": "Canal/grupo não encontrado. Verifique se é público.",
        "not_channel_or_group": "Este @username não é canal nem grupo.",
        "must_be_public": "O canal ou grupo deve ser público com @username.",
        "bot_must_be_admin": "Adicione o bot como admin no canal/grupo e reenvie.",
        "ask_target_count": "Quantos membros impulsionar? Envie um inteiro de 1 a 100000.",
        "invalid_target_num": "Envie um número inteiro positivo até 100000.",
        "flow_expired": "Sessão expirada, comece novamente.",
        "budget_too_high": "Orçamento muito alto. Reduza a quantidade de membros.",
        "insufficient_balance": (
            "❌ **Pontos insuficientes**\n\n"
            "• Custo para `{target}` membros × `{reward}` pts = `{budget}` pts.\n"
            "• Saldo atual: `{balance}` pts (faltam `{shortage}` pts).\n\n"
            "⭐ Você pode **recarregar com Stars ou Cripto** para impulsionar, ou falar com o dono "
            "{contact} ou o desenvolvedor no bot."
        ),
        "campaign_created": (
            "✅ Campanha `#{cid}` registrada.\n\n"
            "• Meta de membros: `{target}`\n"
            "• Recompensa / membro: `{reward}`\n"
            "• Reservado: `{budget}` pts\n"
            "• Saldo restante: `{balance}` pts\n\n"
            "Aguardando aprovação do admin."
        ),
    },
    "fa": {
        "banned": "🚫 حساب شما برای استفاده از ربات مسدود شده است.",
        "maintenance": "🛠 ربات در حال حاضر در حالت تعمیر و نگهداری است.",
        "membership_create_req": "پیش از ایجاد حمایت، عضویت‌های اجباری را کامل کنید.",
        "membership_api_err_create": " بررسی عضویت حداقل یک مورد ناموفق بود؛ به مدیر اطلاع دهید.",
        "membership_api_err": "بررسی عضویت ناموفق بود؛ به مدیر اطلاع دهید.",
        "membership_req": "ابتدا در کانال و گروه ربات عضو شوید.",
        "forced_channels": "🔒 برای ادامه، لطفاً در کانال‌های زیر عضو شوید:",
        "check_subs_btn": "✅ بررسی عضویت‌ها",
        "unable_continue": "امکان ادامه درخواست وجود ندارد.",
        "unable_create": "امکان ادامه ایجاد حمایت وجود ندارد.",
        "refresh_btn": "🔄 بروزرسانی",
        "home_btn": "🏠 منوی اصلی",
        "no_channels": "در حال حاضر کانالی موجود نیست ⏳",
        "open_chat_btn": "📺 باز کردن کانال / گروه",
        "verify_btn": "✅ بررسی",
        "next_skip_btn": "⏭ بعدی / رد کردن",
        "report_btn": "🚩 گزارش",
        "slow_title": "💫 **کسب امتیاز — عضویت عادی**\n\n",
        "entity_label": "📺 مقصد: **{title}**\n",
        "reward_label": "✨ پاداش: **+{reward}** امتیاز\n",
        "progress_label": "📊 پیشرفت: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**مراحل:**\n"
            "1️⃣ لینک را باز کرده و عضو کانال یا گروه شوید.\n"
            "2️⃣ دکمه **بررسی** یا **بعدی / رد کردن** را بزنید.\n\n"
        ),
        "balance_line": "💎 موجودی: `{bal}` امتیاز",
        "turbo_title": "⚡ **عضویت سریع (توربو)**\n\n",
        "turbo_channels": "📺 تعداد کانال‌ها: `{count}`\n",
        "turbo_total_reward": "✨ مجموع پاداش: `+{total}` امتیاز\n\n",
        "turbo_steps": (
            "**مراحل:**\n"
            "1️⃣ در کانال‌ها و گروه‌های زیر عضو شوید.\n"
            "2️⃣ دکمه **بررسی عضویت‌ها** را بزنید.\n\n"
        ),
        "earn_hub_body": (
            "💎 **موجودی:** `{bal}` امتیاز\n\n"
            "روش کسب امتیاز را انتخاب کنید 👇\n\n"
            "📺 **کانال‌ها** — عضویت عادی (`+{slow_rew}` امتیاز برای هر مورد)\n"
            "⚡ **توربو** — سریع تا ۱۰ کانال/گروه هم‌زمان\n"
            "👥 **دعوت دوستان** — `+{ref_rew}` امتیاز برای هر دوست فعال"
        ),
        "earn_channels_btn": "📺 کانال‌ها",
        "earn_turbo_btn": "⚡ توربو",
        "earn_invite_btn": "👥 دعوت دوستان",
        "campaign_unavailable": "این حمایت دیگر فعال نیست.",
        "self_campaign_err": "نمی‌توانید حمایت خودتان را انجام دهید.",
        "not_joined_yet": "عضویت شما هنوز ثبت نشده است. ابتدا عضو شوید و سپس بررسی یا بعدی را بزنید.",
        "claim_already_or_full": "این مورد قبلاً ثبت شده یا ظرفیت تکمیل شده است.",
        "next_btn": "⏭ بعدی",
        "claim_recorded": (
            "✅ عضویت شما تأیید و ثبت شد.\n"
            "پاداش پس از ۲۴ ساعت در صورت ماندن واریز می‌شود (خروج قبل از ۲۴ ساعت باعث کسر امتیاز می‌شود)."
        ),
        "next_channel_btn": "⏭ کانال بعدی",
        "turbo_claimed_ok": (
            "✅ عضویت شما در **{count}** کانال/گروه در توربو ثبت شد.\n"
            "پاداش‌ها ظرف ۲۴ ساعت بررسی و در صورت ماندن واریز می‌شوند."
        ),
        "turbo_none_found": "عضویت جدیدی در توربو یافت نشد. ابتدا عضو شوید و دوباره بررسی کنید.",
        "turbo_refresh_btn": "⚡ بروزرسانی توربو",
        "create_title": (
            "🚀 **حمایت از کانال یا گروه شما**\n\n"
            "💎 موجودی فعلی: `{bal}` امتیاز\n"
            "🔒 عضویت اجباری: `{forced_pts}` امتیاز/عضو\n"
            "📺 عضویت عادی: `{slow_pts}` امتیاز/عضو\n\n"
            "نوع حمایت را انتخاب کنید:"
        ),
        "mode_forced_btn": "🔒 اجباری ({pts} امتیاز/عضو)",
        "mode_slow_btn": "📺 عادی ({pts} امتیاز/عضو)",
        "mode_forced_ar": "عضویت اجباری",
        "mode_slow_ar": "عضویت عادی",
        "ask_chat_username": (
            "➕ **ایجاد حمایت ({mode_label})**\n\n"
            "💎 پاداش هر عضو: `{reward}` امتیاز\n"
            "آیدی عمومی کانال یا گروه را به این شکل بفرستید: `@username`\n\n"
            "ربات باید ادمین باشد. برای لغو /cancel بفرستید."
        ),
        "no_campaigns_yet": "📋 شما هنوز هیچ حمایت فعالی ثبت نکرده‌اید.",
        "my_campaigns_header": "📋 **حمایت‌های من**\n",
        "mode_short_forced": "اجباری",
        "mode_short_slow": "عادی",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  وضعیت: `{status}` | اعضا: `{paid}/{target}` | باقی‌مانده: `{rem}` امتیاز"
        ),
        "send_valid_text": "متن معتبر بفرستید یا برای لغو /cancel بزنید.",
        "invalid_username_fmt": "فرمت نامعتبر است. آیدی عمومی مانند @mychannel بفرستید.",
        "chat_not_found": "کانال/گروه پیدا نشد. عمومی بودن آن را بررسی کنید.",
        "not_channel_or_group": "این شناسه کانال یا گروه نیست.",
        "must_be_public": "کانال یا گروه باید عمومی و دارای @username باشد.",
        "bot_must_be_admin": "ابتدا ربات را در کانال/گروه ادمین کنید و دوباره بفرستید.",
        "ask_target_count": "چند عضو نیاز دارید؟ عدد صحیح از ۱ تا ۱۰۰۰۰۰ بفرستید.",
        "invalid_target_num": "عدد صحیح مثبت تا ۱۰۰۰۰۰ بفرستید.",
        "flow_expired": "مهلت ثبت تمام شد، از نو شروع کنید.",
        "budget_too_high": "بودجه بسیار زیاد است. تعداد اعضا را کمتر کنید.",
        "insufficient_balance": (
            "❌ **امتیاز کافی نیست**\n\n"
            "• هزینه برای `{target}` عضو × `{reward}` امتیاز = `{budget}` امتیاز.\n"
            "• موجودی فعلی: `{balance}` امتیاز (`{shortage}` امتیاز کم دارید).\n\n"
            "⭐ می‌توانید برای حمایت **با Stars یا ارز دیجیتال شارژ کنید** یا با مالک ربات "
            "{contact} یا توسعه‌دهنده ذکرشده در ربات تماس بگیرید."
        ),
        "campaign_created": (
            "✅ حمایت شماره `#{cid}` با موفقیت ثبت شد.\n\n"
            "• تعداد اعضای درخواستی: `{target}`\n"
            "• پاداش هر عضو: `{reward}`\n"
            "• مبلغ مسدودشده: `{budget}` امتیاز\n"
            "• موجودی باقیمانده: `{balance}` امتیاز\n\n"
            "در انتظار تأیید مدیر برای فعال‌سازی است."
        ),
    },
    "de": {
        "banned": "🚫 Ihr Konto ist für die Nutzung des Bots gesperrt.",
        "maintenance": "🛠 Der Bot befindet sich derzeit in Wartung.",
        "membership_create_req": "Schließen Sie Pflicht-Abos ab, bevor Sie eine Kampagne erstellen.",
        "membership_api_err_create": " Mindestens ein Abo konnte nicht geprüft werden; Admin informieren.",
        "membership_api_err": "Abo konnte nicht geprüft werden; Admin informieren.",
        "membership_req": "Treten Sie zuerst dem Kanal und der Gruppe des Bots bei.",
        "forced_channels": "🔒 Um fortzufahren, treten Sie bitte folgenden Kanälen bei:",
        "check_subs_btn": "✅ Abos überprüfen",
        "unable_continue": "Anfrage konnte nicht fortgesetzt werden.",
        "unable_create": "Kampagnenerstellung nicht möglich.",
        "refresh_btn": "🔄 Aktualisieren",
        "home_btn": "🏠 Hauptmenü",
        "no_channels": "Derzeit keine Kanäle verfügbar ⏳",
        "open_chat_btn": "📺 Kanal / Gruppe öffnen",
        "verify_btn": "✅ Prüfen",
        "next_skip_btn": "⏭ Weiter / Überspringen",
        "report_btn": "🚩 Melden",
        "slow_title": "💫 **Punkte sammeln — Langsamer Beitritt**\n\n",
        "entity_label": "📺 Ziel: **{title}**\n",
        "reward_label": "✨ Belohnung: **+{reward}** Pkt.\n",
        "progress_label": "📊 Fortschritt: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**Schritte:**\n"
            "1️⃣ Link öffnen und Kanal oder Gruppe beitreten.\n"
            "2️⃣ **Prüfen** oder **Weiter / Überspringen** drücken.\n\n"
        ),
        "balance_line": "💎 Guthaben: `{bal}` Pkt.",
        "turbo_title": "⚡ **Schneller Beitritt (Turbo)**\n\n",
        "turbo_channels": "📺 Kanäle: `{count}`\n",
        "turbo_total_reward": "✨ Gesamtlohnung: `+{total}` Pkt.\n\n",
        "turbo_steps": (
            "**Schritte:**\n"
            "1️⃣ Treten Sie den Kanälen und Gruppen unten bei.\n"
            "2️⃣ Drücken Sie **Abos überprüfen**.\n\n"
        ),
        "earn_hub_body": (
            "💎 **Guthaben:** `{bal}` Pkt.\n\n"
            "Wählen Sie eine Option zum Punktesammeln 👇\n\n"
            "📺 **Kanäle** — langsamer Beitritt (`+{slow_rew}` Pkt./Ziel)\n"
            "⚡ **Turbo** — schnell bis zu 10 Kanäle/Gruppen\n"
            "👥 **Freunde einladen** — `+{ref_rew}` Pkt./aktivem Freund"
        ),
        "earn_channels_btn": "📺 Kanäle",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 Freunde einladen",
        "campaign_unavailable": "Diese Kampagne ist nicht mehr verfügbar.",
        "self_campaign_err": "Sie können Ihre eigene Kampagne nicht abschließen.",
        "not_joined_yet": "Beitritt noch nicht erkannt. Zuerst beitreten, dann Prüfen oder Weiter.",
        "claim_already_or_full": "Aufgabe bereits beansprucht oder Ziel erreicht.",
        "next_btn": "⏭ Weiter",
        "claim_recorded": (
            "✅ Beitritt geprüft und Teilnahme gespeichert.\n"
            "Auszahlung nach 24 Std. bei Verbleib (Austritt <24 Std. zieht Punkte ab)."
        ),
        "next_channel_btn": "⏭ Nächster Kanal",
        "turbo_claimed_ok": (
            "✅ Beitritt in **{count}** Kanal/Kanälen/Gruppe(n) im Turbo erfasst.\n"
            "Wird in 24 Std. geprüft und automatisch gutgeschrieben."
        ),
        "turbo_none_found": "Keine neuen Turbo-Beitritte erkannt. Zuerst beitreten und prüfen.",
        "turbo_refresh_btn": "⚡ Turbo aktualisieren",
        "create_title": (
            "🚀 **Kanal oder Gruppe fördern**\n\n"
            "💎 Aktuelles Guthaben: `{bal}` Pkt.\n"
            "🔒 Pflicht-Beitritt: `{forced_pts}` Pkt./Mitglied\n"
            "📺 Langsamer Beitritt: `{slow_pts}` Pkt./Mitglied\n\n"
            "Kampagnentyp wählen:"
        ),
        "mode_forced_btn": "🔒 Pflicht ({pts} Pkt./Mitglied)",
        "mode_slow_btn": "📺 Langsam ({pts} Pkt./Mitglied)",
        "mode_forced_ar": "Pflicht-Beitritt",
        "mode_slow_ar": "Langsamer Beitritt",
        "ask_chat_username": (
            "➕ **Kampagne erstellen ({mode_label})**\n\n"
            "💎 Belohnung pro Mitglied: `{reward}` Pkt.\n"
            "Senden Sie den öffentlichen @username so: `@username`\n\n"
            "Der Bot muss dort Admin sein. /cancel zum Abbrechen."
        ),
        "no_campaigns_yet": "📋 Sie haben noch keine Kampagnen.",
        "my_campaigns_header": "📋 **Meine Kampagnen**\n",
        "mode_short_forced": "Pflicht",
        "mode_short_slow": "Langsam",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  Status: `{status}` | Mitglieder: `{paid}/{target}` | Offen: `{rem}` Pkt."
        ),
        "send_valid_text": "Senden Sie gültigen Text oder /cancel zum Abbrechen.",
        "invalid_username_fmt": "Ungültiges Format. Senden Sie einen öffentlichen @username wie @mychannel.",
        "chat_not_found": "Kanal/Gruppe nicht gefunden. Prüfen Sie, ob öffentlich.",
        "not_channel_or_group": "Dieser Username ist weder Kanal noch Gruppe.",
        "must_be_public": "Kanal oder Gruppe muss öffentlich sein und @username haben.",
        "bot_must_be_admin": "Fügen Sie den Bot zuerst als Admin hinzu und senden Sie erneut.",
        "ask_target_count": "Wie viele Mitglieder fördern? Ganze Zahl von 1 bis 100000 senden.",
        "invalid_target_num": "Senden Sie eine positive ganze Zahl bis 100000.",
        "flow_expired": "Vorgang abgelaufen, bitte neu starten.",
        "budget_too_high": "Budget zu hoch. Verringern Sie die Mitgliederzahl.",
        "insufficient_balance": (
            "❌ **Nicht genügend Punkte**\n\n"
            "• Benötigt für `{target}` Mitglieder × `{reward}` Pkt. = `{budget}` Pkt.\n"
            "• Aktuelles Guthaben: `{balance}` Pkt. (es fehlen `{shortage}` Pkt.).\n\n"
            "⭐ Sie können **über Stars oder Krypto aufladen** oder den Inhaber "
            "{contact} bzw. den Entwickler im Bot kontaktieren."
        ),
        "campaign_created": (
            "✅ Kampagne `#{cid}` erstellt.\n\n"
            "• Zielmitglieder: `{target}`\n"
            "• Belohnung / Mitglied: `{reward}`\n"
            "• Reserviert: `{budget}` Pkt.\n"
            "• Verbleibendes Guthaben: `{balance}` Pkt.\n\n"
            "Wartet auf Admin-Freigabe."
        ),
    },
    "zh": {
        "banned": "🚫 您的账号已被禁止使用本机器人。",
        "maintenance": "🛠 机器人目前正在维护中。",
        "membership_create_req": "创建推广前请先完成必选频道/群组订阅。",
        "membership_api_err_create": " 无法验证至少一个订阅，请联系管理员。",
        "membership_api_err": "无法验证订阅，请联系管理员。",
        "membership_req": "请先加入机器人的频道和群组。",
        "forced_channels": "🔒 请先加入以下频道以继续：",
        "check_subs_btn": "✅ 验证订阅",
        "unable_continue": "无法继续处理请求。",
        "unable_create": "无法继续创建推广。",
        "refresh_btn": "🔄 刷新",
        "home_btn": "🏠 返回主菜单",
        "no_channels": "当前暂无可用频道，请稍后再试 ⏳",
        "open_chat_btn": "📺 打开频道 / 群组",
        "verify_btn": "✅ 验证",
        "next_skip_btn": "⏭ 下一个 / 跳过",
        "report_btn": "🚩 举报",
        "slow_title": "💫 **赚取积分 — 慢速加入**\n\n",
        "entity_label": "📺 目标：**{title}**\n",
        "reward_label": "✨ 奖励：**+{reward}** 积分\n",
        "progress_label": "📊 进度：`{paid}/{target}`\n\n",
        "slow_steps": (
            "**步骤：**\n"
            "1️⃣ 打开链接并加入频道或群组。\n"
            "2️⃣ 点击 **验证** 领取积分，或点击 **下一个 / 跳过**。\n\n"
        ),
        "balance_line": "💎 余额：`{bal}` 积分",
        "turbo_title": "⚡ **极速加入 (Turbo)**\n\n",
        "turbo_channels": "📺 频道数：`{count}`\n",
        "turbo_total_reward": "✨ 总奖励：`+{total}` 积分\n\n",
        "turbo_steps": (
            "**步骤：**\n"
            "1️⃣ 加入下方频道和群组。\n"
            "2️⃣ 点击 **验证订阅** 一次性领取。\n\n"
        ),
        "earn_hub_body": (
            "💎 **余额：** `{bal}` 积分\n\n"
            "选择赚取积分的方式 👇\n\n"
            "📺 **频道** — 慢速加入（每个目标 `+{slow_rew}` 积分）\n"
            "⚡ **Turbo** — 极速加入，一次最多 10 个频道/群组\n"
            "👥 **邀请好友** — 每位有效好友 `+{ref_rew}` 积分"
        ),
        "earn_channels_btn": "📺 频道",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 邀请好友",
        "campaign_unavailable": "该推广已不可用。",
        "self_campaign_err": "不能完成自己的推广任务。",
        "not_joined_yet": "尚未检测到您的加入，请先加入频道/群组再点击验证或下一个。",
        "claim_already_or_full": "该任务已领取或目标人数已满。",
        "next_btn": "⏭ 下一个",
        "claim_recorded": (
            "✅ 已确认加入并记录参与。\n"
            "保持加入 24 小时后发放奖励（24 小时内退出将扣除加入奖励）。"
        ),
        "next_channel_btn": "⏭ 下一个频道",
        "turbo_claimed_ok": (
            "✅ 已记录在 Turbo 中加入 **{count}** 个频道/群组。\n"
            "24 小时内复核并在保持加入时自动发放。"
        ),
        "turbo_none_found": "未检测到新的 Turbo 加入，请先加入频道后再验证。",
        "turbo_refresh_btn": "⚡ 刷新 Turbo",
        "create_title": (
            "🚀 **推广您的频道或群组**\n\n"
            "💎 当前余额：`{bal}` 积分\n"
            "🔒 强制加入单价：`{forced_pts}` 积分/人\n"
            "📺 慢速加入单价：`{slow_pts}` 积分/人\n\n"
            "请选择推广类型："
        ),
        "mode_forced_btn": "🔒 强制加入 ({pts} 积分/人)",
        "mode_slow_btn": "📺 慢速加入 ({pts} 积分/人)",
        "mode_forced_ar": "强制加入",
        "mode_slow_ar": "慢速加入",
        "ask_chat_username": (
            "➕ **创建推广（{mode_label}）**\n\n"
            "💎 每人奖励：`{reward}` 积分\n"
            "请发送公开频道或群组的用户名，格式：`@username`\n\n"
            "机器人必须为管理员，发送 /cancel 取消。"
        ),
        "no_campaigns_yet": "📋 您还没有任何推广活动。",
        "my_campaigns_header": "📋 **我的推广**\n",
        "mode_short_forced": "强制",
        "mode_short_slow": "慢速",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  状态：`{status}` | 成员：`{paid}/{target}` | 剩余：`{rem}` 积分"
        ),
        "send_valid_text": "请发送有效文本或输入 /cancel 取消。",
        "invalid_username_fmt": "格式无效，请发送公开用户名如 @mychannel。",
        "chat_not_found": "未找到该频道/群组，请确认其为公开状态。",
        "not_channel_or_group": "该用户名不是频道或群组。",
        "must_be_public": "频道或群组必须为公开状态且拥有 @username。",
        "bot_must_be_admin": "请先将机器人设为该频道/群组管理员，然后重新发送用户名。",
        "ask_target_count": "需要推广多少名成员？请输入 1 到 100000 之间的整数。",
        "invalid_target_num": "请输入不超过 100000 的正整数。",
        "flow_expired": "推广设置已超时，请重新开始。",
        "budget_too_high": "推广预算过高，请减少目标人数。",
        "insufficient_balance": (
            "❌ **积分不足**\n\n"
            "• `{target}` 人 × `{reward}` 积分 = 需要 `{budget}` 积分。\n"
            "• 当前余额：`{balance}` 积分（还差 `{shortage}` 积分）。\n\n"
            "⭐ 您可通过 **Stars 或加密货币充值** 进行推广，或联系机器人所有者 "
            "{contact} 或机器人内标明的开发者。"
        ),
        "campaign_created": (
            "✅ 推广 `#{cid}` 已成功提交。\n\n"
            "• 目标人数：`{target}`\n"
            "• 每人奖励：`{reward}`\n"
            "• 已冻结预算：`{budget}` 积分\n"
            "• 剩余余额：`{balance}` 积分\n\n"
            "正在等待管理员审核，通过后生效。"
        ),
    },
    "ko": {
        "banned": "🚫 봇 사용이 제한된 계정입니다.",
        "maintenance": "🛠 현재 봇 점검 중입니다.",
        "membership_create_req": "캠페인을 만들기 전에 필수 채널/그룹 가입을 완료하세요.",
        "membership_api_err_create": " 일부 가입 여부를 확인하지 못했습니다. 관리자에게 문의하세요.",
        "membership_api_err": "가입 여부를 확인하지 못했습니다. 관리자에게 문의하세요.",
        "membership_req": "먼저 봇 채널과 그룹에 가입해 주세요.",
        "forced_channels": "🔒 계속하려면 아래 채널에 가입해 주세요:",
        "check_subs_btn": "✅ 가입 확인",
        "unable_continue": "요청을 계속할 수 없습니다.",
        "unable_create": "캠페인 생성을 계속할 수 없습니다.",
        "refresh_btn": "🔄 새로고침",
        "home_btn": "🏠 메인 메뉴",
        "no_channels": "현재 이용 가능한 채널이 없습니다. 나중에 다시 시도하세요 ⏳",
        "open_chat_btn": "📺 채널 / 그룹 열기",
        "verify_btn": "✅ 확인",
        "next_skip_btn": "⏭ 다음 / 건너뛰기",
        "report_btn": "🚩 신고",
        "slow_title": "💫 **포인트 적립 — 일반 참여**\n\n",
        "entity_label": "📺 대상: **{title}**\n",
        "reward_label": "✨ 보상: **+{reward}** P\n",
        "progress_label": "📊 진행: `{paid}/{target}`\n\n",
        "slow_steps": (
            "**단계:**\n"
            "1️⃣ 링크를 열고 채널 또는 그룹에 가입하세요.\n"
            "2️⃣ **확인**을 눌러 포인트를 받거나 **다음 / 건너뛰기**를 누르세요.\n\n"
        ),
        "balance_line": "💎 잔액: `{bal}` P",
        "turbo_title": "⚡ **빠른 참여 (Turbo)**\n\n",
        "turbo_channels": "📺 채널 수: `{count}`\n",
        "turbo_total_reward": "✨ 총 보상: `+{total}` P\n\n",
        "turbo_steps": (
            "**단계:**\n"
            "1️⃣ 아래 채널과 그룹에 가입하세요.\n"
            "2️⃣ **가입 확인**을 눌러 한 번에 받으세요.\n\n"
        ),
        "earn_hub_body": (
            "💎 **잔액:** `{bal}` P\n\n"
            "포인트 적립 방법을 선택하세요 👇\n\n"
            "📺 **채널** — 일반 참여 (대상당 `+{slow_rew}` P)\n"
            "⚡ **Turbo** — 한 번에 최대 10개 채널/그룹 빠르게 참여\n"
            "👥 **친구 초대** — 활성 친구당 `+{ref_rew}` P"
        ),
        "earn_channels_btn": "📺 채널",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 친구 초대",
        "campaign_unavailable": "이 캠페인은 더 이상 이용할 수 없습니다.",
        "self_campaign_err": "본인의 캠페인은 직접 수행할 수 없습니다.",
        "not_joined_yet": "가입이 확인되지 않았습니다. 먼저 가입한 뒤 확인 또는 다음을 누르세요.",
        "claim_already_or_full": "이미 완료한 미션이거나 목표 인원이 가득 찼습니다.",
        "next_btn": "⏭ 다음",
        "claim_recorded": (
            "✅ 가입이 확인되어 참여가 기록되었습니다.\n"
            "24시간 유지 시 보상이 지급됩니다(24시간 내 퇴장 시 보상 포인트 차감)."
        ),
        "next_channel_btn": "⏭ 다음 채널",
        "turbo_claimed_ok": (
            "✅ Turbo에서 **{count}**개 채널/그룹 참여가 기록되었습니다.\n"
            "24시간 내 확인 후 유지 시 자동 지급됩니다."
        ),
        "turbo_none_found": "새 Turbo 참여가 확인되지 않았습니다. 먼저 가입 후 다시 확인하세요.",
        "turbo_refresh_btn": "⚡ Turbo 새로고침",
        "create_title": (
            "🚀 **채널 또는 그룹 홍보 캠페인**\n\n"
            "💎 현재 잔액: `{bal}` P\n"
            "🔒 필수 가입 보상: `{forced_pts}` P/명\n"
            "📺 일반 참여 보상: `{slow_pts}` P/명\n\n"
            "캠페인 유형을 선택하세요:"
        ),
        "mode_forced_btn": "🔒 필수 가입 ({pts} P/명)",
        "mode_slow_btn": "📺 일반 참여 ({pts} P/명)",
        "mode_forced_ar": "필수 가입",
        "mode_slow_ar": "일반 참여",
        "ask_chat_username": (
            "➕ **캠페인 생성 ({mode_label})**\n\n"
            "💎 인당 보상: `{reward}` P\n"
            "공개 채널 또는 그룹 사용자명을 `@username` 형식으로 보내세요.\n\n"
            "봇이 관리자여야 하며, 취소하려면 /cancel 을 입력하세요."
        ),
        "no_campaigns_yet": "📋 아직 등록된 캠페인이 없습니다.",
        "my_campaigns_header": "📋 **내 캠페인**\n",
        "mode_short_forced": "필수",
        "mode_short_slow": "일반",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  상태: `{status}` | 인원: `{paid}/{target}` | 잔여: `{rem}` P"
        ),
        "send_valid_text": "올바른 텍스트를 보내거나 /cancel 로 취소하세요.",
        "invalid_username_fmt": "형식이 올바르지 않습니다. @mychannel 같은 공개 사용자명을 보내세요.",
        "chat_not_found": "채널/그룹을 찾을 수 없습니다. 공개 상태인지 확인하세요.",
        "not_channel_or_group": "해당 사용자명은 채널 또는 그룹이 아닙니다.",
        "must_be_public": "공개 채널/그룹이어야 하며 @username이 있어야 합니다.",
        "bot_must_be_admin": "먼저 봇을 채널/그룹 관리자로 추가한 뒤 다시 보내세요.",
        "ask_target_count": "몇 명의 회원을 모집할까요? 1~100000 사이의 정수를 입력하세요.",
        "invalid_target_num": "100000 이하의 양의 정수를 입력하세요.",
        "flow_expired": "설정 시간이 만료되었습니다. 다시 시작하세요.",
        "budget_too_high": "예산이 너무 큽니다. 목표 인원을 줄여주세요.",
        "insufficient_balance": (
            "❌ **포인트 부족**\n\n"
            "• `{target}`명 × `{reward}` P = `{budget}` P 필요.\n"
            "• 현재 잔액: `{balance}` P (`{shortage}` P 부족).\n\n"
            "⭐ **Stars 또는 암호화폐로 충전**하여 캠페인을 진행하거나 봇 소유자 "
            "{contact} 또는 봇에 안내된 개발자에게 문의하세요."
        ),
        "campaign_created": (
            "✅ 캠페인 `#{cid}`가 등록되었습니다.\n\n"
            "• 목표 인원: `{target}`\n"
            "• 인당 보상: `{reward}`\n"
            "• 예치 금액: `{budget}` P\n"
            "• 남은 잔액: `{balance}` P\n\n"
            "관리자 승인 후 활성화됩니다."
        ),
    },
    "ja": {
        "banned": "🚫 このBotの利用は制限されています。",
        "maintenance": "🛠 現在Botはメンテナンス中です。",
        "membership_create_req": "キャンペーン作成の前に必須チャンネル/グループへの参加を完了してください。",
        "membership_api_err_create": " 一部の参加状況を確認できませんでした。管理者にお知らせください。",
        "membership_api_err": "参加状況を確認できませんでした。管理者にお知らせください。",
        "membership_req": "先にBotのチャンネルとグループに参加してください。",
        "forced_channels": "🔒 続行するには以下のチャンネルに参加してください：",
        "check_subs_btn": "✅ 参加を確認",
        "unable_continue": "処理を続行できません。",
        "unable_create": "キャンペーン作成を続行できません。",
        "refresh_btn": "🔄 更新",
        "home_btn": "🏠 メインメニュー",
        "no_channels": "現在利用可能なチャンネルはありません。後ほどお試しください ⏳",
        "open_chat_btn": "📺 チャンネル / グループを開く",
        "verify_btn": "✅ 確認",
        "next_skip_btn": "⏭ 次へ / スキップ",
        "report_btn": "🚩 報告",
        "slow_title": "💫 **ポイント獲得 — 通常参加**\n\n",
        "entity_label": "📺 対象：**{title}**\n",
        "reward_label": "✨ 報酬：**+{reward}** pt\n",
        "progress_label": "📊 進捗：`{paid}/{target}`\n\n",
        "slow_steps": (
            "**手順：**\n"
            "1️⃣ リンクを開いてチャンネルまたはグループに参加します。\n"
            "2️⃣ **確認**でポイントを受け取るか、**次へ / スキップ**を押します。\n\n"
        ),
        "balance_line": "💎 残高：`{bal}` pt",
        "turbo_title": "⚡ **高速参加 (Turbo)**\n\n",
        "turbo_channels": "📺 チャンネル数：`{count}`\n",
        "turbo_total_reward": "✨ 合計報酬：`+{total}` pt\n\n",
        "turbo_steps": (
            "**手順：**\n"
            "1️⃣ 下のチャンネルとグループに参加します。\n"
            "2️⃣ **参加を確認**を押してまとめて受け取ります。\n\n"
        ),
        "earn_hub_body": (
            "💎 **残高：** `{bal}` pt\n\n"
            "ポイント獲得方法を選択してください 👇\n\n"
            "📺 **チャンネル** — 通常参加（1件あたり `+{slow_rew}` pt）\n"
            "⚡ **Turbo** — 最大10チャンネル/グループへ高速参加\n"
            "👥 **友達招待** — 有効な友達1人につき `+{ref_rew}` pt"
        ),
        "earn_channels_btn": "📺 チャンネル",
        "earn_turbo_btn": "⚡ Turbo",
        "earn_invite_btn": "👥 友達招待",
        "campaign_unavailable": "このキャンペーンは利用できなくなりました。",
        "self_campaign_err": "自分のキャンペーンは完了できません。",
        "not_joined_yet": "参加が確認できません。先にチャンネル/グループに参加してから確認または次へを押してください。",
        "claim_already_or_full": "すでに申請済みか、目標人数に達しています。",
        "next_btn": "⏭ 次へ",
        "claim_recorded": (
            "✅ 参加を確認し、記録しました。\n"
            "24時間参加を維持すると報酬が支払われます（24時間以内の退出は報酬が減算されます）。"
        ),
        "next_channel_btn": "⏭ 次のチャンネル",
        "turbo_claimed_ok": (
            "✅ Turboで **{count}** 件のチャンネル/グループ参加を記録しました。\n"
            "24時間以内に確認され、維持されている場合に自動支給されます。"
        ),
        "turbo_none_found": "新しいTurbo参加は見つかりませんでした。先にチャンネルに参加して再確認してください。",
        "turbo_refresh_btn": "⚡ Turboを更新",
        "create_title": (
            "🚀 **チャンネルまたはグループの宣伝**\n\n"
            "💎 現在の残高：`{bal}` pt\n"
            "🔒 必須参加単価：`{forced_pts}` pt/人\n"
            "📺 通常参加単価：`{slow_pts}` pt/人\n\n"
            "キャンペーン種別を選択してください："
        ),
        "mode_forced_btn": "🔒 必須参加 ({pts} pt/人)",
        "mode_slow_btn": "📺 通常参加 ({pts} pt/人)",
        "mode_forced_ar": "必須参加",
        "mode_slow_ar": "通常参加",
        "ask_chat_username": (
            "➕ **キャンペーン作成（{mode_label}）**\n\n"
            "💎 1人あたりの報酬：`{reward}` pt\n"
            "公開チャンネルまたはグループのユーザー名を `@username` 形式で送信してください。\n\n"
            "Botが管理者である必要があります。中止するには /cancel を送信してください。"
        ),
        "no_campaigns_yet": "📋 まだキャンペーンがありません。",
        "my_campaigns_header": "📋 **マイキャンペーン**\n",
        "mode_short_forced": "必須",
        "mode_short_slow": "通常",
        "campaign_item_line": (
            "• **#{cid}** ({title}) — {mode_txt}\n"
            "  状態：`{status}` | 人数：`{paid}/{target}` | 残り：`{rem}` pt"
        ),
        "send_valid_text": "有効なテキストを送信するか、/cancel で中止してください。",
        "invalid_username_fmt": "形式が正しくありません。@mychannel のような公開ユーザー名を送信してください。",
        "chat_not_found": "チャンネル/グループが見つかりません。公開設定を確認してください。",
        "not_channel_or_group": "このユーザー名はチャンネルまたはグループではありません。",
        "must_be_public": "公開チャンネル/グループであり、@username が必要です。",
        "bot_must_be_admin": "先にBotをチャンネル/グループの管理者に追加してから再送信してください。",
        "ask_target_count": "何人集めますか？1〜100000の整数を送信してください。",
        "invalid_target_num": "100000以下の正の整数を送信してください。",
        "flow_expired": "設定がタイムアウトしました。最初からやり直してください。",
        "budget_too_high": "予算が高すぎます。目標人数を減らしてください。",
        "insufficient_balance": (
            "❌ **ポイント不足**\n\n"
            "• `{target}` 人 × `{reward}` pt = `{budget}` pt が必要です。\n"
            "• 現在の残高：`{balance}` pt（`{shortage}` pt 不足）。\n\n"
            "⭐ **Stars または暗号資産でチャージ**して宣伝するか、Botオーナー "
            "{contact} またはBot内に記載の開発者へお問い合わせください。"
        ),
        "campaign_created": (
            "✅ キャンペーン `#{cid}` を登録しました。\n\n"
            "• 目標人数：`{target}`\n"
            "• 1人あたりの報酬：`{reward}`\n"
            "• 確保済みポイント：`{budget}` pt\n"
            "• 残り残高：`{balance}` pt\n\n"
            "管理者の承認後に有効化されます。"
        ),
    },
}


def resolve_user_lang(language_code: str | None) -> str:
    if not language_code:
        return "ar"
    code = language_code.strip().lower().replace("_", "-")
    base = code.split("-", 1)[0]
    if base in SUPPORTED_LANGUAGES:
        return base
    return "ar"


def _get_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    cached = context.user_data.get("lang")
    if isinstance(cached, str) and cached in TRANSLATIONS:
        return cached
    tg_user = update.effective_user
    lang = resolve_user_lang(tg_user.language_code if tg_user else None)
    context.user_data["lang"] = lang
    return lang


def tr(lang: str, key: str, **kwargs: object) -> str:
    pack = TRANSLATIONS.get(lang) or TRANSLATIONS["ar"]
    template = pack.get(key) or TRANSLATIONS["ar"].get(key, "")
    if kwargs:
        try:
            return template.format(**kwargs)
        except KeyError:
            return template
    return template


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
    lang: str = "ar",
    *,
    maintenance_for_memberships: bool = False,
) -> tuple[bool, str | None, InlineKeyboardMarkup | None]:
    if await db.is_banned(user_id):
        return False, tr(lang, "banned"), None

    if admin_id is None or user_id != admin_id:
        if (await db.get_setting("maintenance", "0")) == "1":
            return False, tr(lang, "maintenance"), None

        ok, _, api_error = await check_user_memberships(user_id, context, db)
        if not ok:
            if maintenance_for_memberships:
                msg = tr(lang, "membership_create_req")
                if api_error:
                    msg += tr(lang, "membership_api_err_create")
            else:
                msg = tr(lang, "membership_api_err") if api_error else tr(lang, "membership_req")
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
            rows.append([InlineKeyboardButton(tr(lang, "check_subs_btn"), callback_data="membership:check")])
            return False, tr(lang, "forced_channels"), InlineKeyboardMarkup(rows)

    return True, None, None


async def _render_slow_channel_item(
    query,
    db: Database,
    user_id: int,
    index: int,
    lang: str = "ar",
) -> None:
    items = await db.list_available_campaigns_for_user(user_id, mode="slow", limit=25)
    back_rows = [
        [InlineKeyboardButton(tr(lang, "refresh_btn"), callback_data="campaigns:slow:0")],
        [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
    ]
    if not items:
        await _safe_edit(
            query,
            tr(lang, "no_channels"),
            reply_markup=InlineKeyboardMarkup(back_rows),
        )
        return

    safe_idx = index % len(items)
    campaign = items[safe_idx]
    next_idx = (safe_idx + 1) % len(items)

    buttons: list[list[InlineKeyboardButton]] = []
    if campaign.get("public_link") and str(campaign["public_link"]).startswith(("https://", "http://")):
        buttons.append([InlineKeyboardButton(tr(lang, "open_chat_btn"), url=campaign["public_link"])])
    buttons.append([
        InlineKeyboardButton(tr(lang, "verify_btn"), callback_data=f"campaigns:verify_slow:{campaign['campaign_id']}:{next_idx}"),
        InlineKeyboardButton(tr(lang, "next_skip_btn"), callback_data=f"campaigns:slow:{next_idx}"),
    ])
    buttons.append([InlineKeyboardButton(tr(lang, "report_btn"), callback_data=f"campaigns:report:{campaign['campaign_id']}:{next_idx}")])
    buttons.append([InlineKeyboardButton(tr(lang, "refresh_btn"), callback_data=f"campaigns:slow:{safe_idx}")])
    buttons.append([InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")])

    user_row = await db.get_user(user_id) or {}
    bal = int(user_row.get("balance") or 0)

    text = (
        tr(lang, "slow_title")
        + tr(lang, "entity_label", title=campaign["chat_title"])
        + tr(lang, "reward_label", reward=campaign["reward_per_member"])
        + tr(lang, "progress_label", paid=campaign["paid_members"], target=campaign["target_members"])
        + tr(lang, "slow_steps")
        + tr(lang, "balance_line", bal=bal)
    )
    await _safe_edit(query, text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(buttons))


async def _render_turbo_view(query, db: Database, user_id: int, lang: str = "ar") -> None:
    items = await db.list_available_campaigns_for_user(user_id, mode="slow", limit=10)
    back_rows = [
        [InlineKeyboardButton(tr(lang, "refresh_btn"), callback_data="campaigns:turbo")],
        [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
    ]
    if not items:
        await _safe_edit(
            query,
            tr(lang, "no_channels"),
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

    rows.append([InlineKeyboardButton(tr(lang, "check_subs_btn"), callback_data="campaigns:verify_turbo")])
    rows.append([InlineKeyboardButton(tr(lang, "refresh_btn"), callback_data="campaigns:turbo")])
    rows.append([InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")])

    text = (
        tr(lang, "turbo_title")
        + tr(lang, "turbo_channels", count=len(items))
        + tr(lang, "turbo_total_reward", total=total_reward)
        + tr(lang, "turbo_steps")
        + tr(lang, "balance_line", bal=bal)
    )
    await _safe_edit(query, text, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(rows))


async def campaign_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await _safe_answer(query)
    if not query or not query.from_user:
        return

    lang = _get_lang(update, context)
    user_id = query.from_user.id
    db: Database = context.application.bot_data["db"]
    data = query.data or ""
    admin_id = _get_admin_id(context)
    contact = _get_contact_username(context)

    allowed, denial_msg, denial_markup = await _check_access(user_id, admin_id, db, context, lang=lang)
    if not allowed:
        await _safe_edit(query, denial_msg or tr(lang, "unable_continue"), reply_markup=denial_markup)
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
        text = tr(lang, "earn_hub_body", bal=bal, slow_rew=slow_rew, ref_rew=ref_rew)
        markup = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(tr(lang, "earn_channels_btn"), callback_data="campaigns:slow:0"),
                InlineKeyboardButton(tr(lang, "earn_turbo_btn"), callback_data="campaigns:turbo"),
            ],
            [
                InlineKeyboardButton(tr(lang, "earn_invite_btn"), callback_data="user:referral"),
            ],
            [
                InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home"),
            ],
        ])
        await _safe_edit(query, text, parse_mode="Markdown", reply_markup=markup)
        return

    if data.startswith("campaigns:slow:"):
        try:
            idx = int(data.rsplit(":", 1)[1])
        except ValueError:
            idx = 0
        await _render_slow_channel_item(query, db, user_id, idx, lang=lang)
        return

    if data == "campaigns:turbo":
        await _render_turbo_view(query, db, user_id, lang=lang)
        return

    if data.startswith("campaigns:report:"):
        parts = data.split(":")
        next_idx = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        await _safe_answer(query)
        await _render_slow_channel_item(query, db, user_id, next_idx, lang=lang)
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
                tr(lang, "campaign_unavailable"),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")]]),
            )
            return

        if int(campaign["owner_id"]) == user_id:
            await _safe_edit(query, tr(lang, "self_campaign_err"))
            return

        is_m = await user_is_member(context, campaign["chat_id"], user_id)
        if is_m is not True:
            buttons = [
                [InlineKeyboardButton(tr(lang, "open_chat_btn"), url=campaign["public_link"])],
                [
                    InlineKeyboardButton(tr(lang, "verify_btn"), callback_data=f"campaigns:verify_slow:{campaign_id}:{next_idx}"),
                    InlineKeyboardButton(tr(lang, "next_skip_btn"), callback_data=f"campaigns:slow:{next_idx}"),
                ],
                [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
            ]
            await _safe_edit(
                query,
                tr(lang, "not_joined_yet"),
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return

        created = await db.create_claim(campaign_id, user_id)
        if not created:
            await _safe_edit(
                query,
                tr(lang, "claim_already_or_full"),
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton(tr(lang, "next_btn"), callback_data=f"campaigns:slow:{next_idx}")],
                    [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
                ]),
            )
            return

        await _safe_edit(
            query,
            tr(lang, "claim_recorded"),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(tr(lang, "next_channel_btn"), callback_data=f"campaigns:slow:{next_idx}")],
                [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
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
            tr(lang, "turbo_claimed_ok", count=claimed_count)
            if claimed_count > 0
            else tr(lang, "turbo_none_found")
        )
        await _safe_edit(
            query,
            msg_txt,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(tr(lang, "turbo_refresh_btn"), callback_data="campaigns:turbo")],
                [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
            ]),
        )
        return

    if data == "campaigns:create":
        forced_pts = await db.get_setting("forced_join_reward", "30")
        slow_pts = await db.get_setting("slow_join_reward", "20")
        user_row = await db.get_user(user_id) or {}
        bal = int(user_row.get("balance") or 0)

        text = tr(lang, "create_title", bal=bal, forced_pts=forced_pts, slow_pts=slow_pts)
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton(tr(lang, "mode_forced_btn", pts=forced_pts), callback_data="campaigns:pick_mode:forced")],
            [InlineKeyboardButton(tr(lang, "mode_slow_btn", pts=slow_pts), callback_data="campaigns:pick_mode:slow")],
            [InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")],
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
        mode_label = tr(lang, "mode_forced_ar") if mode == "forced" else tr(lang, "mode_slow_ar")

        await _safe_edit(
            query,
            tr(lang, "ask_chat_username", mode_label=mode_label, reward=fixed_reward),
            parse_mode="Markdown",
        )
        return

    if data == "campaigns:my":
        my_list = await db.list_user_campaigns(user_id, limit=10)
        if not my_list:
            await _safe_edit(
                query,
                tr(lang, "no_campaigns_yet"),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")]]),
            )
            return

        lines = [tr(lang, "my_campaigns_header")]
        for c in my_list:
            m_txt = tr(lang, "mode_short_forced") if c.get("campaign_mode") == "forced" else tr(lang, "mode_short_slow")
            lines.append(
                tr(
                    lang,
                    "campaign_item_line",
                    cid=c["campaign_id"],
                    title=c["chat_title"],
                    mode_txt=m_txt,
                    status=c["status"],
                    paid=c["paid_members"],
                    target=c["target_members"],
                    rem=c["funded_remaining"],
                )
            )
        await _safe_edit(
            query,
            "\n".join(lines),
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(tr(lang, "home_btn"), callback_data="user:home")]]),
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
    lang = _get_lang(update, context)
    if not msg.text:
        await msg.reply_text(tr(lang, "send_valid_text"))
        return True

    uid = update.effective_user.id
    db: Database = context.application.bot_data["db"]
    admin_id = _get_admin_id(context)
    contact = _get_contact_username(context)

    allowed, denial_msg, denial_markup = await _check_access(
        uid, admin_id, db, context, lang=lang, maintenance_for_memberships=True
    )
    if not allowed:
        _clear_campaign_flow(context)
        await msg.reply_text(denial_msg or tr(lang, "unable_create"), reply_markup=denial_markup)
        return True

    text = msg.text.strip()

    if flow == "campaign_chat":
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", text):
            await msg.reply_text(tr(lang, "invalid_username_fmt"))
            return True

        try:
            chat = await context.bot.get_chat(text)
        except Exception:
            await msg.reply_text(tr(lang, "chat_not_found"))
            return True

        if chat.type not in _ALLOWED_CHAT_TYPES:
            await msg.reply_text(tr(lang, "not_channel_or_group"))
            return True

        if not getattr(chat, "username", None):
            await msg.reply_text(tr(lang, "must_be_public"))
            return True

        if not await bot_is_admin_in_chat(context, chat.id):
            await msg.reply_text(tr(lang, "bot_must_be_admin"))
            return True

        flow_data = context.user_data.get("flow_data") or {}
        flow_data.update({
            "chat_id": str(chat.id),
            "chat_title": chat.title or text,
            "public_link": f"https://t.me/{chat.username}",
        })
        context.user_data["flow_data"] = flow_data
        context.user_data["flow"] = "campaign_target"
        await msg.reply_text(tr(lang, "ask_target_count"))
        return True

    if flow == "campaign_target":
        target = is_positive_int(text, 100000)
        if not target:
            await msg.reply_text(tr(lang, "invalid_target_num"))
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
            await msg.reply_text(tr(lang, "flow_expired"))
            return True

        budget = target * reward
        if budget > _MAX_CAMPAIGN_BUDGET:
            await msg.reply_text(tr(lang, "budget_too_high"))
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
                tr(
                    lang,
                    "insufficient_balance",
                    target=target,
                    reward=reward,
                    budget=budget,
                    balance=balance,
                    shortage=shortage,
                    contact=contact,
                ),
                parse_mode="Markdown",
            )
            return True

        await msg.reply_text(
            tr(
                lang,
                "campaign_created",
                cid=campaign_id,
                target=target,
                reward=reward,
                budget=budget,
                balance=balance,
            ),
            parse_mode="Markdown",
        )
        return True

    return False
