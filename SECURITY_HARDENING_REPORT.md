# Security Hardening & Vulnerability Audit Report (Phase 6 — Section 6.6)

**Audit Scope**: Production Docker images (`arp-api:prod-local`, minimal `arp-worker-ops:prod-local`, neural `arp-worker-neural:prod-local`, `arp-web:prod-local`), base image comparison (`python:3.13-slim` Debian 13.8 vs `python:3.13-slim-bookworm` Debian 12.15), Python/Node package audits, Gitleaks secret scan, Caddy TLS & network isolation runtime verification.
**Machine-Readable Evidence**:
- [`docs/validation/phase6/trivy_cve_audit.json`](docs/validation/phase6/trivy_cve_audit.json)
- [`docs/validation/phase6/6_6_pkg_audit_summary.json`](docs/validation/phase6/6_6_pkg_audit_summary.json)
- [`docs/validation/phase6/6_x_local_prod_validation.json`](docs/validation/phase6/6_x_local_prod_validation.json)

---

## 1. Scanner Summary Across Production Images (Fixed vs Unfiltered Reported Separately)

| Target Image | Base OS | `pip-audit` / `npm audit` CVEs | Trivy Fixed HIGH/CRITICAL (`--ignore-unfixed`) | Trivy Unfiltered HIGH/CRITICAL (Fixed + Unfixed) |
|---|---|---:|---:|---:|
| `arp-api:prod-local` | Debian `13.8` (`python:3.13-slim`) | `0` (`70` pkgs) | **`0`** (`0` CRIT, `0` HIGH) | `47` HIGH, `0` CRIT (`0` Python pkg CVEs) |
| `arp-worker-ops:prod-local` | Debian `13.8` (`python:3.13-slim`) | `0` (`70` pkgs) | **`0`** (`0` CRIT, `0` HIGH) | `47` HIGH, `0` CRIT (`0` Python pkg CVEs) |
| `arp-worker-neural:prod-local` | Debian `13.8` (`python:3.13-slim`) | `0` (`101` pkgs) | **`0`** (`0` CRIT, `0` HIGH) | `47` HIGH, `0` CRIT (`0` Python pkg CVEs) |
| `arp-web:prod-local` | Alpine `3.23.4` (`node:20-alpine`) | `0` (`npm audit --omit=dev`) | **`0`** (`0` CRIT, `0` HIGH) | **`0`** (`0` CRIT, `0` HIGH) |
| **Base Eval**: `python:3.13-slim-bookworm` | Debian `12.15` (`bookworm`) | — | **`21` fixed HIGH/CRITICAL** | `36` HIGH/CRITICAL (`97` OS pkgs) |

- **Base Image Evaluation Decision**: Switching from `python:3.13-slim` (Debian 13 Trixie, 87 OS packages, **`0` fixed CVEs**) to `python:3.13-slim-bookworm` (97 OS packages, **`21` fixed CVEs**) worsens fixed vulnerability posture, while `alpine` musl lacks manylinux PyTorch/Transformers prebuilt wheels. Retained `python:3.13-slim` with `apt-get upgrade -y`, removed `pip`/`setuptools`/`ensurepip`, and enforced non-root `uid=1000` (`arp`).

---

## 2. Detailed Inventory & Risk Assessment of All 47 Unfixed Debian 13 HIGH Findings

All 47 findings reported identically across `arp-api`, `arp-worker-ops`, and `arp-worker-neural` (and all absent from `arp-web`) originate from **10 upstream Debian 13 CVEs across 6 source packages** where Debian has released no fixed version yet (`FixedVersion: null`):

