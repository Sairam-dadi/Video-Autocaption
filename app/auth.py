from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any
from fastapi import Cookie, Depends, Header, HTTPException, Request, Response, status

from app.config import settings
from app.database import Database, db as default_db, utc_now_iso
from app.security import generate_secure_token, hash_password, hash_token, verify_password

SESSION_COOKIE_NAME = "studio_session"
SESSION_TTL_DAYS = 14


def _session_expiry_iso() -> str:
    return (datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)).isoformat()


def register_user(
    email: str,
    username: str,
    password: str,
    database: Database = default_db,
) -> dict[str, Any]:
    email_norm = email.strip().lower()
    username_norm = username.strip()
    pw_hash = hash_password(password)
    now = utc_now_iso()
    bonus = settings.signup_bonus_credits

    with database.transaction() as conn:
        dup_email = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email_norm,)
        ).fetchone()
        if dup_email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            )
        dup_user = conn.execute(
            "SELECT id FROM users WHERE lower(username) = lower(?)", (username_norm,)
        ).fetchone()
        if dup_user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This username is already taken.",
            )

        cur = conn.execute(
            """
            INSERT INTO users (email, username, password_hash, welcome_credits_pending, created_at)
            VALUES (?, ?, ?, 1, ?)
            """,
            (email_norm, username_norm, pw_hash, now),
        )
        user_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO credits (user_id, balance, updated_at) VALUES (?, ?, ?)",
            (user_id, bonus, now),
        )
        conn.execute(
            """
            INSERT INTO credit_transactions
                (user_id, amount, balance_after, tx_type, description, reference_id, created_at)
            VALUES (?, ?, ?, 'signup_bonus', ?, ?, ?)
            """,
            (
                user_id,
                bonus,
                bonus,
                f"Welcome bonus: {bonus} free studio credits",
                f"signup_{user_id}",
                now,
            ),
        )
        session = _create_session_in_conn(conn, user_id)

    return {
        "user": {
            "id": user_id,
            "email": email_norm,
            "username": username_norm,
            "credits": bonus,
            "welcome_credits_pending": True,
        },
        "session": session,
    }


def authenticate_user(
    identifier: str,
    password: str,
    database: Database = default_db,
) -> dict[str, Any]:
    ident = identifier.strip()
    with database.transaction() as conn:
        user = conn.execute(
            """
            SELECT u.id, u.email, u.username, u.password_hash, u.welcome_credits_pending,
                   COALESCE(c.balance, 0) AS credits
            FROM users u
            LEFT JOIN credits c ON c.user_id = u.id
            WHERE lower(u.email) = lower(?) OR lower(u.username) = lower(?)
            """,
            (ident, ident),
        ).fetchone()
        if not user or not verify_password(password, user["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email/username or password.",
            )
        session = _create_session_in_conn(conn, int(user["id"]))
        return {
            "user": {
                "id": int(user["id"]),
                "email": user["email"],
                "username": user["username"],
                "credits": int(user["credits"]),
                "welcome_credits_pending": bool(user["welcome_credits_pending"]),
            },
            "session": session,
        }


def _create_session_in_conn(conn, user_id: int) -> dict[str, str]:
    session_id = generate_secure_token(16)
    raw_token = generate_secure_token(32)
    csrf_token = generate_secure_token(24)
    now = utc_now_iso()
    expires_at = _session_expiry_iso()
    conn.execute(
        """
        INSERT INTO sessions (id, user_id, token_hash, csrf_token, expires_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (session_id, user_id, hash_token(raw_token), csrf_token, expires_at, now),
    )
    return {
        "session_id": session_id,
        "raw_token": raw_token,
        "csrf_token": csrf_token,
        "expires_at": expires_at,
    }


def set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=False,
        max_age=SESSION_TTL_DAYS * 86400,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def get_session_user(
    raw_token: str | None,
    database: Database | None = None,
) -> dict[str, Any] | None:
    if not raw_token:
        return None
    database = database or default_db
    token_hash = hash_token(raw_token)
    now = utc_now_iso()
    with database.readonly() as conn:
        row = conn.execute(
            """
            SELECT s.id AS session_id, s.csrf_token, s.expires_at,
                   u.id AS user_id, u.email, u.username, u.welcome_credits_pending,
                   COALESCE(c.balance, 0) AS credits
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            LEFT JOIN credits c ON c.user_id = u.id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if not row:
            return None
        if row["expires_at"] <= now:
            return None
        return {
            "id": int(row["user_id"]),
            "email": row["email"],
            "username": row["username"],
            "credits": int(row["credits"]),
            "welcome_credits_pending": bool(row["welcome_credits_pending"]),
            "session_id": row["session_id"],
            "csrf_token": row["csrf_token"],
        }


def delete_session(raw_token: str | None, database: Database = default_db) -> None:
    if not raw_token:
        return
    with database.transaction() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(raw_token),))


def acknowledge_welcome_credits(user_id: int, database: Database = default_db) -> None:
    with database.transaction() as conn:
        conn.execute(
            "UPDATE users SET welcome_credits_pending = 0 WHERE id = ?", (user_id,)
        )


def get_optional_user(
    studio_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> dict[str, Any] | None:
    return get_session_user(studio_session)


def get_current_user(
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
        )
    return user


def require_csrf(
    request: Request,
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return user
    expected = user.get("csrf_token", "")
    if not x_csrf_token or not hmac.compare_digest(x_csrf_token, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token.",
        )
    return user
