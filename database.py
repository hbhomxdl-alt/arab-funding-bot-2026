from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import random
import secrets
import sqlite3
from typing import Any
import uuid

import aiosqlite

_VALID_USER_LANGS = {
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
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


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
                lang TEXT,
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

            CREATE TABLE IF NOT EXISTS star_payments (
                charge_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                stars_amount INTEGER NOT NULL CHECK(stars_amount > 0),
                points_granted INTEGER NOT NULL CHECK(points_granted > 0),
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );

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

            CREATE TABLE IF NOT EXISTS worker_accounts (
                worker_id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_tag TEXT NOT NULL UNIQUE,
                label TEXT NOT NULL UNIQUE,
                phone TEXT NOT NULL DEFAULT '',
                session_path TEXT NOT NULL,
                api_id INTEGER NOT NULL,
                api_hash TEXT NOT NULL,
                first_name TEXT NOT NULL DEFAULT '',
                last_name TEXT NOT NULL DEFAULT '',
                photo_path TEXT NOT NULL DEFAULT '',
                proxy_json TEXT,
                device_model TEXT NOT NULL DEFAULT 'Samsung SM-J260F',
                system_version TEXT NOT NULL DEFAULT 'Android 8.1.0',
                app_version TEXT NOT NULL DEFAULT '10.14.5',
                shield_enabled INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'active',
                joined_count INTEGER NOT NULL DEFAULT 0,
                cooldown_until TEXT,
                last_used_at TEXT,
                last_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_worker_status ON worker_accounts(status, joined_count, last_used_at);

            CREATE TABLE IF NOT EXISTS campaign_worker_assignments (
                assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id INTEGER NOT NULL,
                worker_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                react_emoji TEXT NOT NULL DEFAULT '👍',
                scheduled_for TEXT NOT NULL,
                joined_at TEXT,
                reacted_at TEXT,
                leave_at TEXT,
                left_at TEXT,
                last_error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(campaign_id, worker_id),
                FOREIGN KEY(campaign_id) REFERENCES campaigns(campaign_id),
                FOREIGN KEY(worker_id) REFERENCES worker_accounts(worker_id)
            );
            CREATE INDEX IF NOT EXISTS idx_worker_assign_status ON campaign_worker_assignments(status, scheduled_for, leave_at);
            """
        )
        await self._ensure_column("users", "lang", "lang TEXT")
        await self._ensure_column("users", "join_debt", "join_debt INTEGER NOT NULL DEFAULT 0 CHECK(join_debt >= 0)")
        await self._ensure_column("campaigns", "campaign_mode", "campaign_mode TEXT NOT NULL DEFAULT 'slow'")
        await self._ensure_column("campaign_claims", "clawed_back_at", "clawed_back_at TEXT")
        await self._ensure_column("campaign_claims", "clawed_back_points", "clawed_back_points INTEGER NOT NULL DEFAULT 0")
        await self._ensure_column("worker_accounts", "phone", "phone TEXT NOT NULL DEFAULT ''")
        await self._ensure_column("worker_accounts", "first_name", "first_name TEXT NOT NULL DEFAULT ''")
        await self._ensure_column("worker_accounts", "last_name", "last_name TEXT NOT NULL DEFAULT ''")
        await self._ensure_column("worker_accounts", "photo_path", "photo_path TEXT NOT NULL DEFAULT ''")
        await self._ensure_column("worker_accounts", "joined_count", "joined_count INTEGER NOT NULL DEFAULT 0")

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
            "stars_points_rate": "50",
            "transfer_min": "10",
            "transfer_max": "50000",
            "transfer_fee": "5",
            "rank_config": json.dumps(default_ranks, ensure_ascii=False),
            "button_labels": json.dumps(default_labels, ensure_ascii=False),
            "button_colors": "{}",
            "maintenance": "0",
            "future_hub_bg": "aurora",
            "fake_accounts_max_limit": "30000",
            "fake_accounts_auto_enabled": "0",
            "fake_stay_min_hours": "24",
            "fake_stay_max_hours": "48",
        }
        for key, value in defaults.items():
            await db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value))
        await db.commit()

    # ================= حفظ وقراءة لغة المستخدم =================

    async def set_user_lang(self, user_id: int, lang: str) -> bool:
        code = str(lang or "").strip().lower().replace("_", "-").split("-", 1)[0]
        if code not in _VALID_USER_LANGS:
            return False
        async with self.lock:
            cur = await self._db().execute(
                "UPDATE users SET lang=? WHERE user_id=?",
                (code, int(user_id)),
            )
            await self._db().commit()
            return bool(cur.rowcount and cur.rowcount > 0)

    async def get_user_lang(self, user_id: int) -> str | None:
        cur = await self._db().execute("SELECT lang FROM users WHERE user_id=?", (int(user_id),))
        row = await cur.fetchone()
        if not row or not row[0]:
            return None
        code = str(row[0]).strip().lower().replace("_", "-").split("-", 1)[0]
        return code if code in _VALID_USER_LANGS else None

    # ================= شحن النجوم الفوري =================

    async def grant_stars_purchase(
        self,
        user_id: int,
        stars_amount: int,
        charge_id: str,
    ) -> tuple[bool, int, int, bool]:
        """يمنح النقاط فوراً بعد دفع النجوم ويمنع التكرار بنفس charge_id."""
        if stars_amount <= 0 or not charge_id:
            return False, 0, 0, False

        rate_raw = await self.get_setting("stars_points_rate", "50")
        try:
            rate = max(1, int(rate_raw))
        except (TypeError, ValueError):
            rate = 50

        points_to_grant = stars_amount * rate

        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                dup = await db.execute(
                    "SELECT points_granted FROM star_payments WHERE charge_id=?",
                    (charge_id,),
                )
                dup_row = await dup.fetchone()
                if dup_row:
                    ucur = await db.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
                    urow = await ucur.fetchone()
                    bal = int(urow[0]) if urow else 0
                    await db.rollback()
                    return True, int(dup_row[0]), bal, True

                ucur = await db.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
                urow = await ucur.fetchone()
                if not urow:
                    await db.rollback()
                    return False, 0, 0, False

                now = utc_now()
                await db.execute(
                    "INSERT INTO star_payments(charge_id,user_id,stars_amount,points_granted,created_at) VALUES(?,?,?,?,?)",
                    (charge_id, user_id, stars_amount, points_to_grant, now),
                )
                new_balance = await self._credit_with_join_debt_tx(
                    db,
                    user_id,
                    points_to_grant,
                    "stars_topup",
                    f"شحن عبر {stars_amount} نجمة (سعر النجمة: {rate} نقطة)",
                    charge_id,
                    now,
                )
                await db.commit()
                return True, points_to_grant, new_balance, False
            except Exception:
                await db.rollback()
                raise

    # ================= تقارير الدخول والتضخم وترتيب الأرصدة =================

    async def recent_visitors(self, limit: int = 15) -> list[dict[str, Any]]:
        cur = await self._db().execute(
            """
            SELECT user_id, first_name, username, balance, created_at, last_seen
            FROM users
            ORDER BY last_seen DESC, rowid DESC
            LIMIT ?
            """,
            (max(1, min(100, int(limit))),),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def users_by_balance_desc(self, limit: int = 25, only_with_points: bool = True) -> list[dict[str, Any]]:
        where_clause = "WHERE balance > 0" if only_with_points else ""
        cur = await self._db().execute(
            f"""
            SELECT user_id, first_name, username, balance, join_debt, last_seen
            FROM users
            {where_clause}
            ORDER BY balance DESC, user_id ASC
            LIMIT ?
            """,
            (max(1, min(100, int(limit))),),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def economy_inflation_report(self) -> dict[str, Any]:
        db = self._db()

        async def scalar(q: str, params: tuple[Any, ...] = ()) -> int:
            c = await db.execute(q, params)
            row = await c.fetchone()
            return int(row[0] or 0) if row else 0

        total_users = await scalar("SELECT COUNT(*) FROM users")
        users_with_points = await scalar("SELECT COUNT(*) FROM users WHERE balance > 0")
        users_points_sum = await scalar("SELECT COALESCE(SUM(balance), 0) FROM users")
        total_join_debt = await scalar("SELECT COALESCE(SUM(join_debt), 0) FROM users")
        funded_reserved = await scalar(
            "SELECT COALESCE(SUM(funded_remaining), 0) FROM campaigns WHERE status NOT IN ('cancelled', 'completed')"
        )
        active_campaigns_count = await scalar("SELECT COUNT(*) FROM campaigns WHERE status = 'active'")
        avg_per_user = round(users_points_sum / total_users, 2) if total_users > 0 else 0.0

        grand_total = users_points_sum + funded_reserved
        idle_ratio = round((users_points_sum / grand_total) * 100, 1) if grand_total > 0 else 0.0
        if grand_total == 0:
            inflation_state = "متوازن (لا توجد نقاط متداولة)"
        elif active_campaigns_count == 0 and users_points_sum > 0:
            inflation_state = "مرتفع نسبيًا (نقاط مكدسة بلا حملات نشطة)"
        elif idle_ratio >= 75:
            inflation_state = "متوسط / متصاعد (معظم النقاط في أرصدة المستخدمين)"
        else:
            inflation_state = "منضبط (تدوير نشط في الحملات)"

        return {
            "total_users": total_users,
            "users_with_points": users_with_points,
            "users_points_sum": users_points_sum,
            "funded_reserved": funded_reserved,
            "grand_total_points": grand_total,
            "total_join_debt": total_join_debt,
            "active_campaigns": active_campaigns_count,
            "avg_per_user": avg_per_user,
            "idle_ratio": idle_ratio,
            "inflation_state": inflation_state,
        }

    # ================= إدارة الحسابات المجدولة ودرع الحماية =================

    async def get_fake_accounts_max_limit(self) -> int:
        raw = await self.get_setting("fake_accounts_max_limit", "30000")
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = 30000
        return max(0, min(30000, val))

    async def set_fake_accounts_max_limit(self, limit: int) -> int:
        clamped = max(0, min(30000, int(limit)))
        await self.set_setting("fake_accounts_max_limit", str(clamped))
        return clamped

    async def add_worker_account(
        self,
        label: str,
        session_path: str,
        api_id: int,
        api_hash: str,
        phone: str = "",
        first_name: str = "",
        last_name: str = "",
        photo_path: str = "",
        proxy: Any | None = None,
        device_model: str = "Samsung SM-J260F",
        system_version: str = "Android 8.1.0",
        app_version: str = "10.14.5",
        shield_enabled: bool = True,
    ) -> tuple[bool, str, int | None]:
        max_limit = await self.get_fake_accounts_max_limit()
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute("SELECT COUNT(*) FROM worker_accounts")
                row = await cur.fetchone()
                current_count = int(row[0] or 0) if row else 0
                if current_count >= max_limit:
                    await db.rollback()
                    return False, f"تم الوصول للحد الأقصى المحدد في الإعدادات ({max_limit}).", None

                tag = f"acc_{uuid.uuid4().hex[:12]}"
                clean_label = label.strip() or tag
                proxy_str = json.dumps(proxy, ensure_ascii=False) if proxy else None
                now = utc_now()
                ins = await db.execute(
                    """
                    INSERT OR IGNORE INTO worker_accounts(
                        client_tag, label, phone, session_path, api_id, api_hash,
                        first_name, last_name, photo_path, proxy_json,
                        device_model, system_version, app_version, shield_enabled,
                        status, created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?)
                    """,
                    (
                        tag,
                        clean_label,
                        phone.strip(),
                        session_path.strip(),
                        int(api_id),
                        api_hash.strip(),
                        first_name.strip(),
                        last_name.strip(),
                        photo_path.strip(),
                        proxy_str,
                        device_model.strip() or "Samsung SM-J260F",
                        system_version.strip() or "Android 8.1.0",
                        app_version.strip() or "10.14.5",
                        1 if shield_enabled else 0,
                        now,
                    ),
                )
                worker_id = int(ins.lastrowid) if ins.rowcount > 0 else None
                await db.commit()
                if worker_id is None:
                    return False, f"الحساب ({clean_label}) مسجل مسبقًا.", None
                return True, f"تمت إضافة الحساب ({clean_label}) بمعرّف ({tag}).", worker_id
            except Exception as e:
                await db.rollback()
                return False, f"تعذر إضافة الحساب: {e}", None

    async def set_worker_status(
        self,
        worker_id: int,
        status: str,
        cooldown_seconds: int = 0,
        error_msg: str = "",
        increment_join: bool = False,
    ) -> None:
        cooldown_iso: str | None = None
        if cooldown_seconds > 0:
            cooldown_iso = (datetime.now(timezone.utc) + timedelta(seconds=cooldown_seconds)).isoformat(timespec="seconds")
        async with self.lock:
            if increment_join:
                await self._db().execute(
                    """
                    UPDATE worker_accounts
                    SET status=?, cooldown_until=?, last_error=?, joined_count=joined_count+1, last_used_at=?
                    WHERE worker_id=?
                    """,
                    (status, cooldown_iso, error_msg[:300], utc_now(), worker_id),
                )
            else:
                await self._db().execute(
                    """
                    UPDATE worker_accounts
                    SET status=?, cooldown_until=?, last_error=?, last_used_at=?
                    WHERE worker_id=?
                    """,
                    (status, cooldown_iso, error_msg[:300], utc_now(), worker_id),
                )
            await self._db().commit()

    async def recover_expired_worker_floods(self) -> int:
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat(timespec="seconds")
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                cur = await db.execute(
                    """
                    SELECT worker_id, status, cooldown_until, last_used_at
                    FROM worker_accounts
                    WHERE (status = 'flood_wait' OR status LIKE 'flood_%')
                    """
                )
                rows = await cur.fetchall()
                recovered = 0
                for r in rows:
                    wid = int(r["worker_id"])
                    st = str(r["status"] or "")
                    cd_dt = _parse_iso(r["cooldown_until"])
                    if cd_dt is not None:
                        if now >= cd_dt:
                            await db.execute(
                                "UPDATE worker_accounts SET status='active', cooldown_until=NULL, last_error='' WHERE worker_id=?",
                                (wid,),
                            )
                            recovered += 1
                    elif st.startswith("flood_") and st.endswith("s"):
                        try:
                            wait_sec = int(st.removeprefix("flood_").removesuffix("s"))
                        except ValueError:
                            continue
                        last_dt = _parse_iso(r["last_used_at"])
                        if last_dt is not None and (now - last_dt).total_seconds() >= wait_sec:
                            await db.execute(
                                "UPDATE worker_accounts SET status='active', cooldown_until=NULL, last_error='' WHERE worker_id=?",
                                (wid,),
                            )
                            recovered += 1
                await db.execute(
                    "UPDATE worker_accounts SET status='active', cooldown_until=NULL WHERE status != 'active' AND cooldown_until IS NOT NULL AND cooldown_until <= ?",
                    (now_iso,),
                )
                await db.commit()
                return recovered
            except Exception:
                await db.rollback()
                raise

    async def get_worker_accounts_stats(self) -> dict[str, int]:
        db = self._db()
        cur = await db.execute("SELECT status, COUNT(*) FROM worker_accounts GROUP BY status")
        by_status = {str(r[0] or "unknown"): int(r[1] or 0) for r in await cur.fetchall()}

        async def scalar(q: str, params: tuple[Any, ...] = ()) -> int:
            c = await db.execute(q, params)
            row = await c.fetchone()
            return int(row[0] or 0) if row else 0

        total = sum(by_status.values())
        return {
            "total": total,
            "active": by_status.get("active", 0),
            "banned": by_status.get("banned", 0),
            "unauthorized": by_status.get("unauthorized", 0),
            "needs_review": by_status.get("needs_review", 0),
            "shielded": await scalar("SELECT COUNT(*) FROM worker_accounts WHERE shield_enabled=1"),
            "max_limit": await self.get_fake_accounts_max_limit(),
            "scheduled_joins": await scalar("SELECT COUNT(*) FROM campaign_worker_assignments WHERE status='scheduled'"),
            "active_stays": await scalar("SELECT COUNT(*) FROM campaign_worker_assignments WHERE status='joined'"),
            "completed_leaves": await scalar("SELECT COUNT(*) FROM campaign_worker_assignments WHERE status='left'"),
        }

    async def get_workers_for_profile_sync(self, limit: int = 20) -> list[dict[str, Any]]:
        now_iso = utc_now()
        cur = await self._db().execute(
            """
            SELECT * FROM worker_accounts
            WHERE status = 'active'
              AND (cooldown_until IS NULL OR cooldown_until <= ?)
              AND (first_name != '' OR last_name != '' OR photo_path != '')
            ORDER BY COALESCE(last_used_at, '') ASC, worker_id ASC
            LIMIT ?
            """,
            (now_iso, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def schedule_campaign_workers(
        self,
        campaign_id: int,
        react_emoji: str = "👍",
        min_start_delay_sec: int = 12,
        max_start_delay_sec: int = 35,
    ) -> tuple[int, int]:
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                ccur = await db.execute(
                    "SELECT campaign_id, target_members, status FROM campaigns WHERE campaign_id=?",
                    (campaign_id,),
                )
                camp = await ccur.fetchone()
                if not camp or str(camp["status"]) != "active":
                    await db.rollback()
                    return 0, 0

                target = int(camp["target_members"])
                ecur = await db.execute(
                    "SELECT COUNT(*) FROM campaign_worker_assignments WHERE campaign_id=? AND status != 'failed'",
                    (campaign_id,),
                )
                erow = await ecur.fetchone()
                already_assigned = int(erow[0] or 0) if erow else 0
                needed = max(0, target - already_assigned)
                if needed == 0:
                    await db.commit()
                    return 0, target

                now_dt = datetime.now(timezone.utc)
                now_iso = now_dt.isoformat(timespec="seconds")

                wcur = await db.execute(
                    """
                    SELECT worker_id FROM worker_accounts
                    WHERE status = 'active'
                      AND (cooldown_until IS NULL OR cooldown_until <= ?)
                      AND worker_id NOT IN (
                          SELECT worker_id FROM campaign_worker_assignments WHERE campaign_id = ?
                      )
                    ORDER BY joined_count ASC, COALESCE(last_used_at, '') ASC, worker_id ASC
                    LIMIT ?
                    """,
                    (now_iso, campaign_id, needed),
                )
                workers = [int(r["worker_id"]) for r in await wcur.fetchall()]

                scheduled = 0
                cursor_dt = now_dt
                for wid in workers:
                    step = random.randint(max(5, min_start_delay_sec), max(min_start_delay_sec + 5, max_start_delay_sec))
                    cursor_dt = cursor_dt + timedelta(seconds=step)
                    await db.execute(
                        """
                        INSERT INTO campaign_worker_assignments(
                            campaign_id, worker_id, status, react_emoji, scheduled_for, created_at
                        ) VALUES(?,?,'scheduled',?,?,?)
                        """,
                        (campaign_id, wid, react_emoji, cursor_dt.isoformat(timespec="seconds"), now_iso),
                    )
                    scheduled += 1

                await db.commit()
                return scheduled, target
            except Exception:
                await db.rollback()
                raise

    async def get_due_worker_joins(self, limit: int = 5) -> list[dict[str, Any]]:
        now_iso = utc_now()
        cur = await self._db().execute(
            """
            SELECT a.*, c.chat_id, c.public_link, c.status AS campaign_status,
                   w.client_tag, w.label, w.session_path, w.api_id, w.api_hash,
                   w.proxy_json, w.device_model, w.system_version, w.app_version, w.shield_enabled
            FROM campaign_worker_assignments a
            JOIN campaigns c ON c.campaign_id = a.campaign_id
            JOIN worker_accounts w ON w.worker_id = a.worker_id
            WHERE a.status = 'scheduled'
              AND a.scheduled_for <= ?
              AND c.status = 'active'
              AND w.status = 'active'
              AND (w.cooldown_until IS NULL OR w.cooldown_until <= ?)
            ORDER BY a.scheduled_for ASC
            LIMIT ?
            """,
            (now_iso, now_iso, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def mark_worker_joined(self, assignment_id: int, worker_id: int) -> None:
        min_raw = await self.get_setting("fake_stay_min_hours", "24")
        max_raw = await self.get_setting("fake_stay_max_hours", "48")
        try:
            min_h = max(1.0, min(720.0, float(min_raw)))
        except (TypeError, ValueError):
            min_h = 24.0
        try:
            max_h = max(min_h, min(720.0, float(max_raw)))
        except (TypeError, ValueError):
            max_h = max(min_h, 48.0)

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat(timespec="seconds")
        stay_hours = random.uniform(min_h, max_h)
        leave_iso = (now_dt + timedelta(hours=stay_hours)).isoformat(timespec="seconds")
        react_iso = (now_dt + timedelta(seconds=random.randint(10, 40))).isoformat(timespec="seconds")

        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    UPDATE campaign_worker_assignments
                    SET status='joined', joined_at=?, reacted_at=?, leave_at=?
                    WHERE assignment_id=?
                    """,
                    (now_iso, react_iso, leave_iso, assignment_id),
                )
                await db.execute(
                    "UPDATE worker_accounts SET joined_count = joined_count + 1, last_used_at=?, last_error='' WHERE worker_id=?",
                    (now_iso, worker_id),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    async def get_due_worker_leaves(self, limit: int = 5) -> list[dict[str, Any]]:
        now_iso = utc_now()
        cur = await self._db().execute(
            """
            SELECT a.*, c.chat_id, c.public_link,
                   w.client_tag, w.label, w.session_path, w.api_id, w.api_hash,
                   w.proxy_json, w.device_model, w.system_version, w.app_version, w.shield_enabled
            FROM campaign_worker_assignments a
            JOIN campaigns c ON c.campaign_id = a.campaign_id
            JOIN worker_accounts w ON w.worker_id = a.worker_id
            WHERE a.status = 'joined'
              AND a.leave_at IS NOT NULL
              AND a.leave_at <= ?
              AND w.status = 'active'
              AND (w.cooldown_until IS NULL OR w.cooldown_until <= ?)
            ORDER BY a.leave_at ASC
            LIMIT ?
            """,
            (now_iso, now_iso, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def mark_worker_left(self, assignment_id: int, worker_id: int) -> None:
        now_iso = utc_now()
        async with self.lock:
            db = self._db()
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    "UPDATE campaign_worker_assignments SET status='left', left_at=? WHERE assignment_id=?",
                    (now_iso, assignment_id),
                )
                await db.execute(
                    "UPDATE worker_accounts SET last_used_at=? WHERE worker_id=?",
                    (now_iso, worker_id),
                )
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    # ================= ألوان الأزرار والتسميات والرتب =================

    async def get_button_colors(self) -> dict[str, str]:
        raw = await self.get_setting("button_colors", "{}")
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return {
                    str(k): str(v).strip()
                    for k, v in parsed.items()
                    if isinstance(k, str) and isinstance(v, str) and v.strip()
                }
        except Exception:
            pass
        return {}

    async def set_button_colors(self, colors: dict[str, str]) -> None:
        clean = {
            str(k): str(v).strip()
            for k, v in (colors or {}).items()
            if isinstance(k, str) and isinstance(v, str) and v.strip()
        }
        await self.set_setting("button_colors", json.dumps(clean, ensure_ascii=False))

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
