from __future__ import annotations

import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import random
import re
from typing import Any

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    PreCheckoutQueryHandler,
    filters,
)

from admin import admin_callback
from campaigns import campaign_callback, process_due_claims, resolve_user_lang
from config import load_settings
from database import Database
from router import message_router
from security import RateLimiter
from start import cancel_command, start_command, stop_command
from user import handle_web_app_data, membership_callback, user_callback

logger = logging.getLogger(__name__)

_DEFAULT_RATE_LIMIT_MAX_EVENTS = 6
_DEFAULT_RATE_LIMIT_PERIOD_SECONDS = 10
_CLAIM_CHECK_INTERVAL_SECONDS = 300
_WORKER_JOIN_INTERVAL_SECONDS = 25
_WORKER_LEAVE_INTERVAL_SECONDS = 45
_WORKER_RECOVER_INTERVAL_SECONDS = 180
_BACKUP_INTERVAL_SECONDS = 24 * 60 * 60
_DEFAULT_ADMIN_ID = 7443004715

_PAYMENT_TEXTS: dict[str, dict[str, str]] = {
    "ar": {
        "invalid_invoice": "تعذر التحقق من فاتورة الشحن.",
        "db_missing_paid": "⚠️ تم استلام الدفع، يرجى التواصل مع الإدارة لتحديث الرصيد.",
        "grant_failed": "⚠️ تعذر إضافة النقاط تلقائيًا، يرجى إرسال /start ثم التواصل مع الإدارة.",
        "already_processed": "✅ تم تأكيد عملية الشحن مسبقًا.\n💎 رصيدك الحالي: `{balance}` نقطة.",
        "paid_success": (
            "🎉 **تم شحن رصيدك فورًا بنجاح!**\n\n"
            "⭐ النجوم المدفوعة: `{stars}` نجمة\n"
            "➕ النقاط المضافة: `{points}` نقطة\n"
            "💎 رصيدك الحالي: `{balance}` نقطة"
        ),
    },
    "en": {
        "invalid_invoice": "Could not verify the top-up invoice.",
        "db_missing_paid": "⚠️ Payment received, please contact support to update your balance.",
        "grant_failed": "⚠️ Could not credit points automatically; send /start and contact support.",
        "already_processed": "✅ This top-up was already confirmed.\n💎 Current balance: `{balance}` pts.",
        "paid_success": (
            "🎉 **Your balance has been topped up!**\n\n"
            "⭐ Stars paid: `{stars}`\n"
            "➕ Points added: `{points}` pts\n"
            "💎 Current balance: `{balance}` pts"
        ),
    },
    "es": {
        "invalid_invoice": "No se pudo verificar la factura de recarga.",
        "db_missing_paid": "⚠️ Pago recibido, contacta al soporte para actualizar tu saldo.",
        "grant_failed": "⚠️ No se pudieron acreditar los puntos; envía /start y contacta al soporte.",
        "already_processed": "✅ Esta recarga ya fue confirmada.\n💎 Saldo actual: `{balance}` pts.",
        "paid_success": (
            "🎉 **¡Tu saldo se recargó al instante!**\n\n"
            "⭐ Stars pagadas: `{stars}`\n"
            "➕ Puntos añadidos: `{points}` pts\n"
            "💎 Saldo actual: `{balance}` pts"
        ),
    },
    "fr": {
        "invalid_invoice": "Impossible de vérifier la facture de recharge.",
        "db_missing_paid": "⚠️ Paiement reçu, contactez le support pour mettre à jour votre solde.",
        "grant_failed": "⚠️ Crédit automatique impossible ; envoyez /start et contactez le support.",
        "already_processed": "✅ Cette recharge a déjà été confirmée.\n💎 Solde actuel : `{balance}` pts.",
        "paid_success": (
            "🎉 **Votre solde a été rechargé !**\n\n"
            "⭐ Stars payées : `{stars}`\n"
            "➕ Points ajoutés : `{points}` pts\n"
            "💎 Solde actuel : `{balance}` pts"
        ),
    },
    "ru": {
        "invalid_invoice": "Не удалось проверить счёт на пополнение.",
        "db_missing_paid": "⚠️ Платёж получен, обратитесь к администратору для обновления баланса.",
        "grant_failed": "⚠️ Не удалось начислить баллы автоматически; отправьте /start и напишите поддержке.",
        "already_processed": "✅ Это пополнение уже подтверждено.\n💎 Текущий баланс: `{balance}` балл.",
        "paid_success": (
            "🎉 **Баланс успешно пополнен!**\n\n"
            "⭐ Оплачено звёзд: `{stars}`\n"
            "➕ Начислено баллов: `{points}`\n"
            "💎 Текущий баланс: `{balance}` балл."
        ),
    },
    "tr": {
        "invalid_invoice": "Yükleme faturası doğrulanamadı.",
        "db_missing_paid": "⚠️ Ödeme alındı, bakiyeniz için destek ile iletişime geçin.",
        "grant_failed": "⚠️ Puanlar otomatik eklenemedi; /start gönderip destekle iletişime geçin.",
        "already_processed": "✅ Bu yükleme zaten onaylandı.\n💎 Güncel bakiye: `{balance}` puan.",
        "paid_success": (
            "🎉 **Bakiyeniz anında yüklendi!**\n\n"
            "⭐ Ödenen Yıldız: `{stars}`\n"
            "➕ Eklenen Puan: `{points}` puan\n"
            "💎 Güncel bakiye: `{balance}` puan"
        ),
    },
    "id": {
        "invalid_invoice": "Gagal memverifikasi tagihan top-up.",
        "db_missing_paid": "⚠️ Pembayaran diterima, hubungi admin untuk memperbarui saldo.",
        "grant_failed": "⚠️ Poin gagal ditambahkan otomatis; kirim /start lalu hubungi admin.",
        "already_processed": "✅ Top-up ini sudah dikonfirmasi.\n💎 Saldo saat ini: `{balance}` poin.",
        "paid_success": (
            "🎉 **Saldo Anda berhasil diisi ulang!**\n\n"
            "⭐ Stars dibayar: `{stars}`\n"
            "➕ Poin ditambahkan: `{points}` poin\n"
            "💎 Saldo saat ini: `{balance}` poin"
        ),
    },
    "pt": {
        "invalid_invoice": "Não foi possível verificar a fatura de recarga.",
        "db_missing_paid": "⚠️ Pagamento recebido, fale com o suporte para atualizar o saldo.",
        "grant_failed": "⚠️ Falha ao creditar automaticamente; envie /start e fale com o suporte.",
        "already_processed": "✅ Esta recarga já foi confirmada.\n💎 Saldo atual: `{balance}` pts.",
        "paid_success": (
            "🎉 **Seu saldo foi recarregado!**\n\n"
            "⭐ Stars pagas: `{stars}`\n"
            "➕ Pontos adicionados: `{points}` pts\n"
            "💎 Saldo atual: `{balance}` pts"
        ),
    },
    "fa": {
        "invalid_invoice": "تأیید فاکتور شارژ امکان‌پذیر نبود.",
        "db_missing_paid": "⚠️ پرداخت دریافت شد؛ برای به‌روزرسانی موجودی با پشتیبانی تماس بگیرید.",
        "grant_failed": "⚠️ افزودن خودکار امتیاز انجام نشد؛ /start بفرستید و با پشتیبانی تماس بگیرید.",
        "already_processed": "✅ این شارژ قبلاً تأیید شده است.\n💎 موجودی فعلی: `{balance}` امتیاز.",
        "paid_success": (
            "🎉 **موجودی شما با موفقیت شارژ شد!**\n\n"
            "⭐ ستاره‌های پرداختی: `{stars}`\n"
            "➕ امتیاز افزوده‌شده: `{points}` امتیاز\n"
            "💎 موجودی فعلی: `{balance}` امتیاز"
        ),
    },
    "de": {
        "invalid_invoice": "Aufladerechnung konnte nicht geprüft werden.",
        "db_missing_paid": "⚠️ Zahlung erhalten, bitte Support für Guthaben-Update kontaktieren.",
        "grant_failed": "⚠️ Punkte konnten nicht automatisch gutgeschrieben werden; /start senden und Support melden.",
        "already_processed": "✅ Diese Aufladung wurde bereits bestätigt.\n💎 Aktuelles Guthaben: `{balance}` Pkt.",
        "paid_success": (
            "🎉 **Guthaben erfolgreich aufgeladen!**\n\n"
            "⭐ Gezahlte Stars: `{stars}`\n"
            "➕ Gutgeschriebene Punkte: `{points}` Pkt.\n"
            "💎 Aktuelles Guthaben: `{balance}` Pkt."
        ),
    },
    "zh": {
        "invalid_invoice": "无法验证充值账单。",
        "db_missing_paid": "⚠️ 已收到付款，请联系管理员更新余额。",
        "grant_failed": "⚠️ 无法自动发放积分，请发送 /start 后联系管理员。",
        "already_processed": "✅ 该笔充值已确认。\n💎 当前余额：`{balance}` 积分。",
        "paid_success": (
            "🎉 **余额已即时充值成功！**\n\n"
            "⭐ 支付 Stars：`{stars}`\n"
            "➕ 获得积分：`{points}` 积分\n"
            "💎 当前余额：`{balance}` 积分"
        ),
    },
    "ko": {
        "invalid_invoice": "충전 인보이스를 확인할 수 없습니다.",
        "db_missing_paid": "⚠️ 결제가 접수되었습니다. 잔액 반영을 위해 관리자에게 문의하세요.",
        "grant_failed": "⚠️ 포인트 자동 지급에 실패했습니다. /start 후 관리자에게 문의하세요.",
        "already_processed": "✅ 이미 확인된 충전 내역입니다.\n💎 현재 잔액: `{balance}` P.",
        "paid_success": (
            "🎉 **잔액이 즉시 충전되었습니다!**\n\n"
            "⭐ 결제된 Stars: `{stars}`\n"
            "➕ 지급된 포인트: `{points}` P\n"
            "💎 현재 잔액: `{balance}` P"
        ),
    },
    "ja": {
        "invalid_invoice": "チャージ請求を確認できませんでした。",
        "db_missing_paid": "⚠️ 決済を確認しました。残高反映のためサポートへお問い合わせください。",
        "grant_failed": "⚠️ ポイントを自動付与できませんでした。/start を送信してサポートへご連絡ください。",
        "already_processed": "✅ このチャージはすでに確定しています。\n💎 現在の残高：`{balance}` pt。",
        "paid_success": (
            "🎉 **残高が正常にチャージされました！**\n\n"
            "⭐ 支払い Stars：`{stars}`\n"
            "➕ 付与ポイント：`{points}` pt\n"
            "💎 現在の残高：`{balance}` pt"
        ),
    },
}


