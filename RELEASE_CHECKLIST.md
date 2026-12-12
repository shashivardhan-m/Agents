# Release Checklist

## Pre-Release Validation

### Code Quality
- [ ] All Ruff checks pass (`ruff check .`)
- [ ] All mypy checks pass (`mypy .`)
- [ ] All TypeScript checks pass (`tsc --noEmit`)
- [ ] All ESLint checks pass (`eslint .`)
- [ ] No TODO/FIXME comments in production code paths
- [ ] No hardcoded secrets, credentials, or API keys
- [ ] No `print()` statements in production code (use structured logging)
- [ ] No commented-out code blocks
- [ ] All public functions/classes have docstrings
- [ ] Type hints on all public APIs

### Testing
- [ ] Backend unit tests pass (`pytest apps/api/tests/ -v`)
- [ ] PostgreSQL integration tests pass (`pytest apps/api/tests/ -k pg -v`)
- [ ] Redis integration tests pass (`pytest apps/api/tests/ -k redis -v`)
- [ ] SDK tests pass (`pytest packages/python-sdk/tests/ -v`)
- [ ] Neural evaluator tests pass (when implemented)
- [ ] Benchmark tests pass (when implemented)
- [ ] Experiment tests pass
- [ ] Guardrail tests pass
- [ ] Security tests pass
- [ ] Worker recovery tests pass
- [ ] Frontend unit tests pass (`npm test --prefix apps/web`)
- [ ] Playwright E2E tests pass (`npm run test:e2e --prefix apps/web`)
- [ ] Load tests execute without errors
- [ ] Packaging tests pass (wheel/sdist build and install)

### Security
- [ ] Gitleaks scan clean (`gitleaks detect --source . --verbose`)
- [ ] pip-audit clean (`pip-audit -r apps/api/pyproject.toml`)
- [ ] npm audit clean (`npm audit --prefix apps/web`)
- [ ] Trivy scan clean on Docker images (`trivy image <image>`)
- [ ] No critical/high vulnerabilities unaddressed
- [ ] All dependencies have acceptable licenses
- [ ] SBOM generated for release artifacts

### Build & Packaging
- [ ] Production frontend build succeeds (`npm run build --prefix apps/web`)
- [ ] API Docker image builds (`docker build -t agent-reliability-api:latest apps/api`)
- [ ] Web Docker image builds (`docker build -t agent-reliability-web:latest apps/web`)
- [ ] Neural inference Docker image builds (when implemented)
- [ ] Python SDK wheel builds (`pip wheel packages/python-sdk -w dist/`)
- [ ] Python SDK sdist builds (`pip wheel packages/python-sdk --no-binary :all: -w dist/`)
- [ ] SDK installs from wheel (`pip install dist/agent_reliability-*.whl`)
- [ ] SDK installs from sdist (`pip install dist/agent_reliability-*.tar.gz`)
- [ ] Multi-arch images (amd64/arm64) build successfully

### Database
- [ ] All Alembic migrations apply cleanly on fresh DB (`alembic upgrade head`)
- [ ] Single migration head (`alembic heads` returns one)
- [ ] No schema drift (`alembic check` or equivalent)
- [ ] Migration down/upgrade round-trip works
- [ ] Seed data loads correctly (if applicable)
- [ ] Backup/restore procedure tested

### Configuration
- [ ] All required environment variables documented
- [ ] `.env.example` complete and accurate
- [ ] No hardcoded configuration in code
- [ ] Secrets managed via environment/external secret store
- [ ] Feature flags documented and default to safe values

---

## Release Candidate Verification

### Docker Deployment
- [ ] `docker-compose -f docker-compose.yml -f docker-compose.prod.yml up -d` starts all services
- [ ] All services report healthy (`docker-compose ps`)
- [ ] PostgreSQL accessible and migrations applied
- [ ] Redis accessible
- [ ] FastAPI backend responds to `/health`
- [ ] Celery workers registered and processing
- [ ] Scheduler running periodic tasks
- [ ] Next.js frontend accessible
- [ ] Neural inference service healthy (when implemented)
- [ ] Monitoring stack accessible (Prometheus, Grafana)
- [ ] Logs structured and queryable
- [ ] Graceful shutdown on `docker-compose down`
- [ ] Restart recovery verified (stop/start preserves data)
- [ ] ARM64 compatibility verified (if target platform)

