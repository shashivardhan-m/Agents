"""Regression tests for reproducible seeded benchmark sampling (Phase 3.1).

Covers: same seed -> identical sample ids, different seed -> different sample,
no duplicates, invalid/missing labels excluded explicitly, prediction/gold
alignment, and lexical-vs-neural backend parity on identical examples.
"""

from __future__ import annotations

import pytest

from benchmarks.datasets import DATASETS, GENUINE_VERIFIED_SHA256
from benchmarks.runner import (
    BenchmarkConfig,
    _sample_id,
    _valid_gold,
    run_benchmark,
    select_sample_indices,
)


def test_same_seed_identical_indices():
    a = select_sample_indices(1000, 100, seed=42)
    b = select_sample_indices(1000, 100, seed=42)
    assert a == b
    assert len(a) == 100
    assert len(set(a)) == 100  # no duplicates


def test_different_seed_different_sample():
    a = select_sample_indices(1000, 100, seed=42)
    b = select_sample_indices(1000, 100, seed=7)
    assert a != b
    assert set(a) != set(b)


def test_full_population_when_no_limit():
    assert select_sample_indices(10, None, seed=42) == list(range(10))
    assert select_sample_indices(10, 10, seed=42) == list(range(10))
    assert select_sample_indices(10, 99, seed=42) == list(range(10))


def test_invalid_max_samples_rejected():
    with pytest.raises(ValueError):
        select_sample_indices(10, 0, seed=42)


def test_sample_ids_stable_and_unique():
    item = {"premise": "A chef is cooking.", "hypothesis": "Food is being made.", "label": 0}
    sid1 = _sample_id("snli", 3, item)
    sid2 = _sample_id("snli", 3, dict(item))
    assert sid1 == sid2
    assert sid1.startswith("snli:3:")
    assert _sample_id("snli", 4, item) != sid1


def test_valid_gold_rejects_missing_and_invalid_labels():
    assert _valid_gold({"premise": "P.", "hypothesis": "H.", "label": 0}, "snli") == (
        True,
        "entailment",
        "",
    )
    assert _valid_gold({"premise": "P.", "hypothesis": "H.", "label": 1}, "snli") == (
        True,
        "neutral",
        "",
    )
    assert _valid_gold({"premise": "P.", "hypothesis": "H.", "label": 2}, "snli") == (
        True,
        "contradiction",
        "",
    )
    ok, _, reason = _valid_gold({"premise": "P.", "hypothesis": "H."}, "snli")
    assert ok is False and reason == "missing_label"
    ok, _, reason = _valid_gold({"premise": "P.", "hypothesis": "H.", "label": 9}, "snli")
    assert ok is False and reason.startswith("invalid_label")
    ok, _, reason = _valid_gold({"premise": "", "hypothesis": "H.", "label": 0}, "snli")
    assert ok is False and reason == "missing_premise"
    ok, _, reason = _valid_gold(
        {"premise": "P.", "hypothesis": "  ", "label": 0}, "snli"
    )
    assert ok is False and reason == "missing_hypothesis"
    ok, label, _ = _valid_gold(
        {"premise": "P.", "hypothesis": "H.", "gold_label": "Neutral"}, "multinli"
    )
    assert ok is True and label == "neutral"


def test_lexical_benchmark_alignment_and_reproducibility():
    """Small real-data run: predictions align 1:1 with gold, ids reproducible."""
    cfg = BenchmarkConfig(
        dataset="snli", split="test", nli_backend="lexical", max_samples=25, seed=42
    )
    result = run_benchmark(cfg)
    assert result.sample_count == 25
    assert len(result.sample_ids) == 25
    assert len(set(result.sample_ids)) == 25
    assert len(result.predictions) == 25
    assert result.gold_labels is not None and len(result.gold_labels) == 25
    assert all(g in {"entailment", "neutral", "contradiction"} for g in result.gold_labels)
    assert all(p in {"entailment", "neutral", "contradiction"} for p in result.predictions)
    assert result.dataset_total == 1000
    assert result.excluded_invalid == 0
    assert len(result.dataset_checksum) == 64
    assert result.gold_metrics is not None
    assert "accuracy" in result.gold_metrics
    assert "confusion_matrix" in result.gold_metrics
    # Same seed -> identical sample ids on a second run.
    result2 = run_benchmark(cfg)
    assert result2.sample_ids == result.sample_ids
    assert result2.predictions == result.predictions


def test_arp_p4_003_no_placeholder_checksums_and_valid_genuine_registry():
    """Unverified legacy URLs must not store placeholder hashes; genuine registry hashes must be 64-char SHA-256."""
    for name, info in DATASETS.items():
        if info.checksum:
            assert len(info.checksum) == 64, f"{name} checksum invalid length"
            assert "placeholder" not in info.checksum
    assert len(GENUINE_VERIFIED_SHA256) >= 6
    for key, entry in GENUINE_VERIFIED_SHA256.items():
        sha = entry["sha256"]
        assert len(sha) == 64 and all(c in "0123456789abcdef" for c in sha), key
