from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from database import Database


@dataclass(frozen=True)
class PointsResult:
    success: bool
    balance: int
    message: str = ""


async def get_balance(db: Database, user_id: int) -> int:
    """Return a user's current points balance (0 if the user does not exist)."""
    user = await db.get_user(user_id)
    return int(user["balance"]) if user else 0


async def add_points(
    db: Database,
    user_id: int,
    amount: int,
    *,
    kind: str = "admin_adjustment",
    note: str = "إضافة نقاط",
    ref_id: str | None = None,
) -> PointsResult:
    """Credit a positive number of points and record the transaction."""
    if amount <= 0:
        return PointsResult(False, await get_balance(db, user_id), "يجب أن تكون النقاط أكبر من صفر.")
    ok, balance = await db.change_points(user_id, amount, kind, note, ref_id)
    return PointsResult(ok, balance, "تمت إضافة النقاط." if ok else "المستخدم غير موجود.")


async def deduct_points(
    db: Database,
    user_id: int,
    amount: int,
    *,
    kind: str = "admin_deduction",
    note: str = "خصم نقاط",
    ref_id: str | None = None,
) -> PointsResult:
    """Debit points without allowing a negative wallet balance."""
    if amount <= 0:
        return PointsResult(False, await get_balance(db, user_id), "يجب أن تكون النقاط أكبر من صفر.")
    ok, balance = await db.change_points(user_id, -amount, kind, note, ref_id)
    if ok:
        return PointsResult(True, balance, "تم خصم النقاط.")
    user = await db.get_user(user_id)
    message = "المستخدم غير موجود." if user is None else "الرصيد غير كافٍ."
    return PointsResult(False, balance, message)


async def get_history(db: Database, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
    """Return the newest wallet transactions for a user."""
    safe_limit = max(1, min(int(limit), 100))
    return await db.get_transactions(user_id, safe_limit)


async def claim_daily_reward(db: Database, user_id: int, amount: int, local_date: str) -> PointsResult:
    """Claim at most one daily reward per user and local calendar date."""
    if amount <= 0:
        return PointsResult(False, await get_balance(db, user_id), "قيمة المكافأة غير صحيحة.")
    user = await db.get_user(user_id)
    if user is None:
        return PointsResult(False, 0, "المستخدم غير موجود.")
    ok, balance = await db.claim_daily(user_id, amount, local_date)
    return PointsResult(ok, balance, "تم استلام المكافأة اليومية." if ok else "تم استلام المكافأة اليوم بالفعل.")