### End-to-End User Journey
- [ ] User registration works
- [ ] User login works
- [ ] Organization creation works
- [ ] Project creation works
- [ ] API key creation works
- [ ] SDK installation in isolated venv works
- [ ] Reference RAG agent executes and submits traces
- [ ] Nested traces submitted and visible
- [ ] PostgreSQL persistence verified
- [ ] Background job processing verified
- [ ] Trace explorer shows traces in browser
- [ ] Dataset creation from traces works
- [ ] Benchmark import works
- [ ] Immutable dataset version creation works
- [ ] Lexical evaluation runs and produces results
- [ ] Neural NLI evaluation runs and produces results
- [ ] Claim-level evidence inspection works in UI
- [ ] Prompt version creation works
- [ ] Baseline experiment run works
- [ ] Candidate experiment run works
- [ ] Quality/cost/latency comparison works
- [ ] Regression failure triggered and detected
- [ ] CLI returns correct failure exit code
- [ ] Guardrail policy creation works
- [ ] Policy-violating request blocked/redacted
- [ ] Security incident persisted and visible
- [ ] Alert rule creation works
- [ ] Alert triggers and fires
- [ ] Notification delivered to local test receiver
- [ ] All frontend pages load with real data
- [ ] User permissions enforced
- [ ] API key revocation works
- [ ] Revoked key rejected
- [ ] Cross-tenant access denied

### Performance Baselines
- [ ] Trace ingestion: >1000 req/s sustained (p99 <500ms)
- [ ] Evaluation API: >100 req/s sustained (p99 <2s)
- [ ] Neural inference: >10 req/s (batch=8, p99 <5s)
- [ ] Experiment execution: scales with workers
- [ ] Background queue latency: p99 <30s
- [ ] Dashboard API: p99 <200ms
- [ ] Memory usage stable under load (no leaks)
- [ ] CPU utilization reasonable (<80% sustained)
- [ ] Worker saturation handled gracefully

### Documentation
- [ ] README.md accurate and complete
- [ ] ARCHITECTURE.md reflects actual system
- [ ] SECURITY.md covers threat model and mitigations
- [ ] CONTRIBUTING.md guides contributors
- [ ] CHANGELOG.md updated for release
- [ ] API documentation published and accurate
- [ ] SDK documentation published and accurate
- [ ] Evaluator methodology documented
- [ ] Benchmark methodology documented
- [ ] Experiment methodology documented
- [ ] Deployment guide tested end-to-end
- [ ] Troubleshooting guide covers common issues
- [ ] ADRs recorded for key decisions
- [ ] Known limitations honestly stated
- [ ] System architecture diagram current
- [ ] DB relationship diagram current
- [ ] Sequence diagrams (trace, eval, experiment, security) current
- [ ] Dashboard screenshots current (not mockups)
- [ ] Quickstart reproducible in <15 minutes

---

## Release Artifacts

### Source Distribution
- [ ] Clean git tag created (`git tag -a v0.1.0-rc1 -m "Release candidate 1"`)
- [ ] Source archive created (`git archive --format=tar.gz -o agent-reliability-v0.1.0-rc1.tar.gz v0.1.0-rc1`)
- [ ] SHA-256 checksum generated (`sha256sum agent-reliability-v0.1.0-rc1.tar.gz > SHA256SUMS`)
- [ ] Archive extracts cleanly and builds

### Docker Images
- [ ] API image tagged (`docker tag agent-reliability-api:latest ghcr.io/shashivardhan-m/agent-reliability-api:v0.1.0-rc1`)
- [ ] Web image tagged (`docker tag agent-reliability-web:latest ghcr.io/shashivardhan-m/agent-reliability-web:v0.1.0-rc1`)
- [ ] Neural inference image tagged (when implemented)
- [ ] Images pushed to registry (if publishing)
- [ ] Image digests recorded in release notes
- [ ] Multi-arch manifests created (if applicable)

### Python SDK
- [ ] Wheel uploaded to PyPI test (or internal index)
- [ ] Sdist uploaded to PyPI test (or internal index)
- [ ] Installation verified from index
- [ ] Version matches release tag

### Release Notes
- [ ] Generated from CHANGELOG.md
- [ ] Includes: new features, bug fixes, breaking changes, known issues
- [ ] Links to migration guide (if applicable)
- [ ] Lists all Docker image tags and digests
- [ ] Lists SDK version
- [ ] Lists benchmark results summary
- [ ] Security advisories (if any)

---

## Post-Release

### Monitoring
- [ ] Deployment monitored for 24h post-release
- [ ] Error rates within acceptable bounds
- [ ] Latency within SLA
- [ ] Resource utilization stable
- [ ] Alerting rules firing correctly

### Rollback Plan
- [ ] Rollback procedure documented
- [ ] Database migration rollback tested
- [ ] Previous Docker image tags available
- [ ] Rollback decision criteria defined

### Communication
- [ ] Release announcement prepared
- [ ] Stakeholders notified
- [ ] Documentation site updated
- [ ] Changelog published

---

## Sign-Off

| Role | Name | Date | Signature |
|------|------|------|-----------|
| Platform Lead | | | |
| Security Review | | | |
| QA Lead | | | |
| Documentation Lead | | | |

---

## Release Status

- **Target Version**: v0.1.0-rc1
- **Target Date**: TBD
- **Current Status**: PRE-ALPHA (Stage 1 in progress)
- **Blockers**: See FINAL_VERIFICATION_REPORT.md
- **Go/No-Go Decision**: PENDING

---

*Checklist Version: 1.0*
*Last Updated: 2026-12-12*