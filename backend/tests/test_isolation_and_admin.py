"""Workspace isolation and backend-enforced authorization (acceptance criterion: users cannot
access each other's data; admin functions are protected on the backend)."""

import uuid

from httpx import AsyncClient
from sqlalchemy import update

from app.core.principal import Principal
from app.db.session import get_sessionmaker
from app.models.user import User
from app.repositories.audit import AuditRepository
from tests.conftest import PASSWORD, register_and_login


async def make_admin(email: str) -> None:
    async with get_sessionmaker()() as s:
        await s.execute(update(User).where(User.email == email).values(role="admin"))
        await s.commit()


async def test_dashboard_only_shows_own_activity(client: AsyncClient) -> None:
    a = await register_and_login(client, "a@example.com")
    b = await register_and_login(client, "b@example.com")
    dash_a = (await client.get("/api/v1/workspace/dashboard", headers=a.headers)).json()
    assert dash_a["recent_activity"]
    async with get_sessionmaker()() as s:
        b_events = await AuditRepository(s).list_for_actor(
            Principal(uuid.UUID(b.user["id"]), uuid.uuid4(), "user")
        )
    b_ids = {str(e.id) for e in b_events}
    assert b_ids
    assert not b_ids & {e["id"] for e in dash_a["recent_activity"]}


async def test_cannot_revoke_another_users_session(client: AsyncClient) -> None:
    a = await register_and_login(client, "a2@example.com")
    b = await register_and_login(client, "b2@example.com")
    b_session = (await client.get("/api/v1/auth/sessions", headers=b.headers)).json()[0]["id"]
    r = await client.delete(f"/api/v1/auth/sessions/{b_session}", headers=a.headers)
    assert r.status_code == 404  # not 403: don't reveal it exists
    assert (await client.get("/api/v1/auth/me", headers=b.headers)).status_code == 200


async def test_admin_endpoints_forbidden_to_users(client: AsyncClient) -> None:
    u = await register_and_login(client, "user@example.com")
    for path in ["/api/v1/admin/users", "/api/v1/admin/audit-logs", "/api/v1/admin/usage"]:
        r = await client.get(path, headers=u.headers)
        assert r.status_code == 403, path


async def test_role_change_applies_without_waiting_for_token_expiry(client: AsyncClient) -> None:
    u = await register_and_login(client, "promote@example.com")
    await make_admin("promote@example.com")
    # Promotion is read from the DB on each request.
    assert (await client.get("/api/v1/admin/users", headers=u.headers)).status_code == 200


async def test_admin_can_deactivate_user_and_their_sessions_end(client: AsyncClient) -> None:
    admin = await register_and_login(client, "admin@example.com")
    await make_admin("admin@example.com")
    victim = await register_and_login(client, "victim@example.com")
    r = await client.patch(
        f"/api/v1/admin/users/{victim.user['id']}",
        json={"is_active": False},
        headers=admin.headers,
    )
    assert r.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers=victim.headers)).status_code == 401
    r = await client.post(
        "/api/v1/auth/login", json={"email": "victim@example.com", "password": PASSWORD}
    )
    assert r.status_code == 401


async def test_last_admin_cannot_be_demoted(client: AsyncClient) -> None:
    admin = await register_and_login(client, "solo@example.com")
    await make_admin("solo@example.com")
    r = await client.patch(
        f"/api/v1/admin/users/{admin.user['id']}", json={"role": "user"}, headers=admin.headers
    )
    assert r.status_code == 409


async def test_profile_update_and_account_deletion(client: AsyncClient) -> None:
    u = await register_and_login(client, "del@example.com")
    r = await client.patch(
        "/api/v1/users/me",
        json={"full_name": "  Mariam ", "preferred_language": "ar", "theme": "dark"},
        headers=u.headers,
    )
    assert r.status_code == 200
    assert r.json()["full_name"] == "Mariam"
    assert r.json()["preferred_language"] == "ar"

    r = await client.post(
        "/api/v1/users/me/delete", json={"password": "wrong-pw-1"}, headers=u.headers
    )
    assert r.status_code == 401
    r = await client.post("/api/v1/users/me/delete", json={"password": PASSWORD}, headers=u.headers)
    assert r.status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=u.headers)).status_code == 401
    # The email can be registered again.
    r = await client.post(
        "/api/v1/auth/register", json={"email": "del@example.com", "password": PASSWORD}
    )
    assert r.status_code == 201


async def test_health(client: AsyncClient) -> None:
    r = await client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["checks"]["database"] is True
    assert (await client.get("/api/v1/health/live")).json() == {"status": "ok"}


async def test_metrics_exposed(client: AsyncClient) -> None:
    await client.get("/api/v1/health/live")
    r = await client.get("/metrics")
    assert r.status_code == 200
    assert "paperpilot_http_requests_total" in r.text
    assert '/health/live"' in r.text
