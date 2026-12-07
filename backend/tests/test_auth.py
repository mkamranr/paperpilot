from datetime import timedelta

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.api.deps import CSRF_COOKIE
from app.core.security import hash_token, utcnow
from app.db.session import get_sessionmaker
from app.main import app
from app.models.audit import AuditLog
from app.models.auth import OneTimeToken, RefreshToken, TokenPurpose
from app.models.user import User
from tests.conftest import PASSWORD, register_and_login


def csrf(client: AsyncClient) -> dict:
    return {"X-CSRF-Token": client.cookies.get(CSRF_COOKIE) or ""}


async def test_register_login_me(client: AsyncClient) -> None:
    u = await register_and_login(client, "Alice@Example.com")
    assert u.user["email"] == "alice@example.com"  # normalised
    r = await client.get("/api/v1/auth/me", headers=u.headers)
    assert r.status_code == 200
    assert r.json()["email"] == "alice@example.com"
    assert "password_hash" not in r.json()


async def test_password_is_hashed_with_argon2id(client: AsyncClient) -> None:
    await register_and_login(client, "hash@example.com")
    async with get_sessionmaker()() as s:
        user = (await s.execute(select(User))).scalar_one()
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash


async def test_duplicate_email_rejected(client: AsyncClient) -> None:
    await register_and_login(client, "dup@example.com")
    r = await client.post(
        "/api/v1/auth/register", json={"email": "DUP@example.com", "password": PASSWORD}
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "email_taken"


async def test_weak_password_rejected(client: AsyncClient) -> None:
    for pw in ["short1", "onlyletterslong", "12345678901"]:
        r = await client.post(
            "/api/v1/auth/register", json={"email": "weak@example.com", "password": pw}
        )
        assert r.status_code == 422, pw


async def test_wrong_password_and_unknown_email_look_identical(client: AsyncClient) -> None:
    await register_and_login(client, "bob@example.com")
    a = await client.post(
        "/api/v1/auth/login", json={"email": "bob@example.com", "password": "wrong-pass-1"}
    )
    b = await client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-pass-1"}
    )
    assert a.status_code == b.status_code == 401
    assert a.json()["error"]["message"] == b.json()["error"]["message"]


async def test_account_lockout_after_repeated_failures(client: AsyncClient, settings) -> None:  # type: ignore[no-untyped-def]
    settings.rate_limit_enabled = False
    try:
        await register_and_login(client, "lock@example.com")
        for _ in range(settings.login_max_failures):
            r = await client.post(
                "/api/v1/auth/login", json={"email": "lock@example.com", "password": "bad-pass-1"}
            )
            assert r.status_code == 401
        r = await client.post(
            "/api/v1/auth/login", json={"email": "lock@example.com", "password": PASSWORD}
        )
        assert r.status_code == 423
        async with get_sessionmaker()() as s:
            actions = (await s.execute(select(AuditLog.action))).scalars().all()
        assert "user.locked" in actions
    finally:
        settings.rate_limit_enabled = True


async def test_login_rate_limited(client: AsyncClient, settings) -> None:  # type: ignore[no-untyped-def]
    codes = []
    for _ in range(settings.rate_limit_auth_per_minute + 1):
        r = await client.post(
            "/api/v1/auth/login", json={"email": "rl@example.com", "password": "whatever-1"}
        )
        codes.append(r.status_code)
    assert codes[-1] == 429
    assert "Retry-After" in r.headers


async def test_refresh_rotates_token_and_requires_csrf(client: AsyncClient) -> None:
    await register_and_login(client, "rot@example.com")
    old = client.cookies.get("pp_refresh")
    assert old

    r = await client.post("/api/v1/auth/refresh")  # no CSRF header
    assert r.status_code == 403

    r = await client.post("/api/v1/auth/refresh", headers=csrf(client))
    assert r.status_code == 200
    assert r.json()["access_token"]
    assert client.cookies.get("pp_refresh") != old


async def test_refresh_token_reuse_revokes_session(client: AsyncClient) -> None:
    u = await register_and_login(client, "reuse@example.com")
    stolen = client.cookies.get("pp_refresh")
    r = await client.post("/api/v1/auth/refresh", headers=csrf(client))
    assert r.status_code == 200

    # Move the rotation outside the grace window, then replay the stolen token.
    async with get_sessionmaker()() as s:
        await s.execute(
            update(RefreshToken)
            .where(RefreshToken.token_hash == hash_token(stolen))
            .values(used_at=utcnow() - timedelta(minutes=5))
        )
        await s.commit()
    attacker = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    attacker.cookies.set("pp_refresh", stolen, path="/api/v1/auth")
    attacker.cookies.set(CSRF_COOKIE, "x")
    r = await attacker.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": "x"})
    assert r.status_code == 401
    await attacker.aclose()

    # The legitimate session is now revoked as well.
    r = await client.get("/api/v1/auth/me", headers=u.headers)
    assert r.status_code == 401


