from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from campaigns import user_is_member
from database import Database
from keyboards import main_menu
from membership import build_membership_keyboard, check_user_memberships
from user import check_and_notify_24h_leaves

logger = logging.getLogger(__name__)

_FLOW_STATE_KEYS = (
    "flow",
    "flow_data",
    "admin_action",
    "target_user_id",
    "setting_key",
)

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
_SUPPORTED_SET = set(SUPPORTED_LANGUAGES)

TRANSLATIONS: dict[str, dict[str, str]] = {
    "ar": {
        "default_name": "صديقي",
        "banned": "🚫 حسابك موقوف عن استخدام البوت. تواصل مع الإدارة عند الحاجة.",
        "maintenance": "🛠 البوت في وضع الصيانة حاليًا. حاول لاحقًا.",
        "membership_required": "🔒 للوصول إلى البوت، اشترك في القنوات والمجموعات الخاصة بالبوت ثم اضغط زر التحقق.",
        "membership_api_error": "\n\nتعذر التحقق من عضوية واحدة على الأقل؛ يرجى إبلاغ الإدارة بالتأكد من صلاحيات البوت.",
        "forced_channels": "🔒 للمتابعة، يرجى الاشتراك في القنوات التالية:",
        "forced_check_btn": "✅ تحقق من الاشتراكات",
        "gift_claimed": "🎁 **مبروك!** تم استلام هدية بقيمة `{points}` نقطة إلى رصيدك.\n\n",
        "gift_already": "ℹ️ لقد استلمت هذه الهدية مسبقًا.\n\n",
        "gift_exhausted": "⚠️ انتهى عدد المستفيدين المسموح لهذه الهدية.\n\n",
        "gift_invalid": "⚠️ رابط الهدية غير صحيح أو غير متاح.\n\n",
        "welcome": (
            "أهلًا بك عزيزي {name} 👋\n\n"
            "🚀 **بوت تمويل الأمير** — لتمويل القنوات والمجموعات وتبادل النقاط.\n\n"
            "🆔 الـ ID الخاص بك: `{user_id}`\n"
            "💎 رصيدك الحالي: `{balance}` نقطة\n\n"
            "اختر الخدمة المطلوبة من القائمة:"
        ),
        "stopped": "تم إيقاف رسائل الإذاعة الاختيارية. اكتب /start لإعادة تفعيلها.",
        "cancelled": "تم إلغاء العملية الحالية.",
    },
    "en": {
        "default_name": "friend",
        "banned": "🚫 Your account is suspended from using the bot. Contact support if needed.",
        "maintenance": "🛠 The bot is currently under maintenance. Please try again later.",
        "membership_required": "🔒 To use the bot, join the required channels and groups, then press the verification button.",
        "membership_api_error": "\n\nCould not verify at least one membership; please notify the admin to check bot permissions.",
        "forced_channels": "🔒 To continue, please join the following channels:",
        "forced_check_btn": "✅ Verify Subscriptions",
        "gift_claimed": "🎁 **Congratulations!** You received a gift of `{points}` points to your balance.\n\n",
        "gift_already": "ℹ️ You have already claimed this gift.\n\n",
        "gift_exhausted": "⚠️ The maximum number of recipients for this gift has been reached.\n\n",
        "gift_invalid": "⚠️ Invalid or unavailable gift link.\n\n",
        "welcome": (
            "Welcome, {name} 👋\n\n"
            "🚀 **Al-Amir Funding Bot** — channel & group funding and points exchange.\n\n"
            "🆔 Your ID: `{user_id}`\n"
            "💎 Current balance: `{balance}` points\n\n"
            "Choose a service from the menu:"
        ),
        "stopped": "Optional broadcast messages have been disabled. Send /start to re-enable them.",
        "cancelled": "Current operation cancelled.",
    },
    "es": {
        "default_name": "amigo",
        "banned": "🚫 Tu cuenta está suspendida para usar el bot. Contacta con soporte si es necesario.",
        "maintenance": "🛠 El bot está en mantenimiento actualmente. Inténtalo más tarde.",
        "membership_required": "🔒 Para usar el bot, únete a los canales y grupos requeridos y pulsa el botón de verificación.",
        "membership_api_error": "\n\nNo se pudo verificar al menos una membresía; avisa al administrador para revisar los permisos del bot.",
        "forced_channels": "🔒 Para continuar, únete a los siguientes canales:",
        "forced_check_btn": "✅ Verificar suscripciones",
        "gift_claimed": "🎁 **¡Felicidades!** Recibiste un regalo de `{points}` puntos en tu saldo.\n\n",
        "gift_already": "ℹ️ Ya reclamaste este regalo anteriormente.\n\n",
        "gift_exhausted": "⚠️ Se alcanzó el límite de beneficiarios para este regalo.\n\n",
        "gift_invalid": "⚠️ Enlace de regalo no válido o no disponible.\n\n",
        "welcome": (
            "Bienvenido, {name} 👋\n\n"
            "🚀 **Bot de Financiación Al-Amir** — financiación de canales/grupos e intercambio de puntos.\n\n"
            "🆔 Tu ID: `{user_id}`\n"
            "💎 Saldo actual: `{balance}` puntos\n\n"
            "Elige un servicio del menú:"
        ),
        "stopped": "Se desactivaron los mensajes de difusión opcionales. Envía /start para reactivarlos.",
        "cancelled": "Operación actual cancelada.",
    },
    "fr": {
        "default_name": "ami",
        "banned": "🚫 Votre compte est suspendu pour l'utilisation du bot. Contactez l'administration si besoin.",
        "maintenance": "🛠 Le bot est actuellement en maintenance. Réessayez plus tard.",
        "membership_required": "🔒 Pour accéder au bot, rejoignez les canaux et groupes requis puis appuyez sur vérifier.",
        "membership_api_error": "\n\nImpossible de vérifier au moins une adhésion ; veuillez prévenir l'administrateur.",
        "forced_channels": "🔒 Pour continuer, veuillez rejoindre les canaux suivants :",
        "forced_check_btn": "✅ Vérifier les abonnements",
        "gift_claimed": "🎁 **Félicitations !** Vous avez reçu un cadeau de `{points}` points sur votre solde.\n\n",
        "gift_already": "ℹ️ Vous avez déjà réclamé ce cadeau.\n\n",
        "gift_exhausted": "⚠️ Le nombre maximum de bénéficiaires pour ce cadeau est atteint.\n\n",
        "gift_invalid": "⚠️ Lien cadeau invalide ou indisponible.\n\n",
        "welcome": (
            "Bienvenue, {name} 👋\n\n"
            "🚀 **Bot de Financement Al-Amir** — financement de chaînes/groupes et échange de points.\n\n"
            "🆔 Votre ID : `{user_id}`\n"
            "💎 Solde actuel : `{balance}` points\n\n"
            "Choisissez un service dans le menu :"
        ),
        "stopped": "Les diffusions optionnelles sont désactivées. Envoyez /start pour les réactiver.",
        "cancelled": "Opération en cours annulée.",
    },
    "ru": {
        "default_name": "друг",
        "banned": "🚫 Ваш аккаунт заблокирован для использования бота. При необходимости свяжитесь с поддержкой.",
        "maintenance": "🛠 Бот временно на обслуживании. Попробуйте позже.",
        "membership_required": "🔒 Чтобы пользоваться ботом, вступите в нужные каналы и группы и нажмите проверку.",
        "membership_api_error": "\n\nНе удалось проверить подписку; сообщите администратору о проверке прав бота.",
        "forced_channels": "🔒 Чтобы продолжить, подпишитесь на следующие каналы:",
        "forced_check_btn": "✅ Проверить подписки",
        "gift_claimed": "🎁 **Поздравляем!** На ваш баланс зачислен подарок `{points}` баллов.\n\n",
        "gift_already": "ℹ️ Вы уже получали этот подарок.\n\n",
        "gift_exhausted": "⚠️ Лимит получателей для этого подарка исчерпан.\n\n",
        "gift_invalid": "⚠️ Неверная или недоступная ссылка подарка.\n\n",
        "welcome": (
            "Добро пожаловать, {name} 👋\n\n"
            "🚀 **Бот продвижения Al-Amir** — продвижение каналов/групп и обмен баллов.\n\n"
            "🆔 Ваш ID: `{user_id}`\n"
            "💎 Текущий баланс: `{balance}` баллов\n\n"
            "Выберите услугу в меню:"
        ),
        "stopped": "Необязательные рассылки отключены. Отправьте /start, чтобы включить снова.",
        "cancelled": "Текущая операция отменена.",
    },
    "tr": {
        "default_name": "dostum",
        "banned": "🚫 Botu kullanma hesabınız askıya alındı. Gerekirse yönetimle iletişime geçin.",
        "maintenance": "🛠 Bot şu anda bakımda. Lütfen daha sonra tekrar deneyin.",
        "membership_required": "🔒 Bota erişmek için gerekli kanal ve gruplara katılıp doğrulama butonuna basın.",
        "membership_api_error": "\n\nEn az bir üyelik doğrulanamadı; lütfen bot yetkilerini kontrol etmesi için yöneticiye bildirin.",
        "forced_channels": "🔒 Devam etmek için lütfen şu kanallara katılın:",
        "forced_check_btn": "✅ Abonelikleri Doğrula",
        "gift_claimed": "🎁 **Tebrikler!** Bakiyenize `{points}` puan hediye eklendi.\n\n",
        "gift_already": "ℹ️ Bu hediyeyi daha önce aldınız.\n\n",
        "gift_exhausted": "⚠️ Bu hediye için kişi sınırı doldu.\n\n",
        "gift_invalid": "⚠️ Geçersiz veya kullanılamayan hediye bağlantısı.\n\n",
        "welcome": (
            "Hoş geldin {name} 👋\n\n"
            "🚀 **Al-Amir Fon Botu** — kanal/grup fonlama ve puan takası.\n\n"
            "🆔 ID'niz: `{user_id}`\n"
            "💎 Mevcut bakiye: `{balance}` puan\n\n"
            "Menüden bir hizmet seçin:"
        ),
        "stopped": "İsteğe bağlı yayın mesajları kapatıldı. Yeniden açmak için /start yazın.",
        "cancelled": "Mevcut işlem iptal edildi.",
    },
    "id": {
        "default_name": "teman",
        "banned": "🚫 Akun Anda diblokir dari penggunaan bot. Hubungi admin jika diperlukan.",
        "maintenance": "🛠 Bot sedang dalam pemeliharaan. Coba lagi nanti.",
        "membership_required": "🔒 Untuk memakai bot, gabung ke kanal dan grup yang diminta lalu tekan tombol verifikasi.",
        "membership_api_error": "\n\nGagal memeriksa minimal satu keanggotaan; beri tahu admin untuk cek izin bot.",
        "forced_channels": "🔒 Untuk melanjutkan, silakan bergabung ke kanal berikut:",
        "forced_check_btn": "✅ Cek Langganan",
        "gift_claimed": "🎁 **Selamat!** Anda menerima hadiah `{points}` poin ke saldo Anda.\n\n",
        "gift_already": "ℹ️ Anda sudah mengklaim hadiah ini sebelumnya.\n\n",
        "gift_exhausted": "⚠️ Kuota penerima untuk hadiah ini sudah habis.\n\n",
        "gift_invalid": "⚠️ Tautan hadiah tidak valid atau tidak tersedia.\n\n",
        "welcome": (
            "Selamat datang, {name} 👋\n\n"
            "🚀 **Bot Pendanaan Al-Amir** — pendanaan kanal/grup dan tukar poin.\n\n"
            "🆔 ID Anda: `{user_id}`\n"
            "💎 Saldo saat ini: `{balance}` poin\n\n"
            "Pilih layanan dari menu:"
        ),
        "stopped": "Pesan siaran opsional dimatikan. Kirim /start untuk mengaktifkan kembali.",
        "cancelled": "Proses saat ini dibatalkan.",
    },
    "pt": {
        "default_name": "amigo",
        "banned": "🚫 Sua conta está suspensa para usar o bot. Fale com a administração se precisar.",
        "maintenance": "🛠 O bot está em manutenção no momento. Tente novamente mais tarde.",
        "membership_required": "🔒 Para usar o bot, entre nos canais e grupos exigidos e toque em verificar.",
        "membership_api_error": "\n\nNão foi possível verificar ao menos uma assinatura; avise o administrador.",
        "forced_channels": "🔒 Para continuar, entre nos canais a seguir:",
        "forced_check_btn": "✅ Verificar inscrições",
        "gift_claimed": "🎁 **Parabéns!** Você recebeu um presente de `{points}` pontos no seu saldo.\n\n",
        "gift_already": "ℹ️ Você já resgatou este presente antes.\n\n",
        "gift_exhausted": "⚠️ O limite de resgates deste presente foi atingido.\n\n",
        "gift_invalid": "⚠️ Link de presente inválido ou indisponível.\n\n",
        "welcome": (
            "Bem-vindo, {name} 👋\n\n"
            "🚀 **Bot de Financiamento Al-Amir** — financiamento de canais/grupos e troca de pontos.\n\n"
            "🆔 Seu ID: `{user_id}`\n"
            "💎 Saldo atual: `{balance}` pontos\n\n"
            "Escolha um serviço no menu:"
        ),
        "stopped": "As transmissões opcionais foram desativadas. Envie /start para reativar.",
        "cancelled": "Operação atual cancelada.",
    },
    "fa": {
        "default_name": "دوست من",
        "banned": "🚫 حساب شما برای استفاده از ربات مسدود شده است. در صورت نیاز با مدیریت تماس بگیرید.",
        "maintenance": "🛠 ربات در حال حاضر در حالت تعمیر و نگهداری است. بعداً تلاش کنید.",
        "membership_required": "🔒 برای استفاده از ربات، در کانال‌ها و گروه‌های تعیین‌شده عضو شوید و دکمه تأیید را بزنید.",
        "membership_api_error": "\n\nبررسی عضویت حداقل یک مورد ناموفق بود؛ لطفاً به مدیر اطلاع دهید.",
        "forced_channels": "🔒 برای ادامه، لطفاً در کانال‌های زیر عضو شوید:",
        "forced_check_btn": "✅ بررسی عضویت‌ها",
        "gift_claimed": "🎁 **تبریک!** هدیه‌ای به ارزش `{points}` امتیاز به موجودی شما اضافه شد.\n\n",
        "gift_already": "ℹ️ شما قبلاً این هدیه را دریافت کرده‌اید.\n\n",
        "gift_exhausted": "⚠️ ظرفیت دریافت‌کنندگان این هدیه تکمیل شده است.\n\n",
        "gift_invalid": "⚠️ لینک هدیه نامعتبر یا غیرفعال است.\n\n",
        "welcome": (
            "خوش آمدید {name} 👋\n\n"
            "🚀 **ربات حمایت مالی الأمير** — حمایت از کانال‌ها و گروه‌ها و تبادل امتیاز.\n\n"
            "🆔 آیدی شما: `{user_id}`\n"
            "💎 موجودی فعلی: `{balance}` امتیاز\n\n"
            "خدمت مورد نظر را از منو انتخاب کنید:"
        ),
        "stopped": "پیام‌های همگانی اختیاری متوقف شد. برای فعال‌سازی مجدد /start را بفرستید.",
        "cancelled": "عملیات فعلی لغو شد.",
    },
    "de": {
        "default_name": "Freund",
        "banned": "🚫 Ihr Konto ist für die Nutzung des Bots gesperrt. Wenden Sie sich bei Bedarf an den Support.",
        "maintenance": "🛠 Der Bot befindet sich derzeit in Wartung. Bitte versuchen Sie es später erneut.",
        "membership_required": "🔒 Um den Bot zu nutzen, treten Sie den erforderlichen Kanälen und Gruppen bei und drücken Sie Prüfen.",
        "membership_api_error": "\n\nMindestens eine Mitgliedschaft konnte nicht geprüft werden; bitte Admin informieren.",
        "forced_channels": "🔒 Um fortzufahren, treten Sie bitte folgenden Kanälen bei:",
        "forced_check_btn": "✅ Abos überprüfen",
        "gift_claimed": "🎁 **Glückwunsch!** Sie haben ein Geschenk über `{points}` Punkte Ihrem Guthaben gutgeschrieben.\n\n",
        "gift_already": "ℹ️ Sie haben dieses Geschenk bereits beansprucht.\n\n",
        "gift_exhausted": "⚠️ Das Limit für dieses Geschenk wurde erreicht.\n\n",
        "gift_invalid": "⚠️ Ungültiger oder nicht verfügbarer Geschenkelink.\n\n",
        "welcome": (
            "Willkommen, {name} 👋\n\n"
            "🚀 **Al-Amir Funding Bot** — Kanal-/Gruppen-Funding und Punkte-Tausch.\n\n"
            "🆔 Ihre ID: `{user_id}`\n"
            "💎 Aktuelles Guthaben: `{balance}` Punkte\n\n"
            "Wählen Sie einen Dienst aus dem Menü:"
        ),
        "stopped": "Optionale Broadcast-Nachrichten wurden deaktiviert. Senden Sie /start zum erneuten Aktivieren.",
        "cancelled": "Aktueller Vorgang abgebrochen.",
    },
    "zh": {
        "default_name": "朋友",
        "banned": "🚫 您的账号已被禁止使用本机器人，如有需要请联系管理员。",
        "maintenance": "🛠 机器人目前正在维护中，请稍后再试。",
        "membership_required": "🔒 使用本机器人前，请先加入指定的频道和群组，然后点击验证按钮。",
        "membership_api_error": "\n\n无法验证至少一个订阅，请联系管理员检查机器人权限。",
        "forced_channels": "🔒 请先加入以下频道以继续：",
        "forced_check_btn": "✅ 验证订阅",
        "gift_claimed": "🎁 **恭喜！** 您已领取 `{points}` 积分礼物。\n\n",
        "gift_already": "ℹ️ 您已经领取过该礼物。\n\n",
        "gift_exhausted": "⚠️ 该礼物的领取名额已用完。\n\n",
        "gift_invalid": "⚠️ 礼物链接无效或不可用。\n\n",
        "welcome": (
            "欢迎你，{name} 👋\n\n"
            "🚀 **Al-Amir 推广机器人** — 频道/群组推广与积分兑换。\n\n"
            "🆔 您的 ID：`{user_id}`\n"
            "💎 当前余额：`{balance}` 积分\n\n"
            "请从菜单中选择所需服务："
        ),
        "stopped": "已关闭可选广播消息，发送 /start 可重新开启。",
        "cancelled": "已取消当前操作。",
    },
    "ko": {
        "default_name": "친구",
        "banned": "🚫 봇 사용이 제한된 계정입니다. 필요 시 관리자에게 문의하세요.",
        "maintenance": "🛠 현재 봇 점검 중입니다. 잠시 후 다시 시도해 주세요.",
        "membership_required": "🔒 봇을 이용하려면 지정된 채널과 그룹에 가입한 뒤 확인 버튼을 눌러 주세요.",
        "membership_api_error": "\n\n일부 가입 여부를 확인하지 못했습니다. 관리자에게 봇 권한 확인을 요청하세요.",
        "forced_channels": "🔒 계속하려면 아래 채널에 가입해 주세요:",
        "forced_check_btn": "✅ 가입 확인",
        "gift_claimed": "🎁 **축하합니다!** `{points}` 포인트 선물이 지급되었습니다.\n\n",
        "gift_already": "ℹ️ 이미 해당 선물을 수령하셨습니다.\n\n",
        "gift_exhausted": "⚠️ 이 선물의 수령 인원이 모두 찼습니다.\n\n",
        "gift_invalid": "⚠️ 유효하지 않거나 이용할 수 없는 선물 링크입니다.\n\n",
        "welcome": (
            "환영합니다, {name} 👋\n\n"
            "🚀 **Al-Amir 홍보 봇** — 채널/그룹 홍보 및 포인트 교환.\n\n"
            "🆔 내 ID: `{user_id}`\n"
            "💎 현재 잔액: `{balance}` 포인트\n\n"
            "메뉴에서 원하는 서비스를 선택하세요:"
        ),
        "stopped": "선택적 공지 메시지가 중지되었습니다. 다시 켜려면 /start 를 보내세요.",
        "cancelled": "현재 작업이 취소되었습니다.",
    },
    "ja": {
        "default_name": "友人",
        "banned": "🚫 このBotの利用は制限されています。必要に応じて管理者へお問い合わせください。",
        "maintenance": "🛠 現在Botはメンテナンス中です。しばらくしてからお試しください。",
        "membership_required": "🔒 Botを利用するには指定のチャンネルとグループに参加し、確認ボタンを押してください。",
        "membership_api_error": "\n\n一部の参加状況を確認できませんでした。管理者にBot権限の確認をご連絡ください。",
        "forced_channels": "🔒 続行するには以下のチャンネルに参加してください：",
        "forced_check_btn": "✅ 参加を確認",
        "gift_claimed": "🎁 **おめでとうございます！** `{points}` ポイントのギフトを受け取りました。\n\n",
        "gift_already": "ℹ️ このギフトはすでに受け取り済みです。\n\n",
        "gift_exhausted": "⚠️ このギフトの受け取り上限に達しました。\n\n",
        "gift_invalid": "⚠️ 無効または利用できないギフトリンクです。\n\n",
        "welcome": (
            "ようこそ、{name} 👋\n\n"
            "🚀 **Al-Amir 宣伝Bot** — チャンネル/グループの宣伝とポイント交換。\n\n"
            "🆔 あなたのID：`{user_id}`\n"
            "💎 現在の残高：`{balance}` ポイント\n\n"
            "メニューからサービスを選択してください："
        ),
        "stopped": "任意の配信メッセージを停止しました。再開するには /start を送信してください。",
        "cancelled": "現在の操作をキャンセルしました。",
    },
}


