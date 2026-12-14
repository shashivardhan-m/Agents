"""CLI commands package."""

from app.cli.commands.benchmark import benchmark_group
from app.cli.commands.dataset import dataset_group
from app.cli.commands.evaluate import evaluate_group
from app.cli.commands.experiment import experiment_group
from app.cli.commands.regression import regression_group
from app.cli.commands.test import test_group

__all__ = [
    "evaluate_group",
    "experiment_group",
    "regression_group",
    "benchmark_group",
    "test_group",
    "dataset_group",
]
