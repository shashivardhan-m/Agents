"""Phase 6 production hardening unit and regression tests."""

from __future__ import annotations

import builtins
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.celery_app import celery_app
from app.core.config import Settings, settings
from app.evaluation.nli import get_nli_engine
from app.main import get_application
from app.models import Span, Trace
from app.services.evaluation import input_from_payload, input_from_trace


def test_strict_production_secrets_validation():
    strong_secret = "xK9!vQ2#mN7@pL4$zR8&wT5^yH1*bF6%"
    base_kwargs = {
        "APP_ENV": "production",
        "STRICT_PRODUCTION_SECRETS": True,
        "DEBUG": False,
        "COOKIE_SECURE": True,
        "SECRET_KEY": strong_secret,
        "ALLOWED_ORIGINS": ["https://arp.example.com"],
        "POSTGRES_PASSWORD": "ultra-strong-prod-db-password-99",
        "DATABASE_URL": "postgresql+asyncpg://arp_prod:ultra-strong-prod-db-password-99@postgres:5432/arp_prod",
        "REDIS_HOST": "redis",
        "REDIS_PASSWORD": "ultra-strong-redis-password-99",
        "METRICS_TOKEN": "prod-metrics-bearer-token-123456",
    }
    valid = Settings(**base_kwargs)
    valid.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    missing_redis_pw = Settings(**{**base_kwargs, "REDIS_PASSWORD": None})
    with pytest.raises(ValueError, match="REDIS_PASSWORD"):
        missing_redis_pw.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    weak_metrics = Settings(**{**base_kwargs, "METRICS_TOKEN": "short"})
    with pytest.raises(ValueError, match="METRICS_TOKEN"):
        weak_metrics.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    localhost_origin = Settings(
        **{**base_kwargs, "ALLOWED_ORIGINS": ["https://localhost:3000"]}
    )
    with pytest.raises(ValueError, match="Localhost origin"):
        localhost_origin.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})

    lexical_fallback = Settings(**{**base_kwargs, "ALLOW_LEXICAL_FALLBACK_ON_NEURAL": True})
    with pytest.raises(ValueError, match="ALLOW_LEXICAL_FALLBACK_ON_NEURAL"):
        lexical_fallback.validate_production_security(env_mapping={"SECRET_KEY": strong_secret})


def test_neural_backend_fails_loudly_without_silent_lexical_fallback(monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "app.evaluation.neural_nli":
            raise ImportError("transformers missing in minimal container")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="Neural NLI backend requires optional dependencies"):
        get_nli_engine("neural")


def test_split_worker_queue_routing_maps_neural_tasks(monkeypatch):
    monkeypatch.setattr(settings, "SPLIT_WORKER_QUEUES", True)
    import importlib

    import app.core.celery_app as mod

    importlib.reload(mod)
    try:
        routes = mod.celery_app.conf.task_routes
        assert routes["app.workers.tasks.eval_run_job"]["queue"] == "neural"
        assert routes["app.workers.tasks.experiment_run_job"]["queue"] == "neural"
        assert routes["app.workers.tasks.process_trace_job"]["queue"] == "ops"
    finally:
        monkeypatch.setattr(settings, "SPLIT_WORKER_QUEUES", False)
        importlib.reload(mod)
        assert celery_app.conf.task_routes == {}


def test_registration_gate_blocks_public_signup_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_PUBLIC_REGISTRATION", False)
    monkeypatch.setattr(settings, "REGISTRATION_INVITE_CODE", "phase6-invite-secret")
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    app = get_application()
    client = TestClient(app)

    blocked = client.post(
        "/api/v1/auth/register",
        json={"email": f"u-{uuid.uuid4().hex[:6]}@example.com", "password": "StrongPassword123!"},
    )
    assert blocked.status_code == 403
    assert "disabled" in blocked.json()["detail"].lower()

    wrong_code = client.post(
        "/api/v1/auth/register",
        headers={"X-Invite-Code": "wrong-code"},
        json={"email": f"u-{uuid.uuid4().hex[:6]}@example.com", "password": "StrongPassword123!"},
    )
    assert wrong_code.status_code == 403


def test_input_from_trace_coerces_list_context_safely():
    trace = Trace(trace_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()), name="list-ctx", status="ended")
    span = Span(
        span_id=str(uuid.uuid4()),
        trace_id=trace.trace_id,
        span_name="rag",
        span_type="llm",
        status="ended",
        attributes={
            "question": "What does ARP do?",
            "answer": "ARP monitors agents.",
            "context": ["ARP monitors distributed agents."],
        },
    )
    ei = input_from_trace(trace, [span])
    assert ei.context_text is None
    assert ei.contexts == ["ARP monitors distributed agents."]
    assert ei.evidence_chunks() == ["ARP monitors distributed agents."]

    ei2 = input_from_payload({"question": "Q", "answer": "A", "context": ["c1", "c2"]})
    assert ei2.context_text is None
    assert ei2.contexts == ["c1", "c2"]
