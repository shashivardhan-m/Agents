import pytest

from app.core.exceptions import ValidationError
from app.evaluation import experiment_executor as executor
from app.evaluation.core import EvalInput


def run(**config):
    items = [
        EvalInput(dataset_item_id=str(i), input_text="question", contexts=["fact"])
        for i in range(5)
    ]
    return executor.execute_active_experiment_inputs(
        items, model="gpt-4o-mini", prompt_template=None, config=config
    )


@pytest.mark.parametrize(
    "config",
    [
        {"budget_usd": -1},
        {"cost_limit": 5},
        {"max_cost_usd": float("nan")},
        {"max_total_tokens": True},
        {"budget_usd": 1, "max_cost_usd": 2},
        {"max_examples": 0},
        {"max_tokens": 1.5},
    ],
)
def test_invalid_limit(config):
    with pytest.raises(ValidationError):
        run(**config)


def test_capped_batch_stops_before_dispatch(monkeypatch):
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return "ok", 900, 50, 1, "external_provider"

    monkeypatch.setattr(executor, "_call_external_provider", generate)
    for limits in ({"max_total_tokens": 1}, {"budget_usd": 0}, {"max_cost_usd": 1e-10}):
        assert run(provider="openai", **limits).budget_exceeded
    assert not calls
    result = run(provider="openai", max_concurrency=5, max_total_tokens=1000)
    assert result.budget_exceeded
    assert len(calls) == result.summary["completed_examples"] == 1
    assert calls[0]["config"]["max_retries"] == 0
    assert result.summary["total_input_tokens"] == 900


def test_sample_limit():
    assert len(run(max_examples=2).inputs) == 2


def test_completed_calls_match_telemetry(monkeypatch):
    original = executor._local_generate_response
    calls = []

    def record(**kwargs):
        calls.append(kwargs["item"].dataset_item_id)
        return original(**kwargs)

    monkeypatch.setattr(executor, "_local_generate_response", record)
    result = run(budget_usd=0.00000001, max_concurrency=4)
    assert result.budget_exceeded
    assert (
        len(calls) == len(result.telemetry_by_item_id) == result.summary["completed_examples"] == 1
    )
