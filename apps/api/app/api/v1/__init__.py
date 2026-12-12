"""API v1 router configuration."""

from fastapi import APIRouter

from app.api.v1 import (
    alerts,
    analytics,
    api_keys,
    audit,
    auth,
    datasets,
    evaluations,
    experiments,
    guardrails,
    jobs,
    organizations,
    projects,
    prompts,
    system,
    traces,
)

api_router = APIRouter()

api_router.include_router(system.router, prefix="/system", tags=["System"])
api_router.include_router(auth.router, prefix="/auth", tags=["Authentication"])
api_router.include_router(organizations.router, prefix="/organizations", tags=["Organizations"])
api_router.include_router(projects.router, prefix="/projects", tags=["Projects"])
api_router.include_router(api_keys.router, prefix="/api-keys", tags=["API Keys"])
api_router.include_router(traces.router, prefix="/traces", tags=["Traces"])
api_router.include_router(analytics.router, prefix="/analytics", tags=["Analytics"])
api_router.include_router(jobs.router, tags=["Operations"])
api_router.include_router(audit.router, tags=["Audit Logs"])
# Phase 2: project-scoped evaluation / datasets / experiments / prompts / guardrails / alerts.
# Each sub-router defines "/{project_id}/..." paths, matching jobs.py's convention.
api_router.include_router(datasets.router, prefix="/projects", tags=["Datasets"])
api_router.include_router(evaluations.router, prefix="/projects", tags=["Evaluations"])
api_router.include_router(experiments.router, prefix="/projects", tags=["Experiments"])
api_router.include_router(prompts.router, prefix="/projects", tags=["Prompts"])
api_router.include_router(guardrails.router, prefix="/projects", tags=["Guardrails"])
api_router.include_router(alerts.router, prefix="/projects", tags=["Alerts"])
