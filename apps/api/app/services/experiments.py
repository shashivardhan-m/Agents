"""Experiment and regression-testing service."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.evaluation import (
    ExperimentVariantResult,
    compare_aggregates,
    compare_experiment_variants,
)
from app.models import (
    EvalResult,
    EvalRun,
    Experiment,
    ExperimentRun,
    RegressionComparison,
)
from app.services.evaluation import EvaluationService


class ExperimentService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_experiment(
        self,
        *,
        org_id: str,
        project_id: str,
        created_by: str | None,
        name: str,
        description: str | None,
        experiment_type: str,
        prompt_version_id: str | None,
        dataset_version_id: str | None,
        baseline_experiment_run_id: str | None,
        config: dict[str, Any] | None,
    ) -> Experiment:
        exp = Experiment(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            name=name,
            description=description,
            experiment_type=experiment_type,
            prompt_version_id=prompt_version_id,
            dataset_version_id=dataset_version_id,
            baseline_experiment_run_id=baseline_experiment_run_id,
            config=config or {},
            status="draft",
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(exp)
        await self.db.flush()
        return exp

    async def get_experiment(self, project_id: str, experiment_id: str) -> Experiment:
        exp = (
            await self.db.execute(
                select(Experiment).where(
                    Experiment.id == experiment_id, Experiment.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if exp is None:
            raise NotFoundError("Experiment not found")
        return exp

    async def list_experiments(self, project_id: str) -> list[Experiment]:
        rows = (
            (
                await self.db.execute(
                    select(Experiment)
                    .where(Experiment.project_id == str(project_id))
                    .order_by(Experiment.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def get_experiment_run(self, project_id: str, run_id: str) -> ExperimentRun:
        run = (
            await self.db.execute(
                select(ExperimentRun)
                .join(Experiment, ExperimentRun.experiment_id == Experiment.id)
                .where(ExperimentRun.id == run_id, Experiment.project_id == str(project_id))
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFoundError("Experiment run not found")
        return run

    async def list_experiment_runs(
        self, project_id: str, experiment_id: str
    ) -> list[ExperimentRun]:
        await self.get_experiment(project_id, experiment_id)
        rows = (
            (
                await self.db.execute(
                    select(ExperimentRun)
                    .where(ExperimentRun.experiment_id == experiment_id)
                    .order_by(ExperimentRun.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def create_experiment_run(
        self,
        *,
        experiment: Experiment,
        created_by: str | None,
        variant_name: str,
        model: str | None,
        prompt_version_id: str | None,
        dataset_version_id: str | None,
        evaluator_types: list[str],
        config: dict[str, Any] | None,
        baseline_experiment_run_id: str | None = None,
        execution_mode: str = "queued",
    ) -> tuple[ExperimentRun, EvalRun]:
        """Create an experiment run plus its linked EvalRun (queued or inline)."""
        eval_svc = EvaluationService(self.db)
        eval_run = await eval_svc.create_eval_run(
            org_id=experiment.org_id,
            project_id=experiment.project_id,
            created_by=created_by,
            name=f"{experiment.name} :: {variant_name}",
            dataset_version_id=dataset_version_id or experiment.dataset_version_id,
            trace_id=None,
            evaluator_types=evaluator_types,
            config=config,
            experiment_id=experiment.id,
            execution_mode=execution_mode,
        )
        exp_run = ExperimentRun(
            id=str(uuid.uuid4()),
            experiment_id=experiment.id,
            project_id=experiment.project_id,
            eval_run_id=eval_run.id,
            dataset_version_id=dataset_version_id or experiment.dataset_version_id,
            variant_name=variant_name,
            model=model,
            prompt_version_id=prompt_version_id or experiment.prompt_version_id,
            status=eval_run.status,
            metrics=eval_run.aggregate_metrics,
            created_by=str(created_by) if created_by else None,
            completed_at=eval_run.completed_at,
        )
        self.db.add(exp_run)
        await self.db.flush()

        baseline_id = baseline_experiment_run_id or experiment.baseline_experiment_run_id
        if execution_mode == "inline" and baseline_id and eval_run.status == "succeeded":
            baseline_run = await self.get_experiment_run(experiment.project_id, baseline_id)
            if baseline_run.eval_run_id:
                await self.compare_runs(
                    project_id=str(experiment.project_id),
                    org_id=str(experiment.org_id),
                    created_by=created_by,
                    baseline_eval_run_id=str(baseline_run.eval_run_id),
                    candidate_eval_run_id=str(eval_run.id),
                    baseline_experiment_run_id=str(baseline_run.id),
                    candidate_experiment_run_id=str(exp_run.id),
                    thresholds=(config or {}).get("regression_thresholds") if config else None,
                )
                meta = await self.get_experiment_run(experiment.project_id, str(exp_run.id))
                exp_run.comparison = meta.comparison
        return exp_run, eval_run

    async def _get_eval_run(self, project_id: str, eval_run_id: str) -> EvalRun:
        run = (
            await self.db.execute(
                select(EvalRun).where(
                    EvalRun.id == eval_run_id, EvalRun.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if run is None:
            raise NotFoundError("Evaluation run not found")
        return run

    async def _get_eval_results_for_run(
        self, project_id: str, eval_run_id: str
    ) -> list[EvalResult]:
        """Get all EvalResults for a run with related data."""
        rows = (
            (
                await self.db.execute(
                    select(EvalResult)
                    .where(
                        EvalResult.eval_run_id == eval_run_id,
                        EvalResult.project_id == str(project_id),
                    )
                    .order_by(EvalResult.created_at)
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def _build_per_item_results(
        self, project_id: str, eval_run_id: str
    ) -> list[dict[str, Any]]:
        """Build per-dataset-item results structure for paired comparison."""
        results = await self._get_eval_results_for_run(project_id, eval_run_id)

        # Group by dataset_item_id
        by_item: dict[str, list[EvalResult]] = {}
        for r in results:
            key = r.dataset_item_id or f"trace_{r.trace_id}" or f"item_{r.id}"
            by_item.setdefault(key, []).append(r)

        per_item = []
        for item_id, item_results in by_item.items():
            evaluator_results = []
            for r in item_results:
                evaluator_results.append(
                    {
                        "evaluator_type": r.evaluator_type,
                        "score": r.score,
                        "passed": r.passed,
                        "verdict": r.verdict,
                        "rationale": r.rationale,
                        "evidence": r.evidence,
                        "metrics": r.metrics,
                        "dataset_item_id": r.dataset_item_id,
                        "trace_id": r.trace_id,
                        "output_text": r.evidence.get("output_text") if r.evidence else None,
                    }
                )
            per_item.append(
                {
                    "dataset_item_id": item_id,
                    "evaluator_results": evaluator_results,
                }
            )
        return per_item

    @staticmethod
    def compute_comparison(
        baseline_agg: dict[str, Any] | None,
        candidate_agg: dict[str, Any] | None,
        thresholds: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return compare_aggregates(baseline_agg, candidate_agg, thresholds)

    async def compare_runs(
        self,
        *,
        project_id: str,
        org_id: str,
        created_by: str | None,
        baseline_eval_run_id: str,
        candidate_eval_run_id: str,
        baseline_experiment_run_id: str | None = None,
        candidate_experiment_run_id: str | None = None,
        thresholds: dict[str, Any] | None = None,
    ) -> RegressionComparison:
        baseline = await self._get_eval_run(project_id, baseline_eval_run_id)
        candidate = await self._get_eval_run(project_id, candidate_eval_run_id)
        result = compare_aggregates(
            {"evaluators": baseline.aggregate_metrics or {}},
            {"evaluators": candidate.aggregate_metrics or {}},
            thresholds,
        )
        comp = RegressionComparison(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            baseline_eval_run_id=baseline_eval_run_id,
            candidate_eval_run_id=candidate_eval_run_id,
            baseline_experiment_run_id=baseline_experiment_run_id,
            candidate_experiment_run_id=candidate_experiment_run_id,
            verdict=result["verdict"],
            delta_metrics=result["delta_metrics"],
            regressions=result["regressions"],
            improvements=result["improvements"],
            thresholds=result["thresholds"],
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(comp)
        await self.db.flush()
        if candidate_experiment_run_id:
            cand = await self.get_experiment_run(project_id, candidate_experiment_run_id)
            cand.comparison = {
                "verdict": result["verdict"],
                "delta_metrics": result["delta_metrics"],
                "regressions": result["regressions"],
                "improvements": result["improvements"],
                "comparison_id": comp.id,
            }
            cand.completed_at = cand.completed_at or datetime.now(UTC)
            await self.db.flush()
        return comp

    async def list_regressions(self, project_id: str) -> list[RegressionComparison]:
        rows = (
            (
                await self.db.execute(
                    select(RegressionComparison)
                    .where(RegressionComparison.project_id == str(project_id))
                    .order_by(RegressionComparison.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def run_experiment(
        self,
        *,
        project_id: str,
        org_id: str,
        created_by: str | None,
        experiment_id: str,
        variant_configs: list[dict[str, Any]],
        execution_mode: str = "queued",
        baseline_variant_name: str | None = None,
        thresholds: dict[str, Any] | None = None,
        confidence_level: float = 0.95,
    ) -> dict[str, Any]:
        """
        Run an experiment with multiple variants.

        Args:
            project_id: Project ID
            org_id: Organization ID
            created_by: User ID
            experiment_id: Experiment ID
            variant_configs: List of variant configs, each with:
                - variant_name: Name of the variant
                - model: Model name
                - prompt_version_id: Prompt version ID
                - evaluator_types: List of evaluators
                - config: Additional config
            execution_mode: "queued" or "inline"
            baseline_variant_name: Which variant is baseline (defaults to first)
            thresholds: Regression thresholds
            confidence_level: Confidence level for CI

        Returns:
            Dict with experiment run IDs, aggregate comparisons, and paired comparisons
        """
        experiment = await self.get_experiment(project_id, experiment_id)

        if not variant_configs:
            raise NotFoundError("No variant configurations provided")

        if baseline_variant_name is None:
            baseline_variant_name = variant_configs[0].get("variant_name", "baseline")

        # Create experiment runs for all variants
        experiment_runs = []
        eval_runs = []

        for vcfg in variant_configs:
            exp_run, eval_run = await self.create_experiment_run(
                experiment=experiment,
                created_by=created_by,
                variant_name=vcfg["variant_name"],
                model=vcfg.get("model"),
                prompt_version_id=vcfg.get("prompt_version_id"),
                dataset_version_id=vcfg.get("dataset_version_id") or experiment.dataset_version_id,
                evaluator_types=vcfg.get("evaluator_types", ["grounding", "task_completion"]),
                config=vcfg.get("config"),
                baseline_experiment_run_id=None,  # We'll compare after all runs complete
                execution_mode=execution_mode,
            )
            experiment_runs.append(exp_run)
            eval_runs.append(eval_run)

        # If inline mode, wait for all to complete and then compare
        if execution_mode == "inline":
            # Build variant results for comparison
            variants_results = []
            for exp_run, eval_run in zip(experiment_runs, eval_runs, strict=True):
                per_item = await self._build_per_item_results(project_id, eval_run.id)
                variants_results.append(
                    ExperimentVariantResult(
                        variant_name=exp_run.variant_name,
                        model=exp_run.model,
                        prompt_version_id=exp_run.prompt_version_id,
                        eval_run_id=eval_run.id,
                        aggregate_metrics=eval_run.aggregate_metrics,
                        per_item_results=per_item,
                    )
                )

            # Compare all variants against baseline
            comparison_result = compare_experiment_variants(
                variants_results,
                baseline_variant_name,
                thresholds,
                confidence_level,
            )

            # Persist comparisons to experiment runs
            for variant_result in variants_results:
                if variant_result.variant_name != baseline_variant_name:
                    comp_data = comparison_result.get("comparisons", {}).get(
                        variant_result.variant_name, {}
                    )
                    if "aggregate_comparison" in comp_data:
                        exp_run = next(
                            r
                            for r in experiment_runs
                            if r.variant_name == variant_result.variant_name
                        )
                        exp_run.comparison = {
                            "verdict": comp_data["aggregate_comparison"].get("verdict"),
                            "delta_metrics": comp_data["aggregate_comparison"].get("delta_metrics"),
                            "regressions": comp_data["aggregate_comparison"].get("regressions"),
                            "improvements": comp_data["aggregate_comparison"].get("improvements"),
                            "paired_comparisons": comp_data.get("paired_comparisons"),
                            "baseline_variant": baseline_variant_name,
                        }
                        exp_run.completed_at = datetime.now(UTC)
                        await self.db.flush()

            return {
                "experiment_id": experiment_id,
                "baseline_variant": baseline_variant_name,
                "variant_runs": [
                    {
                        "variant_name": r.variant_name,
                        "experiment_run_id": r.id,
                        "eval_run_id": r.eval_run_id,
                        "status": r.status,
                        "metrics": r.metrics,
                        "comparison": r.comparison,
                    }
                    for r in experiment_runs
                ],
                "comparison": comparison_result,
            }

        # Queued mode - return run IDs for polling
        return {
            "experiment_id": experiment_id,
            "baseline_variant": baseline_variant_name,
            "variant_runs": [
                {
                    "variant_name": r.variant_name,
                    "experiment_run_id": r.id,
                    "eval_run_id": r.eval_run_id,
                    "status": r.status,
                }
                for r in experiment_runs
            ],
            "message": "Experiment runs queued. Poll for results.",
        }

    async def get_experiment_comparison(
        self,
        project_id: str,
        experiment_id: str,
        thresholds: dict[str, Any] | None = None,
        confidence_level: float = 0.95,
    ) -> dict[str, Any]:
        """Get comparison results for all completed runs of an experiment."""
        experiment = await self.get_experiment(project_id, experiment_id)
        runs = await self.list_experiment_runs(project_id, experiment_id)

        # Filter to completed runs with metrics
        completed_runs = [r for r in runs if r.status == "succeeded" and r.metrics]
        if len(completed_runs) < 2:
            return {"error": "Need at least 2 completed variant runs for comparison"}

        # Build variant results
        variants_results = []
        for run in completed_runs:
            if run.eval_run_id:
                per_item = await self._build_per_item_results(project_id, run.eval_run_id)
                variants_results.append(
                    ExperimentVariantResult(
                        variant_name=run.variant_name,
                        model=run.model,
                        prompt_version_id=run.prompt_version_id,
                        eval_run_id=run.eval_run_id,
                        aggregate_metrics=run.metrics,
                        per_item_results=per_item,
                    )
                )

        if not variants_results:
            return {"error": "No variants with eval results found"}

        baseline_name = experiment.baseline_experiment_run_id
        if baseline_name:
            # Find the variant name for baseline
            baseline_run = next((r for r in runs if r.id == baseline_name), None)
            baseline_variant = (
                baseline_run.variant_name if baseline_run else variants_results[0].variant_name
            )
        else:
            baseline_variant = variants_results[0].variant_name

        return compare_experiment_variants(
            variants_results,
            baseline_variant,
            thresholds,
            confidence_level,
        )