def _resolve_ctx_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    cached = context.user_data.get("lang")
    if isinstance(cached, str) and cached in _PAYMENT_TEXTS:
        return cached
    tg_user = update.effective_user
    lang = resolve_user_lang(tg_user.language_code if tg_user else None)
    context.user_data["lang"] = lang
    return lang


def _pay_msg(lang: str, key: str, **kwargs: object) -> str:
    pack = _PAYMENT_TEXTS.get(lang) or _PAYMENT_TEXTS["ar"]
    tpl = pack.get(key) or _PAYMENT_TEXTS["ar"].get(key, "")
    return tpl.format(**kwargs) if kwargs else tpl


async def precheckout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.pre_checkout_query
    if query is None:
        return
    lang = _resolve_ctx_lang(update, context)
    payload = query.invoice_payload or ""
    if query.currency == "XTR" and payload.startswith("stars:"):
        await query.answer(ok=True)
    else:
        await query.answer(ok=False, error_message=_pay_msg(lang, "invalid_invoice"))


async def successful_payment_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    user = update.effective_user
    if msg is None or user is None or msg.successful_payment is None:
        return

    payment = msg.successful_payment
    if payment.currency != "XTR":
        return

    lang = _resolve_ctx_lang(update, context)
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        await msg.reply_text(_pay_msg(lang, "db_missing_paid"))
        return

    stars_amount = max(1, int(payment.total_amount or 0))
    charge_id = (
        payment.telegram_payment_charge_id
        or payment.provider_payment_charge_id
        or f"tx_{user.id}_{stars_amount}_{msg.message_id}"
    )

    ok, granted_points, new_balance, already_processed = await db.grant_stars_purchase(
        user_id=user.id,
        stars_amount=stars_amount,
        charge_id=charge_id,
    )
    if not ok:
        await msg.reply_text(_pay_msg(lang, "grant_failed"))
        return

    if already_processed:
        await msg.reply_text(
            _pay_msg(lang, "already_processed", balance=new_balance),
            parse_mode="Markdown",
        )
        return

    await msg.reply_text(
        _pay_msg(lang, "paid_success", stars=stars_amount, points=granted_points, balance=new_balance),
        parse_mode="Markdown",
    )

    admin_id = context.application.bot_data.get("admin_id")
    if admin_id:
        try:
            await context.bot.send_message(
                int(admin_id),
                f"⭐ عملية شحن نجوم جديدة:\n"
                f"• المستخدم: `{user.id}` (@{user.username or 'بدون'})\n"
                f"• النجوم: `{stars_amount}` ⭐\n"
                f"• النقاط الممنوحة: `{granted_points}` نقطة",
                parse_mode="Markdown",
            )
        except Exception:
            pass


