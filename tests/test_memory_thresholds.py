from datetime import datetime, timedelta

from cycling_coach_engine.domain.models import MemoryObservation
from cycling_coach_engine.engine.memory import (
    KEY_AFTER_LOAD,
    NEUTRAL,
    POOR,
    MemoryPolicy,
    key_after_load_insight,
    signal,
)

NOW = datetime(2031, 3, 3)
POLICY = MemoryPolicy.load()


def observations(heavy_score, count):
    rows = []
    for load, score in [(POLICY.heavy_prev_tss, heavy_score), (POLICY.light_prev_tss, 1.0)]:
        for _ in range(count):
            ref = f"ride-{len(rows)}"
            rows.append(MemoryObservation(
                id=f"{KEY_AFTER_LOAD}:{ref}", kind=KEY_AFTER_LOAD, ref=ref,
                date=NOW.date() - timedelta(days=len(rows) + 1),
                context={"prev_day_tss": load}, value=score,
            ))
    return rows


def test_one_group_short_of_the_required_evidence():
    rows = observations(0.5, POLICY.min_each)
    assert key_after_load_insight(rows[:-1], [], NOW) is None


def test_small_difference_stays_a_candidate():
    gap = (POLICY.tolerant_max_diff + POLICY.min_diff) / 2
    insight = key_after_load_insight(observations(1 - gap, POLICY.min_each), [], NOW)
    assert insight is not None
    assert (insight.value, insight.status) == (NEUTRAL, "candidate")
    assert signal([insight], KEY_AFTER_LOAD) is None


def test_clear_difference_produces_an_active_signal():
    rows = observations(0.5, POLICY.min_each)
    insight = key_after_load_insight(rows, [], NOW)
    assert insight is not None
    assert (insight.value, insight.status) == (POOR, "active")
    assert {e.ref for e in insight.evidence} == {row.ref for row in rows}
    assert signal([insight], KEY_AFTER_LOAD) == insight
