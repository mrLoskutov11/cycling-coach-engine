"""Every example runs as a script and produces the documented result."""

import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.fixture(autouse=True)
def _path(monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLES))


def result_of(name: str):
    return runpy.run_path(str(EXAMPLES / name))["main"]()


@pytest.mark.parametrize("name", sorted(p.name for p in EXAMPLES.glob("0*.py")))
def test_runs_as_script(name: str) -> None:
    done = subprocess.run([sys.executable, str(EXAMPLES / name)], capture_output=True, text=True, timeout=60,
                          encoding="cp1252", env=os.environ | {"PYTHONIOENCODING": "cp1252"})  # as on Windows CI
    assert done.returncode == 0, done.stderr
    assert done.stdout


def test_weekly_plan_has_a_key_session() -> None:
    result = result_of("01_weekly_plan.py")
    assert any(s.is_key for d in result.plan.days for s in d.sessions)


def test_bad_morning_changes_the_day() -> None:
    fresh, tired = result_of("02_adaptive_recovery.py")
    assert not fresh.changed and tired.changed


def test_under_target_ride_is_not_credited() -> None:
    results = result_of("03_execution_analysis.py")
    assert results["on target"].status == "followed"
    assert results["10 % under target"].hits == 0


def test_explanation_is_structured() -> None:
    report = result_of("04_explain_decision.py")
    assert report["reason_codes"] and report["explanation"]


def test_ai_payload_carries_facts_only() -> None:
    payload = result_of("05_ai_assistant.py")
    assert "Do not change" in payload["system"] and "reason_codes" in payload["user"]


def test_readme_chart_is_up_to_date() -> None:
    namespace = runpy.run_path(str(EXAMPLES / "render_week_svg.py"))
    chart = EXAMPLES.parent / "docs" / "week.svg"
    assert chart.read_text(encoding="utf-8") == namespace["render"]()


def test_game_rewards_the_plan_and_not_the_volume() -> None:
    result = result_of("06_game.py")
    assert result["week"].boss.status == "beaten" and result["museum"] and result["twin"].effort
    steady, half_as_fit, ignores, skips, overdoes, weekend = result["league"].values()
    assert steady[1] == half_as_fit[1] == 700
    assert overdoes[0] > steady[0]  # more load, fewer points
    assert ignores[1] <= 650 and max(skips[1], overdoes[1], weekend[1]) < ignores[1]