async def _sessions_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message is None:
        return
    path = "accounts.json"
    accs: list[dict[str, Any]] = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, list):
                accs = [x for x in d if isinstance(x, dict)]
            elif isinstance(d, dict):
                accs = [d]
        except Exception:
            accs = []

    if not accs:
        await update.message.reply_text("لا توجد جلسات مسجلة في accounts.json.")
        return

    lines = [f"عدد الجلسات المسجلة: {len(accs)}"]
    for i, a in enumerate(accs, 1):
        uid = a.get("user_id") or a.get("id") or "غير محدد"
        uname = a.get("username") or a.get("label") or a.get("phone") or "بدون يوزر"
        lines.append(f"{i}) ID: {uid} | @{uname}")

    await update.message.reply_text("\n".join(lines))


def _build_client_session(session_val: str):
    from telethon.sessions import StringSession

    cleaned = (session_val or "").strip()
    if (
        len(cleaned) > 120
        and "/" not in cleaned
        and "\\" not in cleaned
        and not cleaned.endswith(".session")
    ):
        return StringSession(cleaned)
    return cleaned


def _parse_proxy(raw_proxy: Any):
    if not raw_proxy:
        return None
    if isinstance(raw_proxy, str):
        s = raw_proxy.strip()
        if not s:
            return None
        try:
            raw_proxy = json.loads(s)
        except Exception:
            return None
    if isinstance(raw_proxy, (list, tuple)) and len(raw_proxy) >= 3:
        return tuple(raw_proxy)
    return None


