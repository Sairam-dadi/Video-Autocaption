from __future__ import annotations

import math
import sqlite3
from fastapi import HTTPException, status

from app.config import settings
from app.database import Database, db as default_db, utc_now_iso


def calculate_credits_for_duration(duration_seconds: float) -> int:
    """Calculate 6 credits per 10-second block (minimum 6 credits)."""
    if duration_seconds <= 0:
        return settings.credits_per_10s
    blocks = max(1, math.ceil(round(duration_seconds, 3) / 10.0))
    return blocks * settings.credits_per_10s


def get_credit_pricing_table() -> list[dict[str, int | str]]:
    table = []
    for i in range(12):
        start_s = 0 if i == 0 else i * 10 + 1
        end_s = (i + 1) * 10
        credits = (i + 1) * settings.credits_per_10s
        table.append(
            {
                "range": f"{start_s}–{end_s}s",
                "min_seconds": start_s,
                "max_seconds": end_s,
                "credits": credits,
            }
        )
    return table


def get_balance(user_id: int, database: Database = default_db) -> int:
    with database.readonly() as conn:
        row = conn.execute(
            "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
        ).fetchone()
        return int(row["balance"]) if row else 0


def get_transactions(
    user_id: int, limit: int = 50, database: Database = default_db
) -> list[dict]:
    with database.readonly() as conn:
        rows = conn.execute(
            """
            SELECT id, amount, balance_after, tx_type, description, reference_id, created_at
            FROM credit_transactions
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def charge_credits(
    user_id: int,
    amount: int,
    tx_type: str,
    description: str,
    reference_id: str,
    database: Database = default_db,
) -> tuple[int, bool]:
    """
    Atomically deduct credits for reference_id.
    Returns (new_balance, already_charged).
    """
    if amount <= 0:
        raise ValueError("Credit deduction amount must be positive.")

    with database.transaction() as conn:
        existing = conn.execute(
            """
            SELECT balance_after FROM credit_transactions
            WHERE user_id = ? AND tx_type = ? AND reference_id = ?
            """,
            (user_id, tx_type, reference_id),
        ).fetchone()
        if existing:
            bal_row = conn.execute(
                "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
            ).fetchone()
            return (int(bal_row["balance"]) if bal_row else int(existing["balance_after"]), True)

        bal_row = conn.execute(
            "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
        ).fetchone()
        current_balance = int(bal_row["balance"]) if bal_row else 0
        if current_balance < amount:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=(
                    f"Insufficient credits. Required: {amount} credits, "
                    f"available: {current_balance} credits."
                ),
            )
        new_balance = current_balance - amount
        now = utc_now_iso()
        conn.execute(
            "UPDATE credits SET balance = ?, updated_at = ? WHERE user_id = ?",
            (new_balance, now, user_id),
        )
        conn.execute(
            """
            INSERT INTO credit_transactions
                (user_id, amount, balance_after, tx_type, description, reference_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, -amount, new_balance, tx_type, description, reference_id, now),
        )
        return (new_balance, False)


def refund_credits(
    user_id: int,
    amount: int,
    description: str,
    reference_id: str,
    database: Database = default_db,
) -> tuple[int, bool]:
    """
    Atomically refund credits once for a failed reference_id.
    Returns (new_balance, refunded_now).
    """
    if amount <= 0:
        return (get_balance(user_id, database), False)

    with database.transaction() as conn:
        already_refunded = conn.execute(
            """
            SELECT 1 FROM credit_transactions
            WHERE user_id = ? AND tx_type = 'refund' AND reference_id = ?
            """,
            (user_id, reference_id),
        ).fetchone()
        if already_refunded:
            bal_row = conn.execute(
                "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
            ).fetchone()
            return (int(bal_row["balance"]) if bal_row else 0, False)

        charged = conn.execute(
            """
            SELECT 1 FROM credit_transactions
            WHERE user_id = ? AND tx_type = 'generate_charge' AND reference_id = ?
            """,
            (user_id, reference_id),
        ).fetchone()
        if not charged:
            bal_row = conn.execute(
                "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
            ).fetchone()
            return (int(bal_row["balance"]) if bal_row else 0, False)

        bal_row = conn.execute(
            "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
        ).fetchone()
        current_balance = int(bal_row["balance"]) if bal_row else 0
        new_balance = current_balance + amount
        now = utc_now_iso()
        conn.execute(
            "UPDATE credits SET balance = ?, updated_at = ? WHERE user_id = ?",
            (new_balance, now, user_id),
        )
        conn.execute(
            """
            INSERT INTO credit_transactions
                (user_id, amount, balance_after, tx_type, description, reference_id, created_at)
            VALUES (?, ?, ?, 'refund', ?, ?, ?)
            """,
            (user_id, amount, new_balance, description, reference_id, now),
        )
        return (new_balance, True)


def purchase_demo_plan(
    user_id: int,
    plan_id: str,
    database: Database = default_db,
) -> dict:
    plan = next((p for p in settings.plans if p.get("id") == plan_id), None)
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected plan was not found.",
        )
    credits_to_add = int(plan["credits"])
    with database.transaction() as conn:
        bal_row = conn.execute(
            "SELECT balance FROM credits WHERE user_id = ?", (user_id,)
        ).fetchone()
        current_balance = int(bal_row["balance"]) if bal_row else 0
        new_balance = current_balance + credits_to_add
        now = utc_now_iso()
        conn.execute(
            "UPDATE credits SET balance = ?, updated_at = ? WHERE user_id = ?",
            (new_balance, now, user_id),
        )
        conn.execute(
            """
            INSERT INTO credit_transactions
                (user_id, amount, balance_after, tx_type, description, reference_id, created_at)
            VALUES (?, ?, ?, 'demo_checkout', ?, NULL, ?)
            """,
            (
                user_id,
                credits_to_add,
                new_balance,
                f"Demo Checkout (Simulated): {plan['name']} Plan (+{credits_to_add} credits)",
                now,
            ),
        )
    return {
        "demo_mode": True,
        "payment_status": "demo_simulated",
        "real_payment_connected": False,
        "plan": plan,
        "credits_added": credits_to_add,
        "balance": new_balance,
        "notice": "Demo checkout simulated locally. Real payment processing is not connected.",
    }
