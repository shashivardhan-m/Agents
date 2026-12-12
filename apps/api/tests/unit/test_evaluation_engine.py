"""Unit tests for the Phase 2 AI evaluation engine (pure, no DB)."""

from __future__ import annotations

import pytest

from app.evaluation import (
    EvalInput,
    LexicalNLIEngine,
    aggregate_outcomes,
    compare_aggregates,
    extract_claims,
    registry,
)


@pytest.fixture(scope="module")
def nli():
    return LexicalNLIEngine()


def test_claim_extraction_splits_sentences_and_bullets():
    claims = extract_claims(
        "Paris is the capital of France. It has the Eiffel Tower!\n- France is in Europe"
    )
    assert claims == [
        "Paris is the capital of France.",
        "It has the Eiffel Tower!",
        "France is in Europe",
    ]


def test_registry_catalog_is_complete():
    names = registry.names()
    for expected in (
        "grounding",
        "nli",
        "faithfulness",
        "context_precision",
        "context_recall",
        "answer_relevance",
        "task_completion",
        "exact_match",
        "tool_call",
    ):
        assert expected in names
    with pytest.raises(ValueError, match="Unknown evaluator"):
        registry.get("not-a-real-evaluator")


def test_nli_entailment(nli):
    r = nli.infer("Paris is the capital of France.", "The capital of France is Paris.")
    assert r.label == "entailment"
    assert r.entailment > 0.5


def test_nli_contradiction_by_negation(nli):
    r = nli.infer("France is a country in Europe.", "France is not a country in Europe.")
    assert r.label == "contradiction"
    assert r.features["negation_mismatch"] is True


def test_nli_contradiction_by_number(nli):
    r = nli.infer(
        "The population of France is 68 million.",
        "The population of France is 500 million.",
    )
    assert r.label == "contradiction"
    assert r.features["numeric_mismatch"] is True


def test_nli_neutral_for_unrelated_premise(nli):
    r = nli.infer("The sky is blue on a clear day.", "The capital of France is Paris.")
    assert r.label == "neutral"


def test_nli_entity_substitution_is_not_entailment(nli):
    r = nli.infer("Paris is the capital of France.", "The capital of France is London.")
    assert r.label != "entailment"
    assert "london" in r.features["missing_entities"]


def _good_input() -> EvalInput:
    return EvalInput(
        input_text="What is the capital of France?",
        output_text="The capital of France is Paris. France is a country in Europe.",
        expected_output="The capital of France is Paris.",
        context_text="Paris is the capital of France. France is a country in Europe.",
        contexts=["Paris is the capital of France."],
    )


def test_grounding_supported_claims():
    out = registry.run("grounding", _good_input())
    assert out.score == 1.0
    assert out.passed is True
    assert [c.support_status for c in out.claims] == ["supported", "supported"]


def test_grounding_detects_hallucinated_claim():
    inp = _good_input()
    inp.output_text = "The capital of France is Paris. The capital of France is London."
    out = registry.run("grounding", inp)
    assert out.score == 0.5
    assert out.passed is False
    statuses = [c.support_status for c in out.claims]
    assert statuses[0] == "supported"
    assert statuses[1] in {"unsupported", "contradicted"}


def test_grounding_contradicted_claim_fails_even_at_threshold():
    inp = _good_input()
    inp.output_text = (
        "France is not a country in Europe. Paris is the capital of France. France is in Europe."
    )
    out = registry.run("grounding", inp, {"grounding": {"pass_threshold": 0.5}})
    assert any(c.support_status == "contradicted" for c in out.claims)
    assert out.passed is False


def test_faithfulness_penalizes_contradiction():
    inp = _good_input()
    inp.output_text = "Paris is the capital of France. France is not a country in Europe."
    out = registry.run("faithfulness", inp)
    assert out.score is not None and out.score < 0.75
    assert out.passed is False


def test_rag_context_precision_and_recall():
    inp = _good_input()
    inp.context_text = None
    inp.contexts = [
        "Paris is the capital of France.",
        "Bananas grow in tropical climates on plantations.",
    ]
    precision = registry.run("context_precision", inp)
    assert precision.score == 0.5
    inp = _good_input()
    inp.context_text = None
    inp.contexts = ["Paris is the capital of France."]
    recall = registry.run("context_recall", inp)
    assert recall.score == 1.0


def test_answer_relevance_and_exact_match():
    relevance = registry.run("answer_relevance", _good_input())
    assert relevance.score is not None and relevance.score > 0
    inp = _good_input()
    inp.output_text = inp.expected_output
    exact = registry.run("exact_match", inp)
    assert exact.score == 1.0 and exact.passed is True
    inp = _good_input()
    inp.output_text = "London is the capital of France."
    assert registry.run("exact_match", inp).score == 0.0


def test_task_completion_with_criteria_and_tools():
    inp = EvalInput(
        output_text="Done: booked flight AF123 to Paris.",
        expected_output="Booked flight AF123",
        metadata={
            "completion_criteria": {
                "contains": ["booked", "paris"],
                "must_call_tools": ["search_flights", "book_flight"],
            },
            "tool_calls": [{"name": "search_flights"}, {"name": "book_flight"}],
        },
    )
    out = registry.run("task_completion", inp)
    assert out.passed is True
    inp.metadata["tool_calls"] = [{"name": "search_flights"}]
    assert registry.run("task_completion", inp).passed is False


def test_tool_call_f1():
    inp = EvalInput(
        metadata={
            "completion_criteria": {"expected_tools": ["a", "b", "c"]},
            "tool_calls": [{"name": "a"}, {"name": "b"}],
        }
    )
    out = registry.run("tool_call", inp)
    assert out.score == pytest.approx(0.8)
    assert out.metrics["recall"] == pytest.approx(2 / 3, abs=1e-5)


def test_aggregate_and_regression_comparison():
    outcomes_good = registry.run_many(["grounding", "exact_match"], _good_input())
    agg_good = aggregate_outcomes(outcomes_good)
    assert agg_good["overall"]["grounding_rate"] == 1.0

    bad = _good_input()
    bad.output_text = "The capital of France is London. France is not in Europe."
    agg_bad = aggregate_outcomes(registry.run_many(["grounding", "exact_match"], bad))
    result = compare_aggregates(agg_good, agg_bad, {"max_score_drop": 0.05})
    assert result["verdict"] == "regression"
    assert result["regressions"]
    same = compare_aggregates(agg_good, agg_good)
    assert same["verdict"] == "pass"


def test_empty_output_fails_grounding():
    out = registry.run("grounding", EvalInput(output_text="", context_text="Some evidence here."))
    assert out.passed is False
    assert out.score is None