class TelethonWorkerShield:
    """طبقة حماية لحسابات Telethon: تثبيت هوية الجهاز، تأخير عشوائي، ومعالجة القيود."""

    def __init__(self, worker_row: dict[str, Any]):
        self.row = worker_row
        self.client = None

    async def __aenter__(self):
        try:
            from telethon import TelegramClient
        except ImportError as exc:
            raise RuntimeError("مكتبة telethon غير مثبتة. ثبّتها عبر: pip install telethon") from exc

        proxy_cfg = _parse_proxy(self.row.get("proxy_json"))
        session_arg = _build_client_session(str(self.row["session_path"]))

        self.client = TelegramClient(
            session=session_arg,
            api_id=int(self.row["api_id"]),
            api_hash=str(self.row["api_hash"]),
            proxy=proxy_cfg,
            device_model=str(self.row.get("device_model") or "Samsung SM-J260F"),
            system_version=str(self.row.get("system_version") or "Android 8.1.0"),
            app_version=str(self.row.get("app_version") or "10.14.5"),
        )
        try:
            await self.client.connect()
            if not await self.client.is_user_authorized():
                raise PermissionError("unauthorized")

            delay = (
                random.uniform(5.0, 12.0)
                if int(self.row.get("shield_enabled", 1)) == 1
                else random.uniform(2.0, 5.0)
            )
            await asyncio.sleep(delay)
            return self
        except Exception:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None
            raise

    async def __aexit__(self, exc_type, exc, tb):
        if self.client is not None:
            try:
                await asyncio.sleep(random.uniform(2.0, 6.0))
                await self.client.disconnect()
            except Exception:
                pass
            finally:
                self.client = None

    @staticmethod
    def _resolve_target(row: dict[str, Any]) -> Any:
        link = str(row.get("public_link") or "").strip()
        chat_id = str(row.get("chat_id") or "").strip()
        if link:
            return link
        if chat_id.lstrip("-").isdigit():
            return int(chat_id)
        return chat_id

    async def join_and_react_last_post(self, emoticon: str = "👍") -> tuple[str, int, str]:
        if self.client is None:
            return "failed", 0, "client_not_connected"
        from telethon.errors import (
            AuthKeyUnregisteredError,
            ChannelPrivateError,
            FloodWaitError,
            UserBannedInChannelError,
            UserDeactivatedBanError,
        )
        from telethon.tl.functions.channels import JoinChannelRequest
        from telethon.tl.functions.messages import SendReactionRequest
        from telethon.tl.types import ReactionEmoji

        target = self._resolve_target(self.row)
        try:
            await self.client(JoinChannelRequest(target))
            await asyncio.sleep(random.uniform(4.0, 9.0))

            messages = await self.client.get_messages(target, limit=1)
            if messages:
                last_msg = messages[0]
                try:
                    await asyncio.sleep(random.uniform(2.0, 6.0))
                    await self.client(
                        SendReactionRequest(
                            peer=target,
                            msg_id=last_msg.id,
                            reaction=[ReactionEmoji(emoticon=emoticon)],
                        )
                    )
                except Exception:
                    pass

            return "joined", 0, ""
        except FloodWaitError as e:
            return "flood_wait", int(e.seconds), f"FloodWait {e.seconds}s"
        except (UserDeactivatedBanError, AuthKeyUnregisteredError) as e:
            return "banned", 0, str(e)
        except (ChannelPrivateError, UserBannedInChannelError) as e:
            return "failed", 0, str(e)
        except Exception as e:
            return "failed", 0, f"{type(e).__name__}: {e}"

    async def leave_target(self) -> tuple[str, int, str]:
        if self.client is None:
            return "failed", 0, "client_not_connected"
        from telethon.errors import (
            AuthKeyUnregisteredError,
            FloodWaitError,
            UserDeactivatedBanError,
        )
        from telethon.tl.functions.channels import LeaveChannelRequest

        target = self._resolve_target(self.row)
        try:
            await self.client(LeaveChannelRequest(target))
            return "left", 0, ""
        except FloodWaitError as e:
            return "flood_wait", int(e.seconds), f"FloodWait {e.seconds}s"
        except (UserDeactivatedBanError, AuthKeyUnregisteredError) as e:
            return "banned", 0, str(e)
        except Exception as e:
            return "failed", 0, f"{type(e).__name__}: {e}"

    async def sync_profile_once(self) -> bool:
        if self.client is None:
            return False
        from telethon.tl.functions.account import UpdateProfileRequest
        from telethon.tl.functions.photos import UploadProfilePhotoRequest

        first_name = str(self.row.get("first_name") or "").strip()
        last_name = str(self.row.get("last_name") or "").strip()
        photo_path = str(self.row.get("photo_path") or "").strip()
        changed = False

        if first_name or last_name:
            await asyncio.sleep(random.uniform(3.0, 7.0))
            await self.client(
                UpdateProfileRequest(
                    first_name=first_name,
                    last_name=last_name,
                    about="",
                )
            )
            changed = True

        if photo_path and os.path.isfile(photo_path):
            await asyncio.sleep(random.uniform(3.0, 7.0))
            uploaded = await self.client.upload_file(photo_path)
            await self.client(UploadProfilePhotoRequest(file=uploaded))
            changed = True

        return changed


