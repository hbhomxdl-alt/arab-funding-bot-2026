from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sqlite3
from typing import Any

import aiosqlite


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Single-connection SQLite layer; writes are serialized and transactional."""

    def __init__(self, path: Path):
        self.path = path
        self.conn: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(self.path, timeout=30.0)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA foreign_keys=ON")
        await self.conn.execute("PRAGMA busy_timeout=5000")
        await self._create_schema()

    async def close(self) -> None:
        conn = self.conn
        self.conn = None
        if conn is not None:
            await conn.close()

    def _db(self) -> aiosqlite.Connection:
        if self.conn is None:
            raise RuntimeError("Database is not connected")
        return self.conn

    async def _ensure_column(self, table: str, column: str, ddl: str) -> None:
        db = self._db()
        cur = await db.execute(f"PRAGMA table_info({table})")
        cols = {str(r["name"]) for r in await cur.fetchall()}
        if column not in cols:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")

    async def _create_schema(self) -> None:
        db = self._db()
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT NOT NULL DEFAULT '',
                balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0),
                join_debt INTEGER NOT NULL DEFAULT 0 CHECK(join_debt >= 0),
                referred_by INTEGER,
                created_at TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                is_banned INTEGER NOT NULL DEFAULT 0,
                broadcast_enabled INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS transactions (
                tx_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                kind TEXT NOT NULL,
                ref_id TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_transactions_user ON transactions(user_id, tx_id DESC);

            CREATE TABLE IF NOT EXISTS campaigns (
                campaign_id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                chat_id TEXT NOT NULL,
                chat_title TEXT NOT NULL,
                public_link TEXT NOT NULL,
                campaign_mode TEXT NOT NULL DEFAULT 'slow',
                target_members INTEGER NOT NULL CHECK(target_members > 0),
                reward_per_member INTEGER NOT NULL CHECK(reward_per_member > 0),
                funded_remaining INTEGER NOT NULL CHECK(funded_remaining >= 0),
                paid_members INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending_review',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(owner_id) REFERENCES users(user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_campaigns_status ON campaigns(status, campaign_id DESC);

            CREATE TABLE IF NOT EXISTS campaign_claims (
                claim_id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                claimed_at TEXT NOT NULL,
                verified_at TEXT,
                last_checked_at TEXT,
                clawed_back_at TEXT,
                clawed_back_points INTEGER NOT NULL DEFAULT 0,
                UNIQUE(campaign_id, user_id),
                FOREIGN KEY(campaign_id) REFERENCES campaigns(campaign_id),
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_claims_pending ON campaign_claims(status, claimed_at);

            CREATE TABLE IF NOT EXISTS referrals (
                referred_id INTEGER PRIMARY KEY,
                inviter_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(referred_id) REFERENCES users(user_id),
                FOREIGN KEY(inviter_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS daily_rewards (
                user_id INTEGER NOT NULL,
                reward_date TEXT NOT NULL,
                amount INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(user_id, reward_date),
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS gift_codes (
                code TEXT PRIMARY KEY,
                creator_id INTEGER NOT NULL,
                points INTEGER NOT NULL CHECK(points > 0),
                max_uses INTEGER NOT NULL CHECK(max_uses > 0),
                used_count INTEGER NOT NULL DEFAULT 0 CHECK(used_count >= 0),
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                FOREIGN KEY(creator_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS gift_claims (
                code TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                points INTEGER NOT NULL,
                claimed_at TEXT NOT NULL,
                PRIMARY KEY(code, user_id),
                FOREIGN KEY(code) REFERENCES gift_codes(code),
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS required_chats (
                chat_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                invite_url TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS admin_logs (
                log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS banned_users (
                user_id INTEGER PRIMARY KEY,
                reason TEXT NOT NULL DEFAULT '',
                banned_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            """
        )
        await self._ensure_column("users", "join_debt", "join_debt INTEGER NOT NULL DEFAULT 0 CHECK(join_debt >= 0)")
        await self._ensure_column("campaigns", "campaign_mode", "campaign_mode TEXT NOT NULL DEFAULT 'slow'")
        await self._ensure_column("campaign_claims", "clawed_back_at", "clawed_back_at TEXT")
        await self._ensure_column("campaign_claims", "clawed_back_points", "clawed_back_points INTEGER NOT NULL DEFAULT 0")

        default_ranks = {
            "1": {"points": 500, "invites": 25},
            "2": {"points": 300, "invites": 15},
            "3": {"points": 200, "invites": 10},
            "4": {"points": 100, "invites": 5},
            "5": {"points": 50, "invites": 3},
        }
        default_labels = {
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

        defaults = {
            "daily_reward": "5",
            "referral_inviter_reward": "10",
            "referral_new_user_reward": "5",
            "default_campaign_reward": "20",
            "forced_join_reward": "30",
            "slow_join_reward": "20",
            "transfer_min": "10",
            "transfer_max": "50000",
            "transfer_fee": "5",
            "rank_config": json.dumps(default_ranks, ensure_ascii=False),
            "button_labels": json.dumps(default_labels, ensure_ascii=False),
            "maintenance": "0",
        }
        for key, value in defaults.items():
            await db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value))
        await db.commit()

    async def get_button_labels(self) -> dict[str, str]:
        defaults = {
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
        raw = await self.get_setting("button_labels", "")
        if not raw:
            return defaults
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if isinstance(k, str) and isinstance(v, str) and v.strip():
                        defaults[k] = v.strip()
        except Exception:
            pass
        return defaults

    async def set_button_label(self, button_key: str, new_label: str) -> None:
        labels = await self.get_button_labels()
        labels[button_key] = new_label.strip()
        await self.set_setting("button_labels", json.dumps(labels, ensure_ascii=False))

    async def get_rank_config(self) -> dict[str, dict[str, int]]:
        defaults = {
            "1": {"points": 500, "invites": 25},
            "2": {"points": 300, "invites": 15},
            "3": {"points": 200, "invites": 10},
            "4": {"points": 100, "invites": 5},
            "5": {"points": 50, "invites": 3},
        }
        raw = await self.get_setting("rank_config", "")
        if not raw:
            return defaults
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for pos in ("1", "2", "3", "4", "5"):
                    item = parsed.get(pos)
                    if isinstance(item, dict):
                        defaults[pos]["points"] = max(0, int(item.get("points", defaults[pos]["points"])))
                        defaults[pos]["invites"] = max(0, int(item.get("invites", defaults[pos]["invites"])))
        except Exception:
            pass
        return defaults

    async def set_rank_value(self, pos: str, field: str, value: int) -> None:
        if pos not in ("1", "2", "3", "4", "5") or field not in ("points", "invites"):
            return
        cfg = await self.get_rank_config()
        cfg[pos][field] = max(0, int(value))
        await self.set_setting("rank_config", json.dumps(cfg, ensure_ascii=False))

    async def seed_required_chats(self, chats: list[tuple[str, str]]) -> None:
        async with self.lock:
            db = self._db()
            for chat_id, url in chats:
                await db.execute(
                    "INSERT OR IGNORE INTO required_chats(chat_id,title,invite_url,active) VALUES(?,?,?,1)",
                    (chat_id, chat_id, url),
                )
            await db.commit()

    async def ensure_user(
        self,
        user_id: int,
        username: str | None,
        first_name: str,
        referrer: int | None = None,
    ) -> bool:
        async with self.lock:
            db = self._db()
            cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
            exists = await cur.fetchone()
            now = utc_now()
            if exists:
                await db.execute(
                    "UPDATE users SET username=?, first_name=?, last_seen=?, broadcast_enabled=1 WHERE user_id=?",
                    (username, first_name or "", now, user_id),
                )
                await db.commit()
                return False

            valid_ref_id: int | None = None
            if referrer is not None and referrer != user_id:
                ref_cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (referrer,))
                if await ref_cur.fetchone():
                    valid_ref_id = referrer

            await db.execute(
                "INSERT INTO users(user_id,username,first_name,referred_by,created_at,last_seen) VALUES(?,?,?,?,?,?)",
                (user_id, username, first_name or "", valid_ref_id, now, now),
            )
            await db.commit()
            return True

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        cur = await self._db().execute("SELECT * FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        cleaned = (username or "").strip().lstrip("@").lower()
        if not cleaned:
            return None
        cur = await self._db().execute("SELECT * FROM users WHERE LOWER(username)=?", (cleaned,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def is_banned(self, user_id: int) -> bool:
        cur = await self._db().execute(
            "SELECT 1 FROM users u "
            "LEFT JOIN banned_users b ON b.user_id = u.user_id "
            "WHERE u.user_id=? AND (u.is_banned=1 OR b.user_id IS NOT NULL)",
            (user_id,),
        )
        row = await cur.fetchone()
        return bool(row)

    async def get_setting(self, key: str, default: str = "0") -> str:
        cur = await self._db().execute("SELECT value FROM settings WHERE key=?", (key,))
        row = await cur.fetchone()
        return str(row[0]) if row and row[0] is not None else default

    async def set_setting(self, key: str, value: str) -> None:
        async with self.lock:
            await self._db().execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            await self._db().commit()

    async def _credit_with_join_debt_tx(
        self,
        db: aiosqlite.Connection,
        user_id: int,
        amount: int,
        kind: str,
        note: str,
        ref_id: str | None,
        now: str,
    ) -> int:
        cur = await db.execute("SELECT balance, join_debt FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if not row:
            return 0

        bal = int(row["balance"])
        debt = int(row["join_debt"])

        if debt > 0:
            repaid = min(debt, amount)
            new_debt = debt - repaid
            credited = amount - repaid
            new_bal = bal + credited
            await db.execute(
                "UPDATE users SET balance=?, join_debt=? WHERE user_id=?",
                (new_bal, new_debt, user_id),
            )
            await db.execute(
                "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                (user_id, -repaid, "join_debt_repay", ref_id, f"استقطاع سالب نقاط الانضمام ({note})", now),
            )
            if credited > 0:
                await db.execute(
                    "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                    (user_id, credited, kind, ref_id, note, now),
                )
            return new_bal

        new_bal = bal + amount
        await db.execute("UPDATE users SET balance=? WHERE user_id=?", (new_bal, user_id))
        await db.execute(
            "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
            (user_id, amount, kind, ref_id, note, now),
        )
        return new_bal

    async def change_points(
        self,
        user_id: int,
        amount: int,
        kind: str,
        note: str,
        ref_id: str | None = None,
    ) -> tuple[bool, int]:
        if amount == 0:
            user = await self.get_user(user_id)
            return (user is not None, int(user["balance"]) if user else 0)

        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
                row = await cur.fetchone()
                if not row:
                    await db.rollback()
                    return False, 0

                now = utc_now()
                if amount > 0:
                    new_balance = await self._credit_with_join_debt_tx(db, user_id, amount, kind, note, ref_id, now)
                    await db.commit()
                    return True, new_balance

                new_balance = int(row[0]) + amount
                if new_balance < 0:
                    await db.rollback()
                    return False, int(row[0])

                await db.execute("UPDATE users SET balance=? WHERE user_id=?", (new_balance, user_id))
                await db.execute(
                    "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                    (user_id, amount, kind, ref_id, note, now),
                )
                await db.commit()
                return True, new_balance
            except Exception:
                await db.rollback()
                raise

    async def transfer_points(self, sender_id: int, receiver_id: int, amount: int, fee: int) -> tuple[bool, str, int]:
        if sender_id == receiver_id:
            return False, "لا يمكنك التحويل لنفس حسابك.", 0
        if amount <= 0 or fee < 0:
            return False, "قيمة التحويل غير صحيحة.", 0
        total_deduct = amount + fee

        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                scur = await db.execute("SELECT balance FROM users WHERE user_id=?", (sender_id,))
                srow = await scur.fetchone()
                if not srow:
                    await db.rollback()
                    return False, "حساب المرسل غير موجود.", 0

                s_bal = int(srow[0])
                if s_bal < total_deduct:
                    await db.rollback()
                    return False, f"رصيدك غير كافٍ. المطلوب {total_deduct} نقطة (شامل العمولة {fee}).", s_bal

                rcur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (receiver_id,))
                if not await rcur.fetchone():
                    await db.rollback()
                    return False, "المستلم غير مسجل في البوت.", s_bal

                now = utc_now()
                new_sender_bal = s_bal - total_deduct
                await db.execute("UPDATE users SET balance=? WHERE user_id=?", (new_sender_bal, sender_id))
                await db.execute(
                    "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                    (sender_id, -amount, "transfer_out", str(receiver_id), f"تحويل نقاط إلى {receiver_id}", now),
                )
                if fee > 0:
                    await db.execute(
                        "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                        (sender_id, -fee, "transfer_fee", str(receiver_id), f"عمولة تحويل إلى {receiver_id}", now),
                    )
                await self._credit_with_join_debt_tx(
                    db, receiver_id, amount, "transfer_in", f"تحويل نقاط من {sender_id}", str(sender_id), now
                )
                await db.commit()
                return True, "تم التحويل بنجاح.", new_sender_bal
            except Exception:
                await db.rollback()
                raise

    async def _get_int_setting_tx(self, db: aiosqlite.Connection, key: str, default: int) -> int:
        cur = await db.execute("SELECT value FROM settings WHERE key=?", (key,))
        row = await cur.fetchone()
        if not row or row[0] is None:
            return default
        try:
            return max(0, int(row[0]))
        except (TypeError, ValueError):
            return default

    async def activate_referral(self, referred_id: int) -> bool:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT referred_by FROM users WHERE user_id=?", (referred_id,))
                row = await cur.fetchone()
                if not row or not row[0]:
                    await db.rollback()
                    return False

                inviter_id = int(row[0])
                cur = await db.execute("SELECT referred_id FROM referrals WHERE referred_id=?", (referred_id,))
                if await cur.fetchone():
                    await db.rollback()
                    return False

                inviter_reward = await self._get_int_setting_tx(db, "referral_inviter_reward", 10)
                new_reward = await self._get_int_setting_tx(db, "referral_new_user_reward", 5)
                now = utc_now()

                await db.execute(
                    "INSERT INTO referrals(referred_id,inviter_id,created_at) VALUES(?,?,?)",
                    (referred_id, inviter_id, now),
                )
                for uid, amount, kind, note in (
                    (inviter_id, inviter_reward, "referral", f"إحالة المستخدم {referred_id}"),
                    (referred_id, new_reward, "welcome_referral", "مكافأة التسجيل عبر الإحالة"),
                ):
                    if amount > 0:
                        await self._credit_with_join_debt_tx(db, uid, amount, kind, note, str(referred_id), now)
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise

    async def claim_daily(self, user_id: int, reward: int, local_date: str) -> tuple[bool, int]:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute(
                    "SELECT 1 FROM daily_rewards WHERE user_id=? AND reward_date=?",
                    (user_id, local_date),
                )
                if await cur.fetchone():
                    cur = await db.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
                    row = await cur.fetchone()
                    await db.rollback()
                    return False, int(row[0]) if row else 0

                now = utc_now()
                await db.execute(
                    "INSERT INTO daily_rewards(user_id,reward_date,amount,created_at) VALUES(?,?,?,?)",
                    (user_id, local_date, reward, now),
                )
                balance = await self._credit_with_join_debt_tx(db, user_id, reward, "daily", "الهدية اليومية", local_date, now)
                await db.commit()
                return True, balance
            except Exception:
                await db.rollback()
                raise

    async def create_gift_code(self, creator_id: int, points: int, max_uses: int) -> str:
        if points <= 0 or max_uses <= 0:
            raise ValueError("points and max_uses must be positive")
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                now = utc_now()
                for _ in range(10):
                    code = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8]
                    if not code:
                        continue
                    cur = await db.execute("SELECT 1 FROM gift_codes WHERE code=?", (code,))
                    if await cur.fetchone():
                        continue
                    await db.execute(
                        "INSERT INTO gift_codes(code,creator_id,points,max_uses,used_count,active,created_at) "
                        "VALUES(?,?,?,?,0,1,?)",
                        (code, creator_id, points, max_uses, now),
                    )
                    await db.commit()
                    return code
                raise RuntimeError("Could not generate unique gift code")
            except Exception:
                await db.rollback()
                raise

    async def claim_gift_code(self, code: str, user_id: int) -> tuple[str, int, int]:
        normalized = (code or "").strip()
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur_bal = await db.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
                bal_row = await cur_bal.fetchone()
                current_bal = int(bal_row[0]) if bal_row else 0

                cur = await db.execute("SELECT * FROM gift_codes WHERE code=?", (normalized,))
                gift = await cur.fetchone()
                if not gift or int(gift["active"]) != 1:
                    await db.rollback()
                    return "invalid", 0, current_bal

                if int(gift["used_count"]) >= int(gift["max_uses"]):
                    await db.rollback()
                    return "exhausted", 0, current_bal

                already = await db.execute(
                    "SELECT 1 FROM gift_claims WHERE code=? AND user_id=?",
                    (normalized, user_id),
                )
                if await already.fetchone():
                    await db.rollback()
                    return "already_claimed", 0, current_bal

                points = int(gift["points"])
                now = utc_now()
                await db.execute(
                    "INSERT INTO gift_claims(code,user_id,points,claimed_at) VALUES(?,?,?,?)",
                    (normalized, user_id, points, now),
                )
                await db.execute(
                    "UPDATE gift_codes SET used_count = used_count + 1 WHERE code=?",
                    (normalized,),
                )
                new_balance = await self._credit_with_join_debt_tx(
                    db, user_id, points, "gift", f"هدية رابط ({normalized})", normalized, now
                )
                await db.commit()
                return "claimed", points, new_balance
            except Exception:
                await db.rollback()
                raise

    async def list_gift_codes(self, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            "SELECT * FROM gift_codes ORDER BY rowid DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def create_campaign(
        self,
        owner_id: int,
        chat_id: str,
        chat_title: str,
        public_link: str,
        target: int,
        reward: int,
        campaign_mode: str = "slow",
    ) -> tuple[bool, int, int]:
        budget = target * reward
        mode_val = "forced" if campaign_mode == "forced" else "slow"
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT balance FROM users WHERE user_id=?", (owner_id,))
                row = await cur.fetchone()
                if not row or int(row[0]) < budget:
                    await db.rollback()
                    return False, 0, int(row[0]) if row else 0

                now = utc_now()
                new_balance = int(row[0]) - budget
                await db.execute("UPDATE users SET balance=? WHERE user_id=?", (new_balance, owner_id))
                cur = await db.execute(
                    "INSERT INTO campaigns(owner_id,chat_id,chat_title,public_link,campaign_mode,target_members,reward_per_member,funded_remaining,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (owner_id, chat_id, chat_title, public_link, mode_val, target, reward, budget, now, now),
                )
                campaign_id = int(cur.lastrowid)
                await db.execute(
                    "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                    (owner_id, -budget, "campaign_fund", str(campaign_id), f"حجز ميزانية الحملة #{campaign_id}", now),
                )
                await db.commit()
                return True, campaign_id, new_balance
            except Exception:
                await db.rollback()
                raise

    async def get_campaign(self, campaign_id: int) -> dict[str, Any] | None:
        cur = await self._db().execute("SELECT * FROM campaigns WHERE campaign_id=?", (campaign_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def list_campaigns(self, status: str | None = None, limit: int = 15) -> list[dict[str, Any]]:
        if status:
            cur = await self._db().execute(
                "SELECT * FROM campaigns WHERE status=? ORDER BY campaign_id DESC LIMIT ?",
                (status, limit),
            )
        else:
            cur = await self._db().execute(
                "SELECT * FROM campaigns ORDER BY campaign_id DESC LIMIT ?",
                (limit,),
            )
        return [dict(r) for r in await cur.fetchall()]

    async def list_user_campaigns(self, owner_id: int, limit: int = 12) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            "SELECT * FROM campaigns WHERE owner_id=? ORDER BY campaign_id DESC LIMIT ?",
            (owner_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_available_campaigns_for_user(
        self,
        user_id: int,
        mode: str = "slow",
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            """
            SELECT c.* FROM campaigns c
            WHERE c.status = 'active'
              AND c.owner_id != ?
              AND c.paid_members < c.target_members
              AND c.funded_remaining >= c.reward_per_member
              AND (? = 'all' OR COALESCE(c.campaign_mode, 'slow') = ?)
              AND NOT EXISTS (
                  SELECT 1 FROM campaign_claims cc
                  WHERE cc.campaign_id = c.campaign_id AND cc.user_id = ?
              )
            ORDER BY c.campaign_id DESC LIMIT ?
            """,
            (user_id, mode, mode, user_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def list_active_forced_campaigns(self, limit: int = 20) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            """
            SELECT * FROM campaigns
            WHERE status = 'active'
              AND campaign_mode = 'forced'
              AND paid_members < target_members
              AND funded_remaining >= reward_per_member
            ORDER BY campaign_id DESC LIMIT ?
            """,
            (limit,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def update_campaign_status(self, campaign_id: int, status: str) -> bool:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT * FROM campaigns WHERE campaign_id=?", (campaign_id,))
                campaign = await cur.fetchone()
                if not campaign:
                    await db.rollback()
                    return False

                old_status = str(campaign["status"])
                now = utc_now()
                if status == "cancelled" and old_status != "cancelled":
                    refund = int(campaign["funded_remaining"])
                    owner_id = int(campaign["owner_id"])
                    if refund > 0:
                        await self._credit_with_join_debt_tx(
                            db,
                            owner_id,
                            refund,
                            "campaign_refund",
                            f"استرداد المتبقي من الحملة #{campaign_id}",
                            str(campaign_id),
                            now,
                        )
                    await db.execute(
                        "UPDATE campaigns SET funded_remaining=0,status=?,updated_at=? WHERE campaign_id=?",
                        (status, now, campaign_id),
                    )
                    await db.execute(
                        "UPDATE campaign_claims SET status='rejected' WHERE campaign_id=? AND status='pending'",
                        (campaign_id,),
                    )
                else:
                    await db.execute(
                        "UPDATE campaigns SET status=?,updated_at=? WHERE campaign_id=?",
                        (status, now, campaign_id),
                    )
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise

    async def create_claim(self, campaign_id: int, user_id: int) -> bool:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute(
                    "SELECT c.owner_id,c.status,c.paid_members,c.target_members,c.funded_remaining, "
                    "(SELECT COUNT(*) FROM campaign_claims cc WHERE cc.campaign_id=c.campaign_id AND cc.status='pending') AS pending_count "
                    "FROM campaigns c WHERE c.campaign_id=?",
                    (campaign_id,),
                )
                campaign = await cur.fetchone()
                if (
                    not campaign
                    or campaign["status"] != "active"
                    or int(campaign["owner_id"]) == user_id
                    or int(campaign["paid_members"]) + int(campaign["pending_count"]) >= int(campaign["target_members"])
                    or int(campaign["funded_remaining"]) <= 0
                ):
                    await db.rollback()
                    return False

                await db.execute(
                    "INSERT INTO campaign_claims(campaign_id,user_id,status,claimed_at) VALUES(?,?,'pending',?)",
                    (campaign_id, user_id, utc_now()),
                )
                await db.commit()
                return True
            except aiosqlite.IntegrityError:
                await db.rollback()
                return False
            except Exception:
                await db.rollback()
                raise

    async def get_due_claims(self, older_than_iso: str) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            "SELECT cc.*, c.chat_id, c.reward_per_member, c.status AS campaign_status, c.funded_remaining, c.target_members, c.paid_members "
            "FROM campaign_claims cc JOIN campaigns c ON c.campaign_id=cc.campaign_id "
            "WHERE cc.status='pending' AND cc.claimed_at<=? AND c.status='active' ORDER BY cc.claim_id LIMIT 100",
            (older_than_iso,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_recent_paid_claims(self, since_iso: str, user_id: int | None = None) -> list[dict[str, Any]]:
        if user_id is not None:
            cur = await self._db().execute(
                "SELECT cc.*, c.chat_id, c.chat_title, c.reward_per_member "
                "FROM campaign_claims cc JOIN campaigns c ON c.campaign_id=cc.campaign_id "
                "WHERE cc.status='paid' AND cc.user_id=? AND cc.clawed_back_at IS NULL "
                "AND cc.verified_at IS NOT NULL AND cc.verified_at>=? ORDER BY cc.claim_id ASC LIMIT 50",
                (user_id, since_iso),
            )
        else:
            cur = await self._db().execute(
                "SELECT cc.*, c.chat_id, c.chat_title, c.reward_per_member "
                "FROM campaign_claims cc JOIN campaigns c ON c.campaign_id=cc.campaign_id "
                "WHERE cc.status='paid' AND cc.clawed_back_at IS NULL "
                "AND cc.verified_at IS NOT NULL AND cc.verified_at>=? ORDER BY cc.claim_id ASC LIMIT 100",
                (since_iso,),
            )
        return [dict(r) for r in await cur.fetchall()]

    async def clawback_join_reward(self, claim_id: int, campaign_id: int, user_id: int, amount: int) -> int:
        if amount <= 0:
            return 0
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute(
                    "SELECT status, clawed_back_at FROM campaign_claims WHERE claim_id=? AND user_id=?",
                    (claim_id, user_id),
                )
                claim = await cur.fetchone()
                if not claim or str(claim["status"]) != "paid" or claim["clawed_back_at"] is not None:
                    await db.rollback()
                    return 0

                ucur = await db.execute("SELECT balance, join_debt FROM users WHERE user_id=?", (user_id,))
                urow = await ucur.fetchone()
                if not urow:
                    await db.rollback()
                    return 0

                bal = int(urow["balance"])
                debt = int(urow["join_debt"])
                deducted_from_bal = min(bal, amount)
                added_to_debt = amount - deducted_from_bal
                new_bal = bal - deducted_from_bal
                new_debt = debt + added_to_debt
                now = utc_now()

                await db.execute(
                    "UPDATE users SET balance=?, join_debt=? WHERE user_id=?",
                    (new_bal, new_debt, user_id),
                )
                await db.execute(
                    "UPDATE campaign_claims SET status='clawed_back', clawed_back_at=?, clawed_back_points=?, last_checked_at=? "
                    "WHERE claim_id=?",
                    (now, amount, now, claim_id),
                )
                if deducted_from_bal > 0:
                    await db.execute(
                        "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                        (
                            user_id,
                            -deducted_from_bal,
                            "join_leave_clawback",
                            str(campaign_id),
                            f"خصم نقاط الانضمام لمغادرة التمويل #{campaign_id} خلال 24 ساعة",
                            now,
                        ),
                    )
                if added_to_debt > 0:
                    await db.execute(
                        "INSERT INTO transactions(user_id,amount,kind,ref_id,note,created_at) VALUES(?,?,?,?,?,?)",
                        (
                            user_id,
                            -added_to_debt,
                            "join_debt_accrued",
                            str(campaign_id),
                            f"سالب نقاط انضمام ({added_to_debt}) لمغادرة التمويل #{campaign_id} خلال 24 ساعة",
                            now,
                        ),
                    )
                await db.commit()
                return amount
            except Exception:
                await db.rollback()
                raise

    async def pay_claim(self, claim_id: int, campaign_id: int, user_id: int, reward: int) -> bool:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT status FROM campaign_claims WHERE claim_id=?", (claim_id,))
                claim = await cur.fetchone()
                cur = await db.execute(
                    "SELECT funded_remaining,paid_members,target_members,status FROM campaigns WHERE campaign_id=?",
                    (campaign_id,),
                )
                campaign = await cur.fetchone()
                if (
                    not claim
                    or claim[0] != "pending"
                    or not campaign
                    or campaign["status"] != "active"
                    or int(campaign["funded_remaining"]) < reward
                ):
                    await db.rollback()
                    return False

                now = utc_now()
                await self._credit_with_join_debt_tx(
                    db, user_id, reward, "campaign_reward", f"مكافأة الحملة #{campaign_id}", str(campaign_id), now
                )
                paid = int(campaign["paid_members"]) + 1
                remaining = int(campaign["funded_remaining"]) - reward
                status = "completed" if paid >= int(campaign["target_members"]) else "active"
                await db.execute(
                    "UPDATE campaign_claims SET status='paid',verified_at=?,last_checked_at=? WHERE claim_id=?",
                    (now, now, claim_id),
                )
                await db.execute(
                    "UPDATE campaigns SET paid_members=?,funded_remaining=?,status=?,updated_at=? WHERE campaign_id=?",
                    (paid, remaining, status, now, campaign_id),
                )
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise

    async def reject_claim(self, claim_id: int) -> None:
        async with self.lock:
            await self._db().execute(
                "UPDATE campaign_claims SET status='rejected',last_checked_at=? WHERE claim_id=? AND status='pending'",
                (utc_now(), claim_id),
            )
            await self._db().commit()

    async def top_participants(self, limit: int = 5) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            """
            SELECT u.user_id, u.first_name, u.username, u.balance,
                   (SELECT COUNT(*) FROM referrals r WHERE r.inviter_id = u.user_id) AS invites_count,
                   (SELECT COUNT(*) FROM campaign_claims cc WHERE cc.user_id = u.user_id AND cc.status = 'paid') AS joins_count
            FROM users u
            ORDER BY invites_count DESC, joins_count DESC, u.balance DESC
            LIMIT ?
            """,
            (limit,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_required_chats(self) -> list[dict[str, Any]]:
        cur = await self._db().execute("SELECT * FROM required_chats WHERE active=1 ORDER BY title")
        return [dict(r) for r in await cur.fetchall()]

    async def add_required_chat(self, chat_id: str, title: str, invite_url: str) -> None:
        async with self.lock:
            await self._db().execute(
                "INSERT INTO required_chats(chat_id,title,invite_url,active) VALUES(?,?,?,1) "
                "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title,invite_url=excluded.invite_url,active=1",
                (chat_id, title, invite_url),
            )
            await self._db().commit()

    async def remove_required_chat(self, chat_id: str) -> None:
        async with self.lock:
            await self._db().execute("UPDATE required_chats SET active=0 WHERE chat_id=?", (chat_id,))
            await self._db().commit()

    async def get_transactions(self, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            "SELECT * FROM transactions WHERE user_id=? ORDER BY tx_id DESC LIMIT ?",
            (user_id, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def members_participation_report(self, limit: int = 8) -> dict[str, Any]:
        db = self._db()

        async def scalar(query: str, params: tuple[Any, ...] = ()) -> int:
            cur = await db.execute(query, params)
            row = await cur.fetchone()
            return int(row[0] or 0) if row else 0

        joined_count = await scalar("SELECT COUNT(*) FROM campaign_claims WHERE status IN ('paid', 'pending')")
        left_count = await scalar("SELECT COUNT(*) FROM campaign_claims WHERE status IN ('clawed_back', 'rejected')")
        not_joined_users_count = await scalar(
            """
            SELECT COUNT(*) FROM users u
            WHERE NOT EXISTS (
                SELECT 1 FROM campaign_claims cc
                WHERE cc.user_id = u.user_id AND cc.status IN ('paid', 'pending', 'clawed_back')
            )
            """
        )

        cur_joined = await db.execute(
            """
            SELECT cc.user_id, u.first_name, u.username, c.chat_title, cc.status, c.reward_per_member
            FROM campaign_claims cc
            JOIN users u ON u.user_id = cc.user_id
            JOIN campaigns c ON c.campaign_id = cc.campaign_id
            WHERE cc.status IN ('paid', 'pending')
            ORDER BY cc.claim_id DESC LIMIT ?
            """,
            (limit,),
        )
        cur_left = await db.execute(
            """
            SELECT cc.user_id, u.first_name, u.username, c.chat_title, cc.status,
                   COALESCE(NULLIF(cc.clawed_back_points, 0), c.reward_per_member) AS points_val,
                   u.join_debt
            FROM campaign_claims cc
            JOIN users u ON u.user_id = cc.user_id
            JOIN campaigns c ON c.campaign_id = cc.campaign_id
            WHERE cc.status IN ('clawed_back', 'rejected')
            ORDER BY cc.claim_id DESC LIMIT ?
            """,
            (limit,),
        )
        cur_not_joined = await db.execute(
            """
            SELECT u.user_id, u.first_name, u.username
            FROM users u
            WHERE NOT EXISTS (
                SELECT 1 FROM campaign_claims cc
                WHERE cc.user_id = u.user_id AND cc.status IN ('paid', 'pending', 'clawed_back')
            )
            ORDER BY u.last_seen DESC LIMIT ?
            """,
            (limit,),
        )

        return {
            "joined_count": joined_count,
            "left_count": left_count,
            "not_joined_count": not_joined_users_count,
            "joined_items": [dict(r) for r in await cur_joined.fetchall()],
            "left_items": [dict(r) for r in await cur_left.fetchall()],
            "not_joined_items": [dict(r) for r in await cur_not_joined.fetchall()],
        }

    async def admin_stats(self) -> dict[str, int]:
        db = self._db()

        async def scalar(query: str) -> int:
            cur = await db.execute(query)
            row = await cur.fetchone()
            return int(row[0] or 0) if row else 0

        return {
            "users": await scalar("SELECT COUNT(*) FROM users"),
            "points": (
                await scalar("SELECT COALESCE(SUM(balance),0) FROM users")
                + await scalar("SELECT COALESCE(SUM(funded_remaining),0) FROM campaigns WHERE status NOT IN ('cancelled','completed')")
            ),
            "active": await scalar("SELECT COUNT(*) FROM campaigns WHERE status='active'"),
            "pending": await scalar("SELECT COUNT(*) FROM campaigns WHERE status='pending_review'"),
            "completed": await scalar("SELECT COUNT(*) FROM campaigns WHERE status='completed'"),
            "banned": await scalar(
                "SELECT COUNT(*) FROM users u LEFT JOIN banned_users b ON b.user_id=u.user_id "
                "WHERE u.is_banned=1 OR b.user_id IS NOT NULL"
            ),
        }

    async def set_broadcast_enabled(self, user_id: int, enabled: bool) -> None:
        async with self.lock:
            await self._db().execute(
                "UPDATE users SET broadcast_enabled=? WHERE user_id=?",
                (1 if enabled else 0, user_id),
            )
            await self._db().commit()

    async def list_broadcast_users(self) -> list[int]:
        cur = await self._db().execute(
            "SELECT u.user_id FROM users u LEFT JOIN banned_users b ON b.user_id=u.user_id "
            "WHERE u.broadcast_enabled=1 AND u.is_banned=0 AND b.user_id IS NULL"
        )
        return [int(r[0]) for r in await cur.fetchall()]

    async def ban_user(self, user_id: int, reason: str = "") -> bool:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
                if not await cur.fetchone():
                    await db.rollback()
                    return False
                now = utc_now()
                await db.execute("UPDATE users SET is_banned=1 WHERE user_id=?", (user_id,))
                await db.execute(
                    "INSERT OR REPLACE INTO banned_users(user_id,reason,banned_at) VALUES(?,?,?)",
                    (user_id, reason, now),
                )
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise

    async def unban_user(self, user_id: int) -> bool:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,))
                if not await cur.fetchone():
                    await db.rollback()
                    return False
                await db.execute("UPDATE users SET is_banned=0 WHERE user_id=?", (user_id,))
                await db.execute("DELETE FROM banned_users WHERE user_id=?", (user_id,))
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise

    async def user_summary(self, user_id: int) -> dict[str, Any] | None:
        cur = await self._db().execute(
            "SELECT u.*, (SELECT COUNT(*) FROM referrals r WHERE r.inviter_id=u.user_id) AS referrals "
            "FROM users u WHERE user_id=?",
            (user_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def create_backup(self, backup_dir: Path) -> Path:
        """Create a consistent SQLite online backup without blocking the event loop."""
        backup_dir.mkdir(parents=True, exist_ok=True)
        target = backup_dir / f"bot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        source_path = self.path

        def _copy() -> None:
            with sqlite3.connect(source_path) as source, sqlite3.connect(target) as destination:
                source.backup(destination)

        await asyncio.to_thread(_copy)
        cutoff = datetime.now().timestamp() - (7 * 24 * 60 * 60)
        for old_file in backup_dir.glob("bot_*.db"):
            try:
                if old_file != target and old_file.stat().st_mtime < cutoff:
                    old_file.unlink(missing_ok=True)
            except OSError:
                pass
        return target

    async def add_admin_log(self, admin_id: int, action: str, details: str = "") -> None:
        async with self.lock:
            await self._db().execute(
                "INSERT INTO admin_logs(admin_id,action,details,created_at) VALUES(?,?,?,?)",
                (admin_id, action, details, utc_now()),
            )
            await self._db().commit()
