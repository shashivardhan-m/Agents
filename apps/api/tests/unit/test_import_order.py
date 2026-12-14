"""Regression test for the app.evaluation <-> app.services.evaluation cycle.

CI run 49267587389: every PostgreSQL/Redis integration test errored at setup
with ``ImportError: cannot import name 'run_evaluators_on_inputs' from
partially initialized module 'app.services.evaluation'`` when the services
module was imported before ``app.evaluation`` finished initializing.

The re-export is now lazy (PEP 562 ``__getattr__``). This test imports in
the failing order inside a subprocess so module state cannot mask it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

API_DIR = Path(__file__).resolve().parents[2]

SERVICES_FIRST = (
    "import app.services.evaluation\n"
    "from app.main import app\n"
    "from app.evaluation import run_evaluators_on_inputs\n"
    "assert callable(run_evaluators_on_inputs)\n"
    "print('OK', app.title)\n"
)


@pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"),
    reason="app import needs DATABASE_URL/SECRET_KEY like CI provides",
)
def test_services_first_import_order():
    env = dict(os.environ)
    env.setdefault("SECRET_KEY", "pytest" + "-fixture" + "-placeholder-32chars")
    result = subprocess.run(
        [sys.executable, "-c", SERVICES_FIRST],
        cwd=str(API_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK Agent Reliability Platform API" in result.stdout
