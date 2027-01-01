"""Outputs must match the reference outputs recorded from the engine's source application.

The reference file was produced by running the original, private implementation on the synthetic scenarios in
`scenarios.py` (numbers, enums and reason codes only; free text is ignored).
"""

import json
from pathlib import Path

import pytest

from scenarios import run

GOLDEN = json.loads((Path(__file__).parent / "golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("seed", sorted(GOLDEN, key=int))
def test_matches_reference(seed: str) -> None:
    assert json.loads(json.dumps(run("cycling_coach_engine", int(seed)))) == GOLDEN[seed]


@pytest.mark.parametrize("seed", range(0, 400, 10))
def test_deterministic(seed: int) -> None:
    assert run("cycling_coach_engine", seed) == run("cycling_coach_engine", seed)


def test_reference_covers_many_decisions() -> None:
    codes = {code for case in GOLDEN.values() for code in case["week"]["reason_codes"]}
    assert len(codes) >= 20
