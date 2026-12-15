"""NLI (Natural Language Inference) engines.

Provides multiple backend implementations for entailment/neutral/contradiction
classification:
- LexicalNLIEngine: deterministic heuristic baseline (no dependencies)
- NeuralNLIEngine: neural classifier using Hugging Face transformers (optional)
- LLMJudgeNLIEngine: LLM-as-a-judge backend (planned)

All backends implement the NLIEngine protocol for interchangeable use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from app.evaluation.text import (
    content_tokens,
    entities_in,
    numbers_in,
    stem,
    token_overlap,
    tokenize,
)

NEGATION_WORDS = frozenset(
    {
        "not",
        "no",
        "never",
        "without",
        "cannot",
        "can't",
        "cant",
        "don't",
        "dont",
        "doesn't",
        "doesnt",
        "didn't",
        "isn't",
        "isnt",
        "aren't",
        "wasn't",
        "weren't",
        "won't",
        "wont",
        "none",
        "neither",
        "nor",
        "isn",
        "doesn",
        "don",
    }
)
ANTONYM_PAIRS = [
    ("increase", "decrease"),
    ("increased", "decreased"),
    ("increases", "decreases"),
    ("rise", "fall"),
    ("rising", "falling"),
    ("rose", "fell"),
    ("more", "less"),
    ("above", "below"),
    ("before", "after"),
    ("earlier", "later"),
    ("higher", "lower"),
    ("greater", "smaller"),
    ("positive", "negative"),
    ("true", "false"),
    ("supported", "unsupported"),
    ("pass", "fail"),
    ("passed", "failed"),
    ("approve", "reject"),
    ("approved", "rejected"),
    ("allow", "deny"),
    ("allowed", "denied"),
    ("open", "closed"),
    ("start", "end"),
    ("started", "ended"),
    ("up", "down"),
    ("on", "off"),
]


def _antonym_conflict(hyp_stems: set[str], prem_stems: set[str]) -> list[str]:
    hits: list[str] = []
    for a, b in ANTONYM_PAIRS:
        sa, sb = stem(a), stem(b)
        if sa in hyp_stems and sb in prem_stems and sa not in prem_stems:
            hits.append(f"{a}/{b}")
        elif sb in hyp_stems and sa in prem_stems and sb not in prem_stems:
            hits.append(f"{b}/{a}")
    return hits


@dataclass
class NLIResult:
    label: str  # entailment | neutral | contradiction
    scores: dict[str, float]  # probabilities summing to ~1
    premise: str = ""
    hypothesis: str = ""
    overlap_f1: float = 0.0
    features: dict = field(default_factory=dict)

    @property
    def entailment(self) -> float:
        return self.scores.get("entailment", 0.0)

    @property
    def contradiction(self) -> float:
        return self.scores.get("contradiction", 0.0)


class NLIEngine(Protocol):
    def infer(self, premise: str, hypothesis: str) -> NLIResult: ...


class LexicalNLIEngine:
    """Overlap + contradiction-signal NLI. Deterministic, no external model."""

    name = "lexical-nli-v1"

    def infer(self, premise: str, hypothesis: str) -> NLIResult:
        prem = premise or ""
        hyp = hypothesis or ""
        if not hyp.strip():
            return NLIResult(
                "neutral",
                {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0},
                prem,
                hyp,
                0.0,
                {"reason": "empty_hypothesis"},
            )
        if not prem.strip():
            return NLIResult(
                "neutral",
                {"entailment": 0.0, "neutral": 1.0, "contradiction": 0.0},
                prem,
                hyp,
                0.0,
                {"reason": "empty_premise"},
            )

        overlap = token_overlap(prem, hyp)
        f1 = overlap.f1
        hyp_stems = content_tokens(hyp)
        prem_stems = content_tokens(prem)
        hyp_toks = set(tokenize(hyp))
        prem_toks = set(tokenize(prem))

        hyp_neg = bool(hyp_toks & NEGATION_WORDS) or bool(re.search(r"n't\b", hyp.lower()))
        prem_neg = bool(prem_toks & NEGATION_WORDS) or bool(re.search(r"n't\b", prem.lower()))
        negation_mismatch = hyp_neg != prem_neg

        hyp_nums, prem_nums = numbers_in(hyp), numbers_in(prem)
        numeric_mismatch = bool(hyp_nums and prem_nums and hyp_nums.isdisjoint(prem_nums))
        numeric_missing = bool(hyp_nums and not prem_nums)

        antonyms = _antonym_conflict(hyp_stems, prem_stems)

        hyp_entities = entities_in(hyp)
        prem_entities = entities_in(prem)
        missing_entities = sorted(
            e for e in hyp_entities if e not in prem_entities and e not in prem.lower()
        )

        entail_raw = f1
        # Full-information claims (all content tokens + numbers present) entail strongly.
        if hyp_stems and hyp_stems <= prem_stems and not numeric_mismatch and not negation_mismatch:
            entail_raw = max(entail_raw, 0.92)
        if hyp.lower().strip(" .!?") in prem.lower() and len(hyp) > 8:
            entail_raw = max(entail_raw, 0.97)
        # A claim naming an entity absent from the premise is not entailed by it,
        # even at high token overlap ("capital of France is London" vs "...Paris").
        entity_substitution = False
        if missing_entities:
            shared_frac = (len(hyp_stems & prem_stems) / len(hyp_stems)) if hyp_stems else 0.0
            if shared_frac < 0.9:
                entail_raw = min(entail_raw, 0.42)
                # Same-shape claim with a different named entity in the same slot
                # reads as a contradiction when other content aligns closely.
                if f1 >= 0.55 and prem_entities:
                    entity_substitution = True

        contra_raw = 0.0
        if entity_substitution:
            contra_raw += 0.4
        if negation_mismatch and f1 >= 0.3:
            contra_raw += 0.35 + 0.45 * f1
        if numeric_mismatch and f1 >= 0.25:
            contra_raw += 0.62
        # Strong contradiction signals cap entailment regardless of overlap.
        if (negation_mismatch and f1 >= 0.3) or (numeric_mismatch and f1 >= 0.25):
            entail_raw = min(entail_raw, 0.35)
        if antonyms and f1 >= 0.3:
            contra_raw += min(0.55, 0.3 + 0.15 * len(antonyms))
        if contra_raw and (negation_mismatch or numeric_mismatch or antonyms):
            # contradiction needs same-topic overlap; unrelated text is merely neutral
            if f1 < 0.2:
                contra_raw *= 0.3

        neutral_raw = max(0.05, (1.0 - f1) * 0.75)
        if missing_entities and f1 < 0.8:
            neutral_raw += 0.15
        if numeric_missing:
            neutral_raw += 0.1

        total = entail_raw + contra_raw + neutral_raw or 1.0
        scores = {
            "entailment": round(entail_raw / total, 6),
            "neutral": round(neutral_raw / total, 6),
            "contradiction": round(contra_raw / total, 6),
        }
        # Label from raw signals (more stable than normalized argmax at the edges)
        if contra_raw >= 0.45 and contra_raw >= entail_raw - 0.05 and f1 >= 0.25:
            label = "contradiction"
        elif entail_raw >= 0.5 and entail_raw > contra_raw:
            label = "entailment"
        elif scores["entailment"] >= 0.5 and scores["entailment"] > scores["contradiction"]:
            label = "entailment"
        else:
            label = "neutral"

        return NLIResult(
            label=label,
            scores=scores,
            premise=prem,
            hypothesis=hyp,
            overlap_f1=f1,
            features={
                "negation_mismatch": negation_mismatch,
                "numeric_mismatch": numeric_mismatch,
                "numeric_missing_in_premise": numeric_missing,
                "antonym_conflicts": antonyms,
                "missing_entities": missing_entities[:10],
                "precision": overlap.precision,
                "recall": overlap.recall,
            },
        )


default_nli_engine: NLIEngine = LexicalNLIEngine()


def infer_claim_against_evidences(
    claim: str, evidences: list[str], engine: NLIEngine | None = None
) -> tuple[NLIResult | None, dict[str, NLIResult]]:
    """Score a claim against every non-empty evidence chunk once and pick the strongest match.

    Uses ``engine.infer_batch`` when available and chunks fit within the engine's
    single-pass premise limit, avoiding redundant sequential forward passes.
    """
    eng = engine or default_nli_engine
    unique_ev = list(dict.fromkeys(ev for ev in evidences if ev and ev.strip()))
    if not unique_ev:
        return None, {}

    max_chars = getattr(getattr(eng, "config", None), "max_premise_chars", 1600)
    if callable(getattr(eng, "infer_batch", None)) and all(
        len(ev) <= max_chars for ev in unique_ev
    ):
        batch_results = eng.infer_batch(unique_ev, [claim] * len(unique_ev))
    else:
        batch_results = [eng.infer(ev, claim) for ev in unique_ev]

    results_by_ev: dict[str, NLIResult] = {}
    best: NLIResult | None = None
    rank = {"entailment": 3, "contradiction": 2, "neutral": 1}
    for ev, res in zip(unique_ev, batch_results, strict=True):
        results_by_ev[ev] = res
        if best is None:
            best = res
            continue
        if rank[res.label] > rank[best.label]:
            best = res
        elif res.label == best.label == "entailment" and res.entailment > best.entailment:
            best = res
        elif res.label == best.label == "contradiction" and res.contradiction > best.contradiction:
            best = res
    return best, results_by_ev


def best_nli_for_claim(
    claim: str, evidences: list[str], engine: NLIEngine | None = None
) -> NLIResult | None:
    """Score a claim against every evidence chunk; return the strongest result.

    Entailment wins first, then contradiction (a contradicting chunk is
    important even if another chunk is neutral), then neutral.
    """
    best, _ = infer_claim_against_evidences(claim, evidences, engine=engine)
    return best


# Backend selection
def get_nli_engine(backend: str = "lexical") -> NLIEngine:
    """Get an NLI engine by backend name.

    Args:
        backend: One of "lexical", "neural", "llm_judge"

    Returns:
        NLIEngine instance

    Raises:
        ValueError: If backend is unknown
        RuntimeError: If neural backend requested but dependencies missing
    """
    if backend == "lexical":
        return default_nli_engine
    elif backend == "neural":
        try:
            from app.evaluation.neural_nli import get_neural_nli_engine

            return get_neural_nli_engine()
        except ImportError as e:
            raise RuntimeError(
                "Neural NLI backend requires optional dependencies. "
                "Install with: pip install 'agent-reliability-platform-api[neural]'"
            ) from e
    elif backend == "llm_judge":
        raise NotImplementedError("LLM judge backend not yet implemented")
    else:
        raise ValueError(f"Unknown NLI backend: {backend}. Available: lexical, neural, llm_judge")


# Re-export neural components for convenience
try:
    from app.evaluation.neural_nli import DEFAULT_MODEL_ID as DEFAULT_MODEL_ID
    from app.evaluation.neural_nli import DEFAULT_REVISION as DEFAULT_REVISION
    from app.evaluation.neural_nli import ModelInfo as ModelInfo
    from app.evaluation.neural_nli import NeuralNLIConfig as NeuralNLIConfig
    from app.evaluation.neural_nli import NeuralNLIEngine as NeuralNLIEngine
    from app.evaluation.neural_nli import clear_neural_nli_cache as clear_neural_nli_cache
    from app.evaluation.neural_nli import get_neural_nli_engine as get_neural_nli_engine

    _NEURAL_AVAILABLE = True
except ImportError:
    _NEURAL_AVAILABLE = False
    NeuralNLIConfig = None  # type: ignore
    NeuralNLIEngine = None  # type: ignore
    ModelInfo = None  # type: ignore

__all__ = [
    "NLIResult",
    "NLIEngine",
    "LexicalNLIEngine",
    "default_nli_engine",
    "best_nli_for_claim",
    "get_nli_engine",
    "NEGATION_WORDS",
    "ANTONYM_PAIRS",
]
if _NEURAL_AVAILABLE:
    __all__.extend(
        [
            "NeuralNLIConfig",
            "NeuralNLIEngine",
            "ModelInfo",
            "get_neural_nli_engine",
            "clear_neural_nli_cache",
            "DEFAULT_MODEL_ID",
            "DEFAULT_REVISION",
        ]
    )