def _normalize_supported_lang(raw: str | None) -> str | None:
    if not raw:
        return None
    code = str(raw).strip().lower().replace("_", "-").split("-", 1)[0]
    return code if code in _SUPPORTED_SET else None


def resolve_user_lang(language_code: str | None) -> str:
    return _normalize_supported_lang(language_code) or "ar"


async def persist_user_lang(db: Database, user_id: int, lang: str) -> None:
    norm = _normalize_supported_lang(lang)
    if not norm:
        return
    for method_name in ("set_user_lang", "update_user_lang"):
        fn = getattr(db, method_name, None)
        if callable(fn):
            try:
                await fn(user_id, norm)
                return
            except Exception:
                logger.debug("Could not persist user lang via %s for %s", method_name, user_id)
    set_setting_fn = getattr(db, "set_setting", None)
    if callable(set_setting_fn):
        try:
            await set_setting_fn(f"user_lang:{user_id}", norm)
        except Exception:
            logger.debug("Could not persist user lang setting for %s", user_id)


async def _get_active_lang(
    db: Database,
    user_id: int,
    tg_language_code: str | None,
    context: ContextTypes.DEFAULT_TYPE,
) -> str:
    ctx_lang = _normalize_supported_lang(context.user_data.get("lang"))
    if ctx_lang:
        return ctx_lang

    get_user_fn = getattr(db, "get_user", None)
    if callable(get_user_fn):
        try:
            row = await get_user_fn(user_id)
            if isinstance(row, dict):
                db_lang = _normalize_supported_lang(row.get("lang") or row.get("language_code"))
                if db_lang:
                    context.user_data["lang"] = db_lang
                    return db_lang
        except Exception:
            logger.debug("Could not fetch user lang from db for %s", user_id)

    get_setting_fn = getattr(db, "get_setting", None)
    if callable(get_setting_fn):
        try:
            saved = await get_setting_fn(f"user_lang:{user_id}", "")
            saved_lang = _normalize_supported_lang(saved)
            if saved_lang:
                context.user_data["lang"] = saved_lang
                return saved_lang
        except Exception:
            logger.debug("Could not fetch user lang setting for %s", user_id)

    resolved = resolve_user_lang(tg_language_code)
    context.user_data["lang"] = resolved
    await persist_user_lang(db, user_id, resolved)
    return resolved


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
            logger.debug("Could not load button colors")
    return {}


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