async def _import_json_file_if_present(db: Database, settings: Any, json_path: Path, chunk_size: int = 500) -> int:
    if not json_path.exists():
        return 0
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not parse %s: %s", json_path, exc)
        return 0

    if not isinstance(data, list):
        return 0

    env_api_id = os.getenv("API_ID") or getattr(settings, "telethon_api_id", None) or getattr(settings, "api_id", None)
    env_api_hash = os.getenv("API_HASH") or getattr(settings, "telethon_api_hash", None) or getattr(settings, "api_hash", None)

    imported = 0
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        session_str = str(item.get("session_str") or item.get("session") or item.get("session_path") or "").strip()
        if not session_str or session_str == "YOUR_STRING_SESSION_HERE":
            continue

        api_id = item.get("api_id") or env_api_id
        api_hash = item.get("api_hash") or env_api_hash
        if not api_id or not api_hash:
            continue

        label = str(item.get("label") or item.get("id") or item.get("phone") or f"acc_{idx + 1}").strip()
        phone = str(item.get("phone") or "").strip()
        first_name = str(item.get("first_name") or "").strip()
        last_name = str(item.get("last_name") or "").strip()
        photo_path = str(item.get("photo_path") or "").strip()
        proxy = item.get("proxy") or item.get("proxy_url") or None

        status_raw = str(item.get("status") or "active").strip()
        cooldown_sec = 0
        db_status = "active"
        if status_raw.startswith("flood_"):
            m = re.search(r"(\d+)", status_raw)
            cooldown_sec = int(m.group(1)) if m else 60
        elif status_raw in ("banned", "disabled", "unauthorized", "needs_review"):
            db_status = status_raw

        ok, _, wid = await db.add_worker_account(
            label=label,
            session_path=session_str,
            api_id=int(api_id),
            api_hash=str(api_hash),
            phone=phone,
            first_name=first_name,
            last_name=last_name,
            photo_path=photo_path,
            proxy=proxy,
            shield_enabled=bool(item.get("shield_enabled", True)),
        )
        if ok and wid is not None:
            imported += 1
            if cooldown_sec > 0 or db_status != "active":
                await db.set_worker_status(wid, db_status, cooldown_seconds=cooldown_sec, error_msg=status_raw)

        if imported > 0 and imported % chunk_size == 0:
            await asyncio.sleep(0.05)

    return imported


