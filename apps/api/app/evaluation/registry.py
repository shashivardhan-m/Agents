"""Evaluator registry: name -> callable, with catalog metadata."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.evaluation.core import EvalInput, EvalOutcome
from app.evaluation.grounding import evaluate_faithfulness, evaluate_grounding, evaluate_nli
from app.evaluation.llm_judge import register_llm_judge_evaluators
from app.evaluation.rag import (
    evaluate_answer_correctness,
    evaluate_answer_correctness_semantic,
    evaluate_answer_relevance,
    evaluate_answer_relevance_semantic,
    evaluate_abstention_quality,
    evaluate_citation_completeness,
    evaluate_citation_correctness,
    evaluate_context_precision,
    evaluate_context_precision_semantic,
    evaluate_context_recall,
    evaluate_context_recall_semantic,
    evaluate_retrieval_metrics,
)
from app.evaluation.task import (
    evaluate_agent_steps,
    evaluate_exact_match,
    evaluate_execution_budget,
    evaluate_loop_detection,
    evaluate_multi_step_task,
    evaluate_retry_efficiency,
    evaluate_structured_output,
    evaluate_task_completion,
    evaluate_tool_arguments,
    evaluate_tool_call,
    evaluate_tool_execution_success,
    evaluate_tool_selection,
    evaluate_tool_sequence,
    register_agent_evaluators,
)

EvaluatorFn = Callable[[EvalInput, dict[str, Any] | None], EvalOutcome]


@dataclass(frozen=True)
class EvaluatorSpec:
    name: str
    description: str
    requires: tuple[str, ...]
    category: str


class EvaluatorRegistry:
    def __init__(self) -> None:
        self._fns: dict[str, EvaluatorFn] = {}
        self._specs: dict[str, EvaluatorSpec] = {}

    def register(self, spec: EvaluatorSpec, fn: EvaluatorFn) -> None:
        self._fns[spec.name] = fn
        self._specs[spec.name] = spec

    def get(self, name: str) -> EvaluatorFn:
        fn = self._fns.get(name)
        if fn is None:
            raise ValueError(f"Unknown evaluator '{name}'. Available: {sorted(self._fns)}")
        return fn

    def names(self) -> list[str]:
        return sorted(self._fns)

    def catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "name": s.name,
                "description": s.description,
                "requires": list(s.requires),
                "category": s.category,
            }
            for s in (self._specs[n] for n in self.names())
        ]

    def run(self, name: str, inp: EvalInput, config: dict[str, Any] | None = None) -> EvalOutcome:
        return self.get(name)(inp, config)

    def run_many(
        self, names: list[str], inp: EvalInput, config: dict[str, Any] | None = None
    ) -> list[EvalOutcome]:
        return [self.run(n, inp, config) for n in names]


registry = EvaluatorRegistry()
registry.register(
    EvaluatorSpec(
        "grounding",
        "Claim-level grounding: every claim is NLI-checked against evidence/context; "
        "score = supported fraction.",
        ("output", "context"),
        "grounding",
    ),
    evaluate_grounding,
)
registry.register(
    EvaluatorSpec(
        "nli",
        "Per-claim NLI classification (entailment/neutral/contradiction) "
        "against evidence; score = entailed fraction.",
        ("output", "context"),
        "grounding",
    ),
    evaluate_nli,
)
registry.register(
    EvaluatorSpec(
        "faithfulness",
        "Faithfulness to retrieved context; contradictions penalized double vs unsupported claims.",
        ("output", "context"),
        "rag",
    ),
    evaluate_faithfulness,
)
registry.register(
    EvaluatorSpec(
        "context_precision",
        "Fraction of retrieved contexts relevant to the question/expected answer (lexical).",
        ("contexts", "input"),
        "rag",
    ),
    evaluate_context_precision,
)
registry.register(
    EvaluatorSpec(
        "context_recall",
        "Coverage of reference-answer content tokens by retrieved contexts (lexical).",
        ("contexts", "expected_output"),
        "rag",
    ),
    evaluate_context_recall,
)
registry.register(
    EvaluatorSpec(
        "answer_relevance",
        "Relevance of the answer to the input question (lexical).",
        ("input", "output"),
        "rag",
    ),
    evaluate_answer_relevance,
)
registry.register(
    EvaluatorSpec(
        "context_precision_semantic",
        "Fraction of retrieved contexts relevant to the question/expected answer (semantic embeddings).",
        ("contexts", "input"),
        "rag",
    ),
    evaluate_context_precision_semantic,
)
registry.register(
    EvaluatorSpec(
        "context_recall_semantic",
        "Coverage of reference-answer by retrieved contexts (semantic embeddings).",
        ("contexts", "expected_output"),
        "rag",
    ),
    evaluate_context_recall_semantic,
)
registry.register(
    EvaluatorSpec(
        "answer_relevance_semantic",
        "Relevance of the answer to the input question (semantic embeddings).",
        ("input", "output"),
        "rag",
    ),
    evaluate_answer_relevance_semantic,
)
registry.register(
    EvaluatorSpec(
        "answer_correctness",
        "Correctness of the answer against expected output (lexical).",
        ("output", "expected_output"),
        "rag",
    ),
    evaluate_answer_correctness,
)
registry.register(
    EvaluatorSpec(
        "answer_correctness_semantic",
        "Correctness of the answer against expected output (semantic embeddings).",
        ("output", "expected_output"),
        "rag",
    ),
    evaluate_answer_correctness_semantic,
)
registry.register(
    EvaluatorSpec(
        "retrieval_metrics",
        "Retrieval metrics: Recall@K, Precision@K, MRR, nDCG@K, Hit Rate@K.",
        ("contexts", "expected_output"),
        "rag",
    ),
    evaluate_retrieval_metrics,
)
registry.register(
    EvaluatorSpec(
        "citation_correctness",
        "Correctness of citations in answer against retrieved contexts.",
        ("output", "contexts"),
        "rag",
    ),
    evaluate_citation_correctness,
)
registry.register(
    EvaluatorSpec(
        "citation_completeness",
        "Completeness of citations: whether all claims are cited.",
        ("output", "contexts"),
        "rag",
    ),
    evaluate_citation_completeness,
)
registry.register(
    EvaluatorSpec(
        "abstention_quality",
        "Quality of abstention when model is uncertain or lacks information.",
        ("output", "context"),
        "rag",
    ),
    evaluate_abstention_quality,
)
registry.register(
    EvaluatorSpec(
        "task_completion",
        "Task completion from expected output, required substrings and required tool calls.",
        ("output", "expected_output/criteria"),
        "task",
    ),
    evaluate_task_completion,
)
registry.register(
    EvaluatorSpec(
        "exact_match",
        "Normalized exact match against expected output (with token F1 reported).",
        ("output", "expected_output"),
        "task",
    ),
    evaluate_exact_match,
)
registry.register(
    EvaluatorSpec(
        "tool_call",
        "Tool-call precision/recall/F1 against expected tool calls.",
        ("tool_calls",),
        "task",
    ),
    evaluate_tool_call,
)

# Register LLM judge evaluators (requires API keys at runtime)
register_llm_judge_evaluators(registry)

# Register agent evaluators
register_agent_evaluators(registry)

ALL_EVALUATORS = registry.names()