def _parse_start_payload(args: list[str] | None) -> tuple[int | None, str | None]:
    if not args:
        return None, None
    argument = args[0].strip()
    if argument.startswith("ref_"):
        try:
            referrer_id = int(argument[4:])
            return (referrer_id if referrer_id > 0 else None), None
        except ValueError:
            return None, None
    if argument.startswith("gift_"):
        code = argument[5:].strip()
        return None, (code if code else None)
    return None, None


def _clear_user_flows(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in _FLOW_STATE_KEYS:
        context.user_data.pop(key, None)


async def _get_user_balance(db: Database, user_id: int) -> str:
    summary_fn = getattr(db, "user_summary", None)
    if callable(summary_fn):
        try:
            summary = await summary_fn(user_id)
            if isinstance(summary, dict) and summary.get("balance") is not None:
                return str(summary["balance"])
        except Exception:
            logger.debug("Could not fetch user summary balance for %s", user_id)

    balance_fn = getattr(db, "get_balance", None)
    if callable(balance_fn):
        try:
            bal = await balance_fn(user_id)
            if bal is not None:
                return str(bal)
        except Exception:
            logger.debug("Could not fetch user balance for %s", user_id)

    return "0"


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return

    db: Database = context.application.bot_data["db"]
    user = update.effective_user
    msg = update.effective_message

    admin_id = _get_admin_id(context)
    is_admin = admin_id is not None and user.id == admin_id

    referrer, gift_code = _parse_start_payload(context.args)
    await db.ensure_user(user.id, user.username, user.first_name, referrer)
    lang = await _get_active_lang(db, user.id, user.language_code, context)

    if await db.is_banned(user.id):
        _clear_user_flows(context)
        await msg.reply_text(tr(lang, "banned"))
        return

    maintenance = (await db.get_setting("maintenance", "0")) == "1"
    if maintenance and not is_admin:
        await msg.reply_text(tr(lang, "maintenance"))
        return

    if not is_admin:
        ok, _, api_error = await check_user_memberships(user.id, context, db)
        if not ok:
            message = tr(lang, "membership_required")
            if api_error:
                message += tr(lang, "membership_api_error")
            await msg.reply_text(message, reply_markup=await build_membership_keyboard(db))
            return

        forced_list = await db.list_active_forced_campaigns(limit=15)
        missing_forced = []
        for fc in forced_list:
            if int(fc["owner_id"]) == user.id:
                continue
            is_m = await user_is_member(context, fc["chat_id"], user.id)
            if is_m is False:
                missing_forced.append(fc)
        if missing_forced:
            rows = [
                [InlineKeyboardButton(f"📢 {str(fc['chat_title'])[:28]}", url=fc["public_link"])]
                for fc in missing_forced
            ]
            rows.append([InlineKeyboardButton(tr(lang, "forced_check_btn"), callback_data="membership:check")])
            await msg.reply_text(tr(lang, "forced_channels"), reply_markup=InlineKeyboardMarkup(rows))
            return

    await db.activate_referral(user.id)

    leave_notice = await check_and_notify_24h_leaves(db, context, user.id)
    leave_prefix = f"{leave_notice}\n\n" if leave_notice else ""

    gift_notice = ""
    if gift_code:
        status, points, _ = await db.claim_gift_code(gift_code, user.id)
        if status == "claimed":
            gift_notice = tr(lang, "gift_claimed", points=points)
        elif status == "already_claimed":
            gift_notice = tr(lang, "gift_already")
        elif status == "exhausted":
            gift_notice = tr(lang, "gift_exhausted")
        else:
            gift_notice = tr(lang, "gift_invalid")

    balance_display = await _get_user_balance(db, user.id)
    display_name = user.first_name or tr(lang, "default_name")
    labels = await db.get_button_labels()
    colors = await _get_button_colors(db, context)

    body_text = tr(
        lang,
        "welcome",
        name=display_name,
        user_id=user.id,
        balance=balance_display,
    )
    welcome_text = f"{leave_prefix}{gift_notice}{body_text}"

    await msg.reply_text(
        welcome_text,
        parse_mode="Markdown",
        reply_markup=main_menu(is_admin, labels, lang=lang, styles=colors),
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return

    db: Database = context.application.bot_data["db"]
    lang = await _get_active_lang(db, update.effective_user.id, update.effective_user.language_code, context)
    await db.set_broadcast_enabled(update.effective_user.id, False)
    await update.effective_message.reply_text(tr(lang, "stopped"))


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user or not update.effective_message:
        return

    db: Database = context.application.bot_data["db"]
    lang = await _get_active_lang(db, update.effective_user.id, update.effective_user.language_code, context)
    _clear_user_flows(context)
    await update.effective_message.reply_text(tr(lang, "cancelled"))