async def test_concurrent_refresh_within_grace_window_is_not_theft(client: AsyncClient) -> None:
    u = await register_and_login(client, "tabs@example.com")
    first = client.cookies.get("pp_refresh")
    r = await client.post("/api/v1/auth/refresh", headers=csrf(client))
    assert r.status_code == 200
    other_tab = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    other_tab.cookies.set("pp_refresh", first, path="/api/v1/auth")
    other_tab.cookies.set(CSRF_COOKIE, "y")
    r = await other_tab.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": "y"})
    assert r.status_code == 200
    await other_tab.aclose()
    assert (await client.get("/api/v1/auth/me", headers=u.headers)).status_code == 200


async def test_logout_invalidates_access_token_immediately(client: AsyncClient) -> None:
    u = await register_and_login(client, "out@example.com")
    r = await client.post("/api/v1/auth/logout", headers=csrf(client))
    assert r.status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=u.headers)).status_code == 401


async def test_invalid_and_missing_tokens(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    r = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


async def test_password_reset_flow(client: AsyncClient) -> None:
    u = await register_and_login(client, "reset@example.com")
    r = await client.post("/api/v1/auth/forgot-password", json={"email": "reset@example.com"})
    assert r.status_code == 200
    # Unknown email gets the same answer.
    r2 = await client.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"})
    assert r2.json() == r.json()

    # Tokens are only stored hashed; insert a known one to drive the flow.
    raw = "known-reset-token-for-testing-0123456789"
    async with get_sessionmaker()() as s:
        user = (await s.execute(select(User))).scalar_one()
        s.add(
            OneTimeToken(
                user_id=user.id,
                purpose=TokenPurpose.PASSWORD_RESET,
                token_hash=hash_token(raw),
                expires_at=utcnow() + timedelta(minutes=5),
            )
        )
        await s.commit()

    new_pw = "brand-new-pass-77"
    r = await client.post(
        "/api/v1/auth/reset-password", json={"token": raw, "new_password": new_pw}
    )
    assert r.status_code == 200
    # Old sessions are gone, token is single-use, new password works.
    assert (await client.get("/api/v1/auth/me", headers=u.headers)).status_code == 401
    r = await client.post(
        "/api/v1/auth/reset-password", json={"token": raw, "new_password": "another-pass-88"}
    )
    assert r.status_code == 401
    r = await client.post(
        "/api/v1/auth/login", json={"email": "reset@example.com", "password": new_pw}
    )
    assert r.status_code == 200


async def test_email_verification(client: AsyncClient) -> None:
    await register_and_login(client, "verify@example.com")
    raw = "known-verify-token-for-testing-0123456789"
    async with get_sessionmaker()() as s:
        user = (await s.execute(select(User))).scalar_one()
        assert user.email_verified is False
        s.add(
            OneTimeToken(
                user_id=user.id,
                purpose=TokenPurpose.EMAIL_VERIFICATION,
                token_hash=hash_token(raw),
                expires_at=utcnow() + timedelta(hours=1),
            )
        )
        await s.commit()
    r = await client.post("/api/v1/auth/verify-email", json={"token": raw})
    assert r.status_code == 200
    async with get_sessionmaker()() as s:
        assert (await s.execute(select(User.email_verified))).scalar_one() is True


async def test_require_email_verification_blocks_login(client: AsyncClient, settings) -> None:  # type: ignore[no-untyped-def]
    settings.require_email_verification = True
    try:
        await client.post(
            "/api/v1/auth/register", json={"email": "nv@example.com", "password": PASSWORD}
        )
        r = await client.post(
            "/api/v1/auth/login", json={"email": "nv@example.com", "password": PASSWORD}
        )
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "email_not_verified"
    finally:
        settings.require_email_verification = False


async def test_change_password_signs_out_other_sessions(client: AsyncClient) -> None:
    a = await register_and_login(client, "chg@example.com")
    r = await client.post(
        "/api/v1/auth/login", json={"email": "chg@example.com", "password": PASSWORD}
    )
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "changed-pass-99"},
        headers=a.headers,
    )
    assert r.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=a.headers)).status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=other)).status_code == 401


async def test_list_and_revoke_sessions(client: AsyncClient) -> None:
    a = await register_and_login(client, "sess@example.com")
    r = await client.post(
        "/api/v1/auth/login", json={"email": "sess@example.com", "password": PASSWORD}
    )
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    sessions = (await client.get("/api/v1/auth/sessions", headers=a.headers)).json()
    assert len(sessions) == 2
    assert sum(s["current"] for s in sessions) == 1
    target = next(s for s in sessions if not s["current"])
    r = await client.delete(f"/api/v1/auth/sessions/{target['id']}", headers=a.headers)
    assert r.status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=other)).status_code == 401


async def test_errors_do_not_leak_internals(client: AsyncClient) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": "not-an-email"})
    body = r.json()
    assert r.status_code == 422
    assert set(body["error"]) >= {"code", "message"}
    assert "Traceback" not in r.text
