"""AI evaluation engine: claim grounding, NLI, RAG metrics, task evaluation."""

from app.evaluation.core import (
    ClaimOutcome,
    EvalInput,
    EvalOutcome,
    ExperimentVariantResult,
    PairedComparison,
    aggregate_outcomes,
    compare_aggregates,
    compare_experiment_variants,
    compare_paired,
)
from app.services.evaluation import run_evaluators_on_inputs
from app.evaluation.grounding import (
    evaluate_faithfulness,
    evaluate_grounding,
    evaluate_nli,
)
from app.evaluation.nli import (
    LexicalNLIEngine,
    NLIResult,
    best_nli_for_claim,
    default_nli_engine,
    get_nli_engine,
)
from app.evaluation.registry import ALL_EVALUATORS, EvaluatorRegistry, registry
from app.evaluation.text import extract_claims, split_sentences

# Neural NLI components (available when optional dependencies installed)
try:
    from app.evaluation.neural_nli import (
        NeuralNLIConfig,
        NeuralNLIEngine,
        ModelInfo,
        get_neural_nli_engine,
        clear_neural_nli_cache,
        DEFAULT_MODEL_ID,
        DEFAULT_REVISION,
    )
    _NEURAL_EXPORTS = [
        "NeuralNLIConfig",
        "NeuralNLIEngine",
        "ModelInfo",
        "get_neural_nli_engine",
        "clear_neural_nli_cache",
        "DEFAULT_MODEL_ID",
        "DEFAULT_REVISION",
    ]
except ImportError:
    _NEURAL_EXPORTS = []

__all__ = [
    "ALL_EVALUATORS",
    "ClaimOutcome",
    "EvalInput",
    "EvalOutcome",
    "EvaluatorRegistry",
    "ExperimentVariantResult",
    "LexicalNLIEngine",
    "NLIResult",
    "PairedComparison",
    "aggregate_outcomes",
    "best_nli_for_claim",
    "compare_aggregates",
    "compare_experiment_variants",
    "compare_paired",
    "default_nli_engine",
    "evaluate_faithfulness",
    "evaluate_grounding",
    "evaluate_nli",
    "extract_claims",
    "get_nli_engine",
    "registry",
    "run_evaluators_on_inputs",
    "split_sentences",
] + _NEURAL_EXPORTS
