"""Analytics endpoints for project metrics and telemetry insights."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_project_read_access
from app.core.rate_limiter import check_rate_limit
from app.models import Project
from app.schemas import TraceMetricsResponse
from app.services.analysis import AnalysisService

router = APIRouter()


@router.get("/", response_model=TraceMetricsResponse)
@router.get("", response_model=TraceMetricsResponse, include_in_schema=False)
async def get_project_metrics(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    provenance: str | None = Query(default=None),
):
    """Get aggregated analytics metrics for an explicitly authorized project."""
    await check_rate_limit(request, response, "analytics")
    analysis_service = AnalysisService(db)
    return await analysis_service.get_project_metrics(
        uuid.UUID(str(project.id)),
        start_date=start_date,
        end_date=end_date,
        provenance=provenance,
    )


@router.get("/volume", response_model=dict)
async def get_project_volume(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    days: int = Query(default=30, ge=1, le=365),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    bucket: str | None = Query(default=None, pattern="^(hour|day)$"),
    provenance: str | None = Query(default=None),
):
    """Get trace volume series for an explicitly authorized project."""
    await check_rate_limit(request, response, "analytics")
    analysis_service = AnalysisService(db)
    return await analysis_service.get_trace_volume_over_time(
        uuid.UUID(str(project.id)),
        days=days,
        start_date=start_date,
        end_date=end_date,
        bucket=bucket,
        provenance=provenance,
    )
