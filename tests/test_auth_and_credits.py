from __future__ import annotations

from app.credits import calculate_credits_for_duration
from app.security import hash_password, verify_password
from tests.conftest import register_and_login


def test_password_hashing_and_verification():
    pw = "MySecretPassword!99"
    hashed = hash_password(pw)
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password(pw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_credit_formula_boundaries():
    assert calculate_credits_for_duration(1.0) == 6
    assert calculate_credits_for_duration(10.0) == 6
    assert calculate_credits_for_duration(10.5) == 12
    assert calculate_credits_for_duration(20.0) == 12
    assert calculate_credits_for_duration(21.0) == 18
    assert calculate_credits_for_duration(31.0) == 24
    assert calculate_credits_for_duration(45.0) == 30
    assert calculate_credits_for_duration(60.0) == 36
    assert calculate_credits_for_duration(120.0) == 72


def test_auth_lifecycle_and_welcome_credits(isolated_env):
    client = isolated_env["client"]

    # Register receives 50 credits
    user, csrf = register_and_login(client, "alice@example.com", "alice_creator")
    assert user["credits"] == 50
    assert user["welcome_credits_pending"] is True

    # Acknowledge welcome credits
    ack = client.post("/api/auth/welcome-ack", headers={"X-CSRF-Token": csrf})
    assert ack.status_code == 200

    # Duplicate email fails
    dup = client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "username": "alice2", "password": "Password123!"},
    )
    assert dup.status_code == 409

    # Logout clears session
    out = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert out.status_code == 200
    me_after = client.get("/api/auth/me").json()
    assert me_after["authenticated"] is False

    # Invalid login fails
    bad = client.post(
        "/api/auth/login",
        json={"identifier": "alice@example.com", "password": "wrong"},
    )
    assert bad.status_code == 401

    # Valid login succeeds
    good = client.post(
        "/api/auth/login",
        json={"identifier": "alice@example.com", "password": "StrongPass123!"},
    )
    assert good.status_code == 200
    assert good.json()["user"]["username"] == "alice_creator"


def test_demo_checkout_and_credits_history(isolated_env):
    client = isolated_env["client"]
    _, csrf = register_and_login(client, "bob@example.com", "bob_studio")

    res = client.post(
        "/api/credits/demo-checkout",
        json={"plan_id": "creator"},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["demo_mode"] is True
    assert body["real_payment_connected"] is False
    assert body["credits_added"] == 600
    assert body["balance"] == 650

    hist = client.get("/api/credits").json()
    assert hist["balance"] == 650
    assert len(hist["transactions"]) >= 2
