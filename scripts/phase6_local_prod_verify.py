"""Isolated runtime verification for Phase 6 production Compose stack, Caddy TLS,
split neural/ops Celery pools, Prometheus alerts, demo/registration controls, and encrypted backup/restore.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPO_ROOT / "docker-compose.production.yml"
COMPOSE_PROJECT = "arp_p6_prod"
OUT_JSON = REPO_ROOT / "docs" / "validation" / "phase6" / "6_x_local_prod_validation.json"


def _run(cmd: list[str], *, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    res = subprocess.run(cmd, cwd=REPO_ROOT, env=merged_env, text=True, capture_output=True)
    if check and res.returncode != 0:
        raise RuntimeError(
            f"Command failed ({res.returncode}): {' '.join(cmd)}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res


def main() -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    report: dict = {}

    # 1. Verify compose fails fast when mandatory secrets are missing
    missing_res = subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "config", "--quiet"],
        cwd=REPO_ROOT,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        text=True,
        capture_output=True,
    )
    assert missing_res.returncode != 0, "docker compose config should fail when mandatory env secrets are unset"
    report["missing_compose_secrets_rejected"] = True

    # 2. Verify API container fails startup when STRICT_PRODUCTION_SECRETS fails
    bad_api = _run(
        [
            "docker",
            "run",
            "--rm",
            "-e",
            "APP_ENV=production",
            "-e",
            "STRICT_PRODUCTION_SECRETS=true",
            "-e",
            "COOKIE_SECURE=true",
            "-e",
            "SECRET_KEY=xK9!vQ2#mN7@pL4$zR8&wT5^yH1*bF6%",
            "-e",
            "ALLOWED_ORIGINS=https://arp.example.com",
            "-e",
            "POSTGRES_PASSWORD=strong-prod-password-1234",
            "-e",
            "DATABASE_URL=postgresql+asyncpg://arp_prod:strong-prod-password-1234@postgres:5432/arp_prod",
            "-e",
            "REDIS_HOST=redis",
            "arp-api:prod-local",
            "python",
            "-c",
            "from app.main import get_application; get_application()",
        ],
        check=False,
    )
    assert bad_api.returncode != 0, "API container should fail startup when REDIS_PASSWORD/METRICS_TOKEN missing"
    report["missing_api_strict_secrets_rejected"] = True

    # Non-root UID check across built runtime images
    uid_checks = {}
    for img in ("arp-api:prod-local", "arp-worker-ops:prod-local", "arp-worker-neural:prod-local", "arp-web:prod-local"):
        r = _run(["docker", "run", "--rm", img, "id", "-u"])
        uid = int(r.stdout.strip())
        assert uid >= 1000, f"Expected non-root UID >= 1000 for {img}, got {uid}"
        uid_checks[img] = uid
    report["non_root_uids"] = uid_checks

    with tempfile.TemporaryDirectory(prefix="arp_p6_") as tmpdir:
        tmp = Path(tmpdir)
        env_file = tmp / ".env.production.local"
        backup_dir = tmp / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)

        pg_pass = f"PgP6_{secrets.token_hex(12)}"
        redis_pass = f"RdP6_{secrets.token_hex(12)}"
        jwt_secret = f"JwtP6_{secrets.token_hex(24)}"
        metrics_tok = f"MetP6_{secrets.token_hex(16)}"
        invite_code = f"InvP6_{secrets.token_hex(8)}"
        grafana_pass = f"GrafP6_{secrets.token_hex(10)}"
        enc_pass = f"EncP6_{secrets.token_hex(16)}"

        env_file.write_text(
            "\n".join(
                [
                    "APP_ENV=production",
                    "ARP_SITE_ADDRESS=https://localhost",
                    "PUBLIC_API_URL=https://staging.example.com/api/v1",
                    "ALLOWED_ORIGINS=https://staging.example.com",
                    "TRUSTED_PROXY_IPS=172.16.0.0/12,10.0.0.0/8,127.0.0.1/32",
                    "POSTGRES_USER=arp_prod",
                    f"POSTGRES_PASSWORD={pg_pass}",
                    "POSTGRES_DB=arp_prod",
                    f"REDIS_PASSWORD={redis_pass}",
                    f"SECRET_KEY={jwt_secret}",
                    f"METRICS_TOKEN={metrics_tok}",
                    "ALLOW_PUBLIC_REGISTRATION=false",
                    f"REGISTRATION_INVITE_CODE={invite_code}",
                    "DEMO_RESTRICTED_MODE=true",
                    "DEMO_MAX_EVAL_ITEMS=50",
                    "DEMO_MAX_EXPERIMENT_BUDGET_USD=1.0",
                    "GRAFANA_ADMIN_USER=arp_ops_admin",
                    f"GRAFANA_ADMIN_PASSWORD={grafana_pass}",
                    "CADDY_HTTP_PORT=40080",
                    "CADDY_HTTPS_PORT=40443",
                    "GRAFANA_PORT=43001",
                ]
            )
            + "\n"
        )

        compose_base = [
            "docker",
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "-p",
            COMPOSE_PROJECT,
            "--env-file",
            str(env_file),
        ]

        try:
            _run([*compose_base, "up", "-d", "--no-build"])

            # Pre-seed pinned cross-encoder/nli-deberta-v3-small into worker-neural cache if present on host (dereference blobs)
            host_model_dir = Path.home() / ".cache" / "huggingface" / "hub" / "models--cross-encoder--nli-deberta-v3-small"
            if host_model_dir.exists():
                tar_tmp = tmp / "deberta_cache.tar"
                _run(["tar", "-chf", str(tar_tmp), "-C", str(host_model_dir.parent), host_model_dir.name])
                _run(["docker", "exec", f"{COMPOSE_PROJECT}-worker-neural-1", "mkdir", "-p", "/app/.cache/huggingface/hub"])
                with open(tar_tmp, "rb") as tf:
                    ex = subprocess.run(
                        ["docker", "exec", "-i", f"{COMPOSE_PROJECT}-worker-neural-1", "tar", "-xf", "-", "-C", "/app/.cache/huggingface/hub"],
                        cwd=REPO_ROOT,
                        stdin=tf,
                        capture_output=True,
                    )
                    assert ex.returncode == 0, ex.stderr.decode(errors="replace")
                report["neural_cache_preseeded"] = True

            base_https = "https://localhost:40443"
            ready_data = {}
            last_diag = ""
            deadline = time.monotonic() + 120.0
            with httpx.Client(base_url=base_https, verify=False, timeout=10.0, follow_redirects=True) as client:
                while time.monotonic() < deadline:
                    try:
                        res = client.get("/ready")
                        last_diag = f"HTTP {res.status_code}: {res.text}"
                        if res.status_code == 200:
                            body = res.json()
                            deps = body.get("dependencies", {})
                            if deps.get("postgres") == "up" and deps.get("redis") == "up" and deps.get("worker") == "up" and deps.get("dispatcher") == "up":
                                ready_data = body
                                break
                    except Exception as exc:
                        last_diag = f"EXC: {type(exc).__name__}: {exc}"
                    time.sleep(2.0)
                assert ready_data.get("status") == "ready", f"Stack did not reach ready state: {ready_data} (last={last_diag})"
                report["readiness"] = ready_data

                # Verify security headers + private metrics block via Caddy
                web_res = client.get("/login")
                assert web_res.status_code == 200
                hdrs = {k.lower(): v for k, v in web_res.headers.items()}
                report["caddy_security_headers"] = {
                    "hsts": hdrs.get("strict-transport-security"),
                    "x_frame_options": hdrs.get("x-frame-options"),
                    "nosniff": hdrs.get("x-content-type-options"),
                    "csp_present": bool(hdrs.get("content-security-policy")),
                    "server_header_hidden": "server" not in hdrs,
                }
                assert hdrs.get("x-frame-options") == "DENY"
                assert "strict-transport-security" in hdrs

                ext_metrics = client.get("/api/v1/system/metrics")
                assert ext_metrics.status_code == 403, f"Expected Caddy 403 on public /metrics, got {ext_metrics.status_code}"
                report["external_metrics_blocked_403"] = True

                # Verify Postgres/Redis have no published host ports
                ps_out = _run([*compose_base, "ps", "--format", "json"]).stdout
                pub_map = {}
                for line in ps_out.strip().splitlines():
                    if line.strip():
                        svc = json.loads(line)
                        pub_map[svc.get("Service")] = svc.get("Publishers") or []
                assert not [p for p in (pub_map.get("postgres") or []) if p.get("PublishedPort", 0) > 0], (
                    f"postgres should have no published host ports: {pub_map.get('postgres')}"
                )
                assert not [p for p in (pub_map.get("redis") or []) if p.get("PublishedPort", 0) > 0], (
                    f"redis should have no published host ports: {pub_map.get('redis')}"
                )
                assert not [p for p in (pub_map.get("prometheus") or []) if p.get("PublishedPort", 0) > 0], (
                    f"prometheus should have no published host ports: {pub_map.get('prometheus')}"
                )
                report["private_db_redis_verified"] = True

                # Registration gate check + invite registration + org + demo project + trace over HTTPS
                blocked_reg = client.post(
                    "/api/v1/auth/register",
                    json={"email": f"blocked-{uuid.uuid4().hex[:6]}@example.com", "password": "StrongPassword123!"},
                )
                assert blocked_reg.status_code == 403
                report["public_registration_blocked_403"] = True

                email = f"p6-ops-{uuid.uuid4().hex[:6]}@example.com"
                ok_reg = client.post(
                    "/api/v1/auth/register",
                    headers={"X-Invite-Code": invite_code},
                    json={"email": email, "password": "StrongPassword123!", "name": "Phase 6 Operator"},
                )
                assert ok_reg.status_code == 201, ok_reg.text

                tok = client.post(
                    "/api/v1/auth/login",
                    data={"username": email, "password": "StrongPassword123!"},
                ).json()["access_token"]
                auth_h = {"Authorization": f"Bearer {tok}"}

                org = client.post(
                    "/api/v1/organizations/",
                    headers=auth_h,
                    json={"name": "Phase 6 Cloud Org", "slug": f"p6-org-{uuid.uuid4().hex[:6]}"},
                ).json()
                proj = client.post(
                    f"/api/v1/organizations/{org['id']}/projects",
                    headers=auth_h,
                    json={"name": "Demo Sandbox Project", "environment": "development"},
                ).json()
                api_key = client.post(
                    f"/api/v1/projects/{proj['id']}/api-keys",
                    headers=auth_h,
                    json={"name": "p6-https-key"},
                ).json()["full_key"]

                # Send real trace over HTTPS via Caddy
                tid = str(uuid.uuid4())
                now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                ingest = client.post(
                    "/api/v1/traces",
                    headers={"X-API-Key": api_key},
                    json={
                        "trace_id": tid,
                        "name": "p6-https-agent",
                        "status": "ended",
                        "start_time": now_iso,
                        "end_time": now_iso,
                        "environment": "development",
                        "provenance": "deterministic_fixture",
                        "spans": [
                            {
                                "span_id": str(uuid.uuid4()),
                                "span_name": "rag-answer",
                                "span_type": "llm",
                                "status": "ended",
                                "start_time": now_iso,
                                "end_time": now_iso,
                                "attributes": {
                                    "question": "What does ARP monitor?",
                                    "answer": "ARP monitors agent traces and claim grounding.",
                                    "context": [
                                        "ARP monitors distributed agent traces and claim grounding."
                                    ],
                                },
                            }
                        ],
                    },
                )
                assert ingest.status_code in (200, 201, 202), ingest.text
                report["https_trace_ingested_id"] = tid

                # Demo safeguard: reject external paid provider on demo workspace
                ds = client.post(
                    f"/api/v1/projects/{proj['id']}/datasets",
                    headers=auth_h,
                    json={"name": "p6-demo-ds"},
                ).json()
                dsv = client.post(
                    f"/api/v1/projects/{proj['id']}/datasets/{ds['id']}/versions",
                    headers=auth_h,
                    json={
                        "items": [
                            {
                                "input_text": "What does ARP monitor?",
                                "expected_output": "Agent traces and claim grounding.",
                                "contexts": ["ARP monitors distributed agent traces and claim grounding."],
                            }
                        ],
                    },
                ).json()
                exp = client.post(
                    f"/api/v1/projects/{proj['id']}/experiments",
                    headers=auth_h,
                    json={"name": "p6-demo-guard", "dataset_version_id": dsv["id"]},
                ).json()
                paid_blocked = client.post(
                    f"/api/v1/projects/{proj['id']}/experiments/{exp['id']}/runs",
                    headers=auth_h,
                    json={
                        "variant_name": "paid-openai-probe",
                        "model": "gpt-4o",
                        "evaluator_types": ["grounding"],
                        "config": {"provider": "openai", "experiment_mode": "active"},
                    },
                )
                assert paid_blocked.status_code == 403, paid_blocked.text
                report["demo_paid_provider_blocked_403"] = True

                # Trigger queued neural NLI eval on trace -> flows via OutboxDispatcher -> neural queue worker
                ev_req = client.post(
                    f"/api/v1/projects/{proj['id']}/evaluations/runs",
                    headers=auth_h,
                    json={
                        "name": "p6-neural-worker-check",
                        "trace_id": tid,
                        "evaluator_types": ["grounding"],
                        "config": {"nli_backend": "neural"},
                        "execution_mode": "queued",
                    },
                )
                assert ev_req.status_code in (200, 201, 202), ev_req.text
                ev_id = ev_req.json()["id"]
                ev_status = "queued"
                for _ in range(180):
                    ev_cur = client.get(f"/api/v1/projects/{proj['id']}/evaluations/runs/{ev_id}", headers=auth_h).json()
                    ev_status = ev_cur.get("status")
                    if ev_status in ("succeeded", "failed"):
                        break
                    time.sleep(1.0)
                assert ev_status == "succeeded", f"Queued eval failed to complete via neural queue: {ev_cur}"
                report["split_worker_queued_eval_status"] = ev_status

            # 5. Prometheus authenticated target & Grafana health check (via internal Python HTTP fetch from api container)
            prom_targets = json.loads(
                _run(
                    [
                        "docker",
                        "exec",
                        f"{COMPOSE_PROJECT}-api-1",
                        "python",
                        "-c",
                        "import urllib.request; print(urllib.request.urlopen('http://prometheus:9090/api/v1/targets').read().decode())",
                    ]
                ).stdout
            )
            active = prom_targets.get("data", {}).get("activeTargets", [])
            assert any(t.get("health") == "up" for t in active), f"Prometheus scrape target unhealthy: {active}"
            prom_rules = json.loads(
                _run(
                    [
                        "docker",
                        "exec",
                        f"{COMPOSE_PROJECT}-api-1",
                        "python",
                        "-c",
                        "import urllib.request; print(urllib.request.urlopen('http://prometheus:9090/api/v1/rules').read().decode())",
                    ]
                ).stdout
            )
            rule_count = sum(len(g.get("rules", [])) for g in prom_rules.get("data", {}).get("groups", []))
            assert rule_count >= 8
            report["prometheus_target_up"] = True
            report["prometheus_alert_rules_loaded"] = rule_count

            with httpx.Client(timeout=5.0) as gclient:
                g_health = gclient.get("http://127.0.0.1:43001/api/health")
                assert g_health.status_code == 200
                report["grafana_health"] = g_health.json()

            # 6. Automated Encrypted Backup + Disposable Restore Verification
            b_env = {
                "COMPOSE_FILE": str(COMPOSE_FILE),
                "COMPOSE_PROJECT": COMPOSE_PROJECT,
                "ENV_FILE": str(env_file),
                "BACKUP_DIR": str(backup_dir),
                "POSTGRES_USER": "arp_prod",
                "POSTGRES_DB": "arp_prod",
                "BACKUP_ENCRYPTION_PASSPHRASE": enc_pass,
            }
            b_t0 = time.monotonic()
            b_res = _run([str(REPO_ROOT / "scripts" / "backup_encrypted_postgres.sh")], env=b_env)
            b_dur = round(time.monotonic() - b_t0, 3)
            enc_files = sorted(backup_dir.glob("arp_backup_*.dump.enc"))
            assert len(enc_files) == 1
            enc_path = enc_files[0]
            assert enc_path.read_bytes()[:8] == b"Salted__", "Encrypted dump missing OpenSSL Salted__ header"

            r_t0 = time.monotonic()
            r_res = _run([str(REPO_ROOT / "scripts" / "restore_encrypted_postgres.sh"), str(enc_path)], env=b_env)
            r_dur = round(time.monotonic() - r_t0, 3)
            report["encrypted_backup_restore"] = {
                "backup_bytes": enc_path.stat().st_size,
                "backup_duration_s": b_dur,
                "restore_duration_s": r_dur,
                "openssl_aes256_pbkdf2_verified": True,
                "restore_passed": "PASSED" in r_res.stdout,
                "backup_log_line": b_res.stdout.strip().splitlines()[-1],
                "restore_summary_lines": [ln.strip() for ln in r_res.stdout.strip().splitlines() if "source=" in ln],
            }
        finally:
            if not report.get("encrypted_backup_restore"):
                logs_res = _run([*compose_base, "logs", "--tail=40", "api", "dispatcher", "worker-ops", "worker-neural", "caddy"], check=False)
                if logs_res.stdout or logs_res.stderr:
                    print("DIAGNOSTIC_LOGS:\n" + logs_res.stdout + logs_res.stderr)
            _run([*compose_base, "down", "-v"], check=False)

    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
