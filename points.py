from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from database import Database

_MAX_POINTS_AMOUNT = 10_000_000
_MIN_HISTORY_LIMIT = 1
_MAX_HISTORY_LIMIT = 100
_MAX_NOTE_LEN = 250


@dataclass(frozen=True)
class PointsResult:
    success: bool
    balance: int
    message: str = ""


def _valid_positive_amount(amount: Any) -> int | None:
    if isinstance(amount, bool) or not isinstance(amount, int):
        return None
    if amount <= 0 or amount > _MAX_POINTS_AMOUNT:
        return None
    return amount


def _clean_note(note: Any, fallback: str) -> str:
    if not isinstance(note, str):
        return fallback
    cleaned = note.strip()
    return (cleaned[:_MAX_NOTE_LEN]) if cleaned else fallback


async def get_balance(db: Database, user_id: int) -> int:
    """Return a user's current points balance (0 if the user does not exist)."""
    user = await db.get_user(user_id)
    if not user:
        return 0
    try:
        return max(0, int(user["balance"]))
    except (KeyError, TypeError, ValueError):
        return 0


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
    valid_amount = _valid_positive_amount(amount)
    if valid_amount is None:
        current = await get_balance(db, user_id)
        return PointsResult(False, current, "يجب أن تكون النقاط عددًا صحيحًا موجبًا.")

    clean_kind = (kind or "admin_adjustment").strip()[:64]
    clean_note = _clean_note(note, "إضافة نقاط")
    clean_ref = ref_id.strip()[:100] if isinstance(ref_id, str) and ref_id.strip() else None

    ok, balance = await db.change_points(user_id, valid_amount, clean_kind, clean_note, clean_ref)
    if ok:
        return PointsResult(True, int(balance), "تمت إضافة النقاط.")

    user = await db.get_user(user_id)
    message = "المستخدم غير موجود." if user is None else "تعذر إضافة النقاط."
    return PointsResult(False, int(balance), message)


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
    valid_amount = _valid_positive_amount(amount)
    if valid_amount is None:
        current = await get_balance(db, user_id)
        return PointsResult(False, current, "يجب أن تكون النقاط عددًا صحيحًا موجبًا.")

    clean_kind = (kind or "admin_deduction").strip()[:64]
    clean_note = _clean_note(note, "خصم نقاط")
    clean_ref = ref_id.strip()[:100] if isinstance(ref_id, str) and ref_id.strip() else None

    ok, balance = await db.change_points(user_id, -valid_amount, clean_kind, clean_note, clean_ref)
    if ok:
        return PointsResult(True, int(balance), "تم خصم النقاط.")

    user = await db.get_user(user_id)
    message = "المستخدم غير موجود." if user is None else "الرصيد غير كافٍ."
    return PointsResult(False, int(balance), message)


async def get_history(db: Database, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
    """Return the newest wallet transactions for a user."""
    try:
        raw_limit = int(limit)
    except (TypeError, ValueError):
        raw_limit = 10
    safe_limit = max(_MIN_HISTORY_LIMIT, min(raw_limit, _MAX_HISTORY_LIMIT))
    rows = await db.get_transactions(user_id, safe_limit)
    return list(rows) if rows else []


async def claim_daily_reward(
    db: Database,
    user_id: int,
    amount: int,
    local_date: str,
) -> PointsResult:
    """Claim at most one daily reward per user and local calendar date."""
    valid_amount = _valid_positive_amount(amount)
    if valid_amount is None:
        current = await get_balance(db, user_id)
        return PointsResult(False, current, "قيمة المكافأة غير صحيحة.")

    clean_date = local_date.strip() if isinstance(local_date, str) else ""
    if not clean_date:
        current = await get_balance(db, user_id)
        return PointsResult(False, current, "تاريخ اليوم غير صالح.")

    user = await db.get_user(user_id)
    if user is None:
        return PointsResult(False, 0, "المستخدم غير موجود.")

    ok, balance = await db.claim_daily(user_id, valid_amount, clean_date)
    if ok:
        return PointsResult(True, int(balance), "تم استلام المكافأة اليومية.")
    return PointsResult(False, int(balance), "تم استلام المكافأة اليوم بالفعل.")