| CVE IDs | Source & Affected Binary Packages | Installed Version | Fixed Version | Affected Images | Exploitability in ARP Deployment | Mitigation & Residual Risk |
|---|---|---|---|---|---|---|
| `CVE-2026-76642`, `CVE-2026-78408`, `CVE-2026-78409`, `CVE-2026-78410` (4 CVEs x 9 pkgs = **36 findings**) | `util-linux` (`bsdutils`, `libblkid1`, `liblastlog2-2`, `libmount1`, `libsmartcols1`, `libuuid1`, `login`, `mount`, `util-linux`) | `2.41.5-0+deb13u1` (and `login` `1:4.16.0-2+really2.41.5-0+deb13u1`) | None (`null`) | `api`, `worker-ops`, `worker-neural` | **Not exploitable via network**: requires local privilege / `mount` / `nsenter` / `login` execution. Containers run as unprivileged `arp` (`uid 1000`), execute uvicorn/Celery directly, never invoke `mount`/`nsenter` | Non-root user (`uid 1000`), minimal capabilities; **Residual Risk: Low** (non-blocking upstream OS track) |
| `CVE-2025-69720` (**4 findings**) | `ncurses` (`libncursesw6`, `libtinfo6`, `ncurses-base`, `ncurses-bin`) | `6.5+20250216-2` | None (`null`) | `api`, `worker-ops`, `worker-neural` | **Not exploitable in headless runtime**: ncurses terminal UI parsing overflow is unused by API/Celery services | No interactive TTY/terminfo parsing from untrusted input; **Residual Risk: Low** |
| `CVE-2026-119373`, `CVE-2026-119374`, `CVE-2026-119379` (**3 findings**) | `sqlite` (`libsqlite3-0`) | `3.46.1-7+deb13u2` | None (`null`) | `api`, `worker-ops`, `worker-neural` | **Not exploitable in production**: heap overflow / RCE in SQLite FTS5 & session changesets; production connects strictly to PostgreSQL 16 via `asyncpg`/`psycopg2` and never loads untrusted SQLite DBs or FTS5 | `STRICT_PRODUCTION_SECRETS` + `DATABASE_URL` validation; **Residual Risk: Low** |
| `CVE-2026-16742` (**2 findings**) | `systemd` (`libsystemd0`, `libudev1`) | `257.13-1~deb13u1` | None (`null`) | `api`, `worker-ops`, `worker-neural` | **Not exploitable in container**: `systemd-homed` local privilege escalation; containers do not run systemd/homed | Non-systemd container entrypoint (`uvicorn`/`celery`); **Residual Risk: Low** |
| `CVE-2026-54369` (**1 finding**) | `acl` (`libacl1`) | `2.3.2-2+b1` | None (`null`) | `api`, `worker-ops`, `worker-neural` | **Not exploitable remotely**: symlink ACL traversal in `libacl` tools not invoked by Python app | No user-controlled paths passed to `libacl`; **Residual Risk: Low** |
| `CVE-2026-9538` (**1 finding**) | `perl` (`perl-base`) | `5.40.1-6+deb13u1` | None (`null`) | `api`, `worker-ops`, `worker-neural` | **Not exploitable**: `perl-Archive-Tar` DoS; Perl is uninvoked by Python runtime | Rebuild on Debian base updates; **Residual Risk: Low** |

Total across Debian 13.8 runtime images: `36 (util-linux) + 4 (ncurses) + 3 (sqlite) + 2 (systemd) + 1 (acl) + 1 (perl) = 47` unfixed HIGH findings (`0` CRITICAL, `0` fixed HIGH/CRITICAL).

---

## 3. Application & Edge Hardening Verified

- **Non-Root Runtime**: Verified `uid=1000` (`api`, `worker-ops`, `worker-neural`) and `uid=1001` (`web`).
- **Caddy HTTPS Edge**: Terminated TLS cleanly, injected `Strict-Transport-Security`, `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy`, stripped `Server` header, and blocked external `/api/v1/system/metrics` (`403`).
- **Network Isolation**: `postgres`, `redis`, and `prometheus` exposed `0` host ports; `grafana` bound strictly to `127.0.0.1` loopback for AWS SSM port forwarding.
- **Abuse & Secret Enforcement**: Startup validation rejected missing/weak secrets (`missing_compose_secrets_rejected: true`, `missing_api_strict_secrets_rejected: true`), registration blocked uninvited signups (`403`), and `DEMO_RESTRICTED_MODE` blocked paid LLM providers (`403`).
