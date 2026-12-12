"""Unit tests for token usage calculations."""

import pytest
from datetime import datetime


def test_p50_calculation():
    """Test percentile calculation for latency."""
    durations = [100, 150, 200, 250, 300, 350, 400, 450, 500, 550]
    
    sorted_durations = sorted(durations)
    p50 = sorted_durations[len(sorted_durations) // 2]
    
    assert p50 == 350


def test_p95_calculation():
    """Test p95 calculation."""
    durations = list(range(1, 101))
    
    sorted_durations = sorted(durations)
    p95_index = int(len(sorted_durations) * 0.95)
    p95 = sorted_durations[p95_index]
    
    assert p95 >= 90


def test_duration_calculation():
    """Test duration calculation from timestamps."""
    start = datetime(2024, 1, 1, 12, 0, 0)
    end = datetime(2024, 1, 1, 12, 0, 5)
    
    duration_ms = (end - start).total_seconds() * 1000
    
    assert duration_ms == 5000


def test_token_usage_calculation():
    """Test total token calculation."""
    input_tokens = 150
    output_tokens = 75
    
    total = input_tokens + output_tokens
    
    assert total == 225


def test_estimated_cost_calculation():
    """Test cost estimation."""
    input_tokens = 1000
    output_tokens = 500
    input_cost_per_1k = 0.005  # $0.005 per 1000 input tokens
    output_cost_per_1k = 0.015  # $0.015 per 1000 output tokens
    
    cost = (input_tokens / 1000) * input_cost_per_1k + (output_tokens / 1000) * output_cost_per_1k
    
    expected = 0.0125  # (1 * 0.005) + (0.5 * 0.015)
    assert abs(cost - expected) < 0.0001