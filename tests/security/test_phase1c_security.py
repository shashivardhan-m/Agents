"""Phase 1C security regression tests: session lifecycle, config hardening, RBAC, and audit logs."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings, settings
from app.models import AuditLog, UserSession


@pytest.mark.asyncio
async def test_session_rotation_replay_detection_logout_race_and_deactivation(
    live_api_url: str,
    db_session,
):
    """Test rotating refresh tokens, reuse detection, concurrent races, logout, and account deactivation."""
    email = f"sess-{uuid.uuid4().hex[:8]}@example.com"
    async with httpx.AsyncClient(base_url=live_api_url, timeout=10.0) as client:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "StrongPassword123!", "name": "Session User"},
        )
        assert reg.status_code == 201

        login = await client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": "StrongPassword123!"},
        )
        assert login.status_code == 200
        t1 = login.json()
        r1 = t1["refresh_token"]
        a1 = t1["access_token"]
        sid = t1["session_id"]

        # Refresh token is never stored in plaintext in PostgreSQL
        row = (
            await db_session.execute(select(UserSession).where(UserSession.id == sid))
        ).scalar_one()
        assert row.refresh_token_hash != r1
        assert len(row.refresh_token_hash) == 64

        # Concurrent refresh race on R1: at most one winner; loser gets 401
        res_pair = await asyncio.gather(
            client.post("/api/v1/auth/refresh", json={"refresh_token": r1}),
            client.post("/api/v1/auth/refresh", json={"refresh_token": r1}),
        )
        statuses = sorted(r.status_code for r in res_pair)
        assert statuses == [200, 401], statuses

        # Replay detection test on a fresh session:
        login2 = await client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": "StrongPassword123!"},
        )
        assert login2.status_code == 200
        old_refresh = login2.json()["refresh_token"]
        rot = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert rot.status_code == 200
        new_access = rot.json()["access_token"]

        # Replaying old_refresh immediately revokes the session family & rejects future requests
        replay = await client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert replay.status_code == 401
        assert "reuse" in replay.json()["detail"].lower()

        after_reuse = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"}
        )
        assert after_reuse.status_code == 401

        # Logout revokes active access token immediately (distributed + DB)
        login3 = await client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": "StrongPassword123!"},
        )
        t3 = login3.json()
        assert (
            await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {t3['access_token']}"}
            )
        ).status_code == 200
        logout_res = await client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {t3['access_token']}"},
            json={"refresh_token": t3["refresh_token"]},
        )
        assert logout_res.status_code == 200
        assert (
            await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {t3['access_token']}"}
            )
        ).status_code == 401

        # Account deactivation revokes active sessions and blocks subsequent logins/refreshes
        login4 = await client.post(
            "/api/v1/auth/login",
            data={"username": email, "password": "StrongPassword123!"},
        )
        t4 = login4.json()
        deact = await client.post(
            "/api/v1/auth/deactivate",
            headers={"Authorization": f"Bearer {t4['access_token']}"},
        )
        assert deact.status_code == 200
        assert (
            await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {t4['access_token']}"}
            )
        ).status_code == 401
        assert (
            await client.post("/api/v1/auth/refresh", json={"refresh_token": t4["refresh_token"]})
        ).status_code in (401, 403)
        assert (
            await client.post(
                "/api/v1/auth/login",
                data={"username": email, "password": "StrongPassword123!"},
            )
        ).status_code == 403

        # Ensure audit logs never store secrets or tokens
        all_audits = (await db_session.execute(select(AuditLog))).scalars().all()
        assert len(all_audits) >= 5
        for entry in all_audits:
            serialized = str(entry.sanitized_metadata or "")
            assert "StrongPassword123!" not in serialized
            assert t3["access_token"] not in serialized
            assert t3["refresh_token"] not in serialized


def test_production_configuration_validation_rejects_unsafe_defaults():
    """Verify APP_ENV=production rejects weak/default secrets, insecure cookies, wildcard CORS, and dev DBs."""
    strong_secret = "xK9!vQ2#mN7@pL4$zR8&wT5^yH1*bF6%"
    safe_kwargs = {
        "APP_ENV": "production",
        "DEBUG": False,
        "COOKIE_SECURE": True,
        "SECRET_KEY": strong_secret,
        "ALLOWED_ORIGINS": ["https://console.example.com"],
        "POSTGRES_PASSWORD": "ultra-strong-prod-db-password-99",
        "DATABASE_URL": "postgresql+asyncpg://arp_prod:ultra-strong-prod-db-password-99@postgres:5432/arp_prod",
        "REDIS_HOST": "redis",
    }
    safe_settings = Settings(**safe_kwargs)
    safe_settings.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    # Missing explicit SECRET_KEY env
    with pytest.raises(ValueError, match="SECRET_KEY must be explicitly provided"):
        safe_settings.validate_production_security(env_mapping={})

    # Default secret fragment
    bad_secret = Settings(**{**safe_kwargs, "SECRET_KEY": "development-secret-key-change-in-production-min-32"})
    with pytest.raises(ValueError, match="default or placeholder"):
        bad_secret.validate_production_security(
            env_mapping={"SECRET_KEY": bad_secret.SECRET_KEY}
        )

    # Insecure cookie
    bad_cookie = Settings(**{**safe_kwargs, "COOKIE_SECURE": False})
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        bad_cookie.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    # Wildcard CORS
    bad_cors = Settings(**{**safe_kwargs, "ALLOWED_ORIGINS": ["*"]})
    with pytest.raises(ValueError, match="Unsafe CORS origin"):
        bad_cors.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    # Default DB credential
    bad_db = Settings(
        **{
            **safe_kwargs,
            "POSTGRES_PASSWORD": "arp_password",
            "DATABASE_URL": "postgresql+asyncpg://arp_user:arp_password@postgres:5432/arp_db",
        }
    )
    with pytest.raises(ValueError, match="Default or empty PostgreSQL credentials"):
        bad_db.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})


def test_cross_tenant_audit_jobs_privilege_escalation_and_untrusted_forwarded_ip(
    live_api_url: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """Test cross-tenant operational isolation, privilege escalation blocks, and untrusted X-Forwarded-For."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as client:
        u1 = f"sec-u1-{uuid.uuid4().hex[:8]}@example.com"
        u2 = f"sec-u2-{uuid.uuid4().hex[:8]}@example.com"
        for email in (u1, u2):
            assert (
                client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": "StrongPassword123!"},
                ).status_code
                == 201
            )

        tok1 = client.post(
            "/api/v1/auth/login",
            data={"username": u1, "password": "StrongPassword123!"},
        ).json()["access_token"]
        tok2 = client.post(
            "/api/v1/auth/login",
            data={"username": u2, "password": "StrongPassword123!"},
        ).json()["access_token"]
        h1 = {"Authorization": f"Bearer {tok1}"}
        h2 = {"Authorization": f"Bearer {tok2}"}

        org1 = client.post(
            "/api/v1/organizations/",
            json={"name": "Sec Org 1", "slug": f"sec-org-1-{uuid.uuid4().hex[:8]}"},
            headers=h1,
        ).json()
        proj1 = client.post(
            f"/api/v1/organizations/{org1['id']}/projects",
            json={"name": "Sec Proj 1", "environment": "production"},
            headers=h1,
        ).json()

        # Org2 cannot access Org1 audit logs, project jobs, or project operational status
        assert client.get(f"/api/v1/organizations/{org1['id']}/audit-logs", headers=h2).status_code == 403
        assert client.get(f"/api/v1/projects/{proj1['id']}/jobs", headers=h2).status_code == 403
        assert (
            client.get(f"/api/v1/projects/{proj1['id']}/operations/status", headers=h2).status_code
            == 403
        )

        # Privilege escalation: Org1 adds User2 as ADMIN; ADMIN cannot grant OWNER role
        assert (
            client.post(
                f"/api/v1/organizations/{org1['id']}/members",
                json={"email": u2, "role": "admin"},
                headers=h1,
            ).status_code
            == 201
        )
        u3 = f"sec-u3-{uuid.uuid4().hex[:8]}@example.com"
        assert (
            client.post(
                "/api/v1/auth/register",
                json={"email": u3, "password": "StrongPassword123!"},
            ).status_code
            == 201
        )
        esc = client.post(
            f"/api/v1/organizations/{org1['id']}/members",
            json={"email": u3, "role": "owner"},
            headers=h2,
        )
        assert esc.status_code == 403

        # Spoofed X-Forwarded-For from untrusted peer cannot bypass login rate limit
        monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN_PER_MIN", 2)
        monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", [])
        for idx in range(2):
            client.post(
                "/api/v1/auth/login",
                data={"username": u1, "password": "WrongPassword123!"},
                headers={"X-Forwarded-For": f"203.0.113.{10 + idx}"},
            )
        blocked = client.post(
            "/api/v1/auth/login",
            data={"username": u1, "password": "WrongPassword123!"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert blocked.status_code == 429, (
            blocked.status_code,
            blocked.headers.get("x-ratelimit-limit"),
            blocked.headers.get("x-ratelimit-remaining"),
            blocked.headers.get("retry-after"),
        )