async def sync_accounts_json_to_db(db: Database, settings: Any) -> None:
    total = 0
    for path in (Path("import_accounts.json"), Path("accounts.json")):
        total += await _import_json_file_if_present(db, settings, path, chunk_size=500)
    if total:
        logger.info("Imported %s worker account(s) from JSON files", total)


def configure_logging(log_path: Path | str) -> None:
    resolved_log_path = Path(log_path)
    resolved_log_path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")

    file_handler = RotatingFileHandler(
        resolved_log_path,
        maxBytes=3_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(stream_handler)


async def post_init(application: Application) -> None:
    settings = application.bot_data["settings"]
    db = Database(Path(settings.database_path))
    await db.connect()
    if getattr(settings, "required_chats", None):
        await db.seed_required_chats(settings.required_chats)
    await sync_accounts_json_to_db(db, settings)
    get_colors_fn = getattr(db, "get_button_colors", None)
    if callable(get_colors_fn):
        try:
            colors = await get_colors_fn()
            if isinstance(colors, dict):
                application.bot_data["button_colors"] = colors
        except Exception:
            logger.warning("Could not load button colors on startup")
    application.bot_data["db"] = db

    await application.bot.set_my_commands([
        BotCommand("start", "فتح القائمة الرئيسية"),
        BotCommand("stop", "إيقاف رسائل الإذاعة الاختيارية"),
        BotCommand("cancel", "إلغاء العملية الحالية"),
    ])
    logger.info("Bot initialized. Database: %s", settings.database_path)


async def post_shutdown(application: Application) -> None:
    db: Database | None = application.bot_data.get("db")
    if db is not None:
        await db.close()
    logger.info("Bot shutdown complete")


async def backup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db: Database | None = context.application.bot_data.get("db")
    settings = context.application.bot_data.get("settings")
    if db is None or settings is None:
        logger.warning("Skipping scheduled backup: database or settings not initialized")
        return

    try:
        backup_dir = Path(settings.database_path).parent / "backups"
        backup_path = await db.create_backup(backup_dir)
        logger.info("SQLite backup created: %s", backup_path)
    except Exception:
        logger.exception("Scheduled SQLite backup failed")


async def worker_join_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        return

    if (await db.get_setting("fake_accounts_auto_enabled", "0")) != "1":
        return

    due_joins = await db.get_due_worker_joins(limit=3)
    for item in due_joins:
        worker_id = int(item["worker_id"])
        assignment_id = int(item["assignment_id"])
        emoji = str(item.get("react_emoji") or "👍")
        try:
            async with TelethonWorkerShield(item) as shield:
                status, wait_sec, err = await shield.join_and_react_last_post(emoticon=emoji)

            if status == "joined":
                await db.mark_worker_joined(assignment_id=assignment_id, worker_id=worker_id)
            elif status == "flood_wait":
                await db.set_worker_status(worker_id, "active", cooldown_seconds=max(30, wait_sec), error_msg=err)
            elif status == "banned":
                await db.set_worker_status(worker_id, "banned", cooldown_seconds=0, error_msg=err)
            else:
                await db.set_worker_status(worker_id, "active", cooldown_seconds=120, error_msg=err)
        except PermissionError:
            await db.set_worker_status(worker_id, "unauthorized", cooldown_seconds=0, error_msg="unauthorized")
        except Exception as exc:
            logger.warning("Worker join error (worker_id=%s): %s", worker_id, exc)
            await db.set_worker_status(worker_id, "active", cooldown_seconds=120, error_msg=str(exc))

        await asyncio.sleep(random.uniform(6.0, 14.0))


async def worker_leave_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        return

    due_leaves = await db.get_due_worker_leaves(limit=3)
    for item in due_leaves:
        worker_id = int(item["worker_id"])
        assignment_id = int(item["assignment_id"])
        try:
            async with TelethonWorkerShield(item) as shield:
                status, wait_sec, err = await shield.leave_target()

            if status == "left":
                await db.mark_worker_left(assignment_id=assignment_id, worker_id=worker_id)
            elif status == "flood_wait":
                await db.set_worker_status(worker_id, "active", cooldown_seconds=max(30, wait_sec), error_msg=err)
            elif status == "banned":
                await db.set_worker_status(worker_id, "banned", cooldown_seconds=0, error_msg=err)
        except PermissionError:
            await db.set_worker_status(worker_id, "unauthorized", cooldown_seconds=0, error_msg="unauthorized")
        except Exception as exc:
            logger.warning("Worker leave error (worker_id=%s): %s", worker_id, exc)

        await asyncio.sleep(random.uniform(6.0, 14.0))


async def worker_recover_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db: Database | None = context.application.bot_data.get("db")
    if db is None:
        return
    try:
        recovered = await db.recover_expired_worker_floods()
        if recovered:
            logger.info("Recovered %s worker account(s) after cooldown", recovered)
    except Exception:
        logger.exception("Failed recovering expired worker cooldowns")


async def run_profile_sync_batch(db: Database, limit: int = 10) -> int:
    rows = await db.get_workers_for_profile_sync(limit=limit)
    updated = 0
    for row in rows:
        wid = int(row["worker_id"])
        try:
            async with TelethonWorkerShield(row) as shield:
                did_update = await shield.sync_profile_once()
            if did_update:
                updated += 1
            await db.set_worker_status(wid, "active", cooldown_seconds=0, error_msg="")
        except PermissionError:
            await db.set_worker_status(wid, "unauthorized", cooldown_seconds=0, error_msg="unauthorized")
        except Exception as exc:
            logger.warning("Profile sync error (worker_id=%s): %s", wid, exc)
            await db.set_worker_status(wid, "active", cooldown_seconds=120, error_msg=str(exc))
        await asyncio.sleep(random.uniform(5.0, 10.0))
    return updated


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    update_id = getattr(update, "update_id", None)
    if error:
        logger.error(
            "Unhandled update exception (update_id=%s)",
            update_id,
            exc_info=(type(error), error, error.__traceback__),
        )
    else:
        logger.error("Unhandled update exception without error details (update_id=%s)", update_id)


def main() -> None:
    settings = load_settings()
    configure_logging(settings.log_path)

    bot_token = os.getenv("BOT_TOKEN") or settings.bot_token
    if not bot_token:
        raise RuntimeError("BOT_TOKEN is missing in configuration.")

    application = (
        Application.builder()
        .token(bot_token)
        .concurrent_updates(16)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    resolved_admin_id = getattr(settings, "admin_id", None) or _DEFAULT_ADMIN_ID
    application.bot_data["settings"] = settings
    application.bot_data["admin_id"] = resolved_admin_id
    application.bot_data["contact_username"] = settings.contact_username
    application.bot_data["broadcast_delay"] = settings.broadcast_delay
    application.bot_data["retention_hours"] = settings.retention_hours
    application.bot_data["rate_limiter"] = RateLimiter(
        max_events=_DEFAULT_RATE_LIMIT_MAX_EVENTS,
        period_seconds=_DEFAULT_RATE_LIMIT_PERIOD_SECONDS,
    )

    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("stop", stop_command))
    application.add_handler(CommandHandler("cancel", cancel_command))
    application.add_handler(CommandHandler("sessions", _sessions_cmd))

    application.add_handler(CallbackQueryHandler(membership_callback, pattern=r"^membership:"))
    application.add_handler(CallbackQueryHandler(user_callback, pattern=r"^user:"))
    application.add_handler(CallbackQueryHandler(campaign_callback, pattern=r"^campaigns:"))
    application.add_handler(CallbackQueryHandler(admin_callback, pattern=r"^admin:"))

    application.add_handler(PreCheckoutQueryHandler(precheckout_handler))
    application.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment_handler))
    application.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA, handle_web_app_data))
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, message_router))
    application.add_error_handler(error_handler)

    if application.job_queue:
        application.job_queue.run_repeating(
            process_due_claims,
            interval=_CLAIM_CHECK_INTERVAL_SECONDS,
            first=45,
            name="verify_pending_campaign_claims",
        )
        application.job_queue.run_repeating(
            worker_join_job,
            interval=_WORKER_JOIN_INTERVAL_SECONDS,
            first=60,
            name="worker_join_and_react_loop",
        )
        application.job_queue.run_repeating(
            worker_leave_job,
            interval=_WORKER_LEAVE_INTERVAL_SECONDS,
            first=90,
            name="worker_scheduled_leave_loop",
        )
        application.job_queue.run_repeating(
            worker_recover_job,
            interval=_WORKER_RECOVER_INTERVAL_SECONDS,
            first=120,
            name="worker_cooldown_recovery_loop",
        )
        application.job_queue.run_repeating(
            backup_job,
            interval=_BACKUP_INTERVAL_SECONDS,
            first=90,
            name="sqlite_daily_backup",
        )
    else:
        raise RuntimeError("JobQueue is unavailable. Install python-telegram-bot[job-queue].")

    logger.info("Starting Telegram polling")
    application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
