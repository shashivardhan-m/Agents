"""Unit tests for Phase 5 AI quality improvements (QA claims, FEVER, mode separation)."""

from __future__ import annotations

from app.evaluation import EvalInput, LexicalNLIEngine, evaluate_grounding, registry
from app.evaluation.grounding import evaluate_hybrid_grounding
from app.evaluation.qa_grounding import (
    build_evidence_windows,
    classify_short_answer,
    convert_qa_to_claim,
    factual_anchor_alignment,
    normalize_fever_evidence,
    normalize_fever_title,
)
from app.evaluation.text import split_sentences


def test_split_sentences_handles_zero_space_periods():
    text = "First event happened in the 19th century.First car ran in 1886.Later it grew."
    sents = split_sentences(text)
    assert len(sents) == 3
    assert sents[1].startswith("First car ran")


def test_qa_claim_conversion_categories():
    yr_init = convert_qa_to_claim("In what year was the Eiffel Tower completed?", "1889")
    assert yr_init.answer_kind == "year"
    assert yr_init.conversion_type == "initial_prep_wh"
    assert "in 1889" in yr_init.generated_claim

    yr_emb = convert_qa_to_claim("The Eiffel Tower was completed in what year?", "1889")
    assert yr_emb.conversion_type == "embedded_wh_slot"
    assert "in 1889" in yr_emb.generated_claim

    qty = convert_qa_to_claim("What percentage of users passed?", "85 percent")
    assert qty.answer_kind == "quantity"
    assert "85 percent" in qty.generated_claim

    bool_yes = convert_qa_to_claim("Was Marie Curie born in Warsaw?", "Yes")
    assert bool_yes.answer_kind == "boolean"
    assert bool_yes.conversion_type == "boolean_yes"
    assert "Marie Curie born in Warsaw" in bool_yes.generated_claim

    choice = convert_qa_to_claim("Which film was released first, Jaws or Rocky?", "Jaws")
    assert choice.conversion_type == "choice_substitution"
    assert "Jaws" in choice.generated_claim

    abstain = convert_qa_to_claim("Who won the match?", "I cannot determine from the context.")
    assert abstain.is_abstention is True
    assert abstain.answer_kind == "abstention"


def test_fever_evidence_normalization_preserves_titles_and_ptb():
    assert normalize_fever_title("Austin,_Texas_-LRB-city-RRB-") == "Austin, Texas (city)"
    raw = [
        ["Roman_Atwood", 0, "Roman Bernard Atwood -LRB- born May 28 , 1983 -RRB- is American ."],
    ]
    norm = normalize_fever_evidence(raw)
    assert "[Roman Atwood]" in norm
    assert "(born May 28, 1983)" in norm


def test_build_evidence_windows_builds_adjacent_multihop_pairs():
    sents, windows = build_evidence_windows(
        ["Alice lives in Rome. Rome is in Italy. Italy is in Europe."]
    )
    assert len(sents) == 3
    assert any("Alice lives in Rome. Rome is in Italy." in w for w in windows)


def test_factual_anchor_alignment_detects_missing_numbers():
    ok = factual_anchor_alignment("1889", "The tower opened in 1889 in Paris.")
    bad = factual_anchor_alignment("1999", "The tower opened in 1889 in Paris.")
    assert ok["number_subset_match"] is True
    assert bad["number_subset_match"] is False


def test_grounding_mode_separation_and_abstention():
    nli = LexicalNLIEngine()
    gold_inp = EvalInput(
        input_text="When did it open?",
        output_text="1889",
        expected_output="It opened in 1889.",
    )
    ext_inp = EvalInput(
        input_text="When did it open?",
        output_text="1889",
        contexts=["It opened in 1889."],
        metadata={"grounding_mode": "external_verification"},
    )
    abst_inp = EvalInput(
        input_text="Who won?",
        output_text="I don't know based on the provided text.",
        contexts=["The document discusses weather only."],
    )
    res_gold = evaluate_grounding(gold_inp, {"grounding": {"nli_engine": nli}})
    res_ext = evaluate_grounding(ext_inp, {"grounding": {"nli_engine": nli}})
    res_abst = evaluate_grounding(abst_inp, {"grounding": {"nli_engine": nli}})
    assert res_gold.evidence["grounding_mode"] == "gold_support"
    assert res_ext.evidence["grounding_mode"] == "external_verification"
    assert res_abst.passed is False
    assert res_abst.evidence["abstention"] is True
    assert "hybrid_grounding" in registry.names()
    hybrid = evaluate_hybrid_grounding(ext_inp, {"grounding": {"nli_engine": nli}})
    assert hybrid.evaluator_type == "hybrid_grounding"
    assert classify_short_answer("May 28, 1983") == "date"
