"""Coach memory lookback: only evidence of the last `lookback_days` up to today supports a conclusion."""

from datetime import datetime, timedelta

import pytest

import cycling_coach_engine as cce
from conftest import MONDAY, make_context
from cycling_coach_engine.domain.models import CoachInsight, Evidence, MemoryObservation
from cycling_coach_engine.engine import memory
from scenarios import neutral

NOW = datetime(2031, 3, 3, 12)
KEYS = [memory.KEY_AFTER_LOAD, memory.KEY_AFTER_LONG, memory.KEY_AFTER_STRENGTH]


def observations(key: str, last_light: int = 30) -> list[MemoryObservation]:
    """Three poor sessions after load and three good controls; the last control is `last_light` days old."""
    rows = [(10, True), (11, True), (12, True), (20, False), (21, False), (last_light, False)]
    return [MemoryObservation(id=f"{key}:{n}", ref=str(n), date=NOW.date() - timedelta(days=back), kind=key,
                              value=0.5 if exposed else 1.0,
                              context={"prev_day_tss": 80 if exposed else 40, "exposed": exposed})
            for n, (back, exposed) in enumerate(rows)]


def insight(key: str, obs: list[MemoryObservation], existing: list[CoachInsight]) -> CoachInsight | None:
    if key == memory.KEY_AFTER_LOAD:
        return memory.key_after_load_insight(obs, existing, NOW)
    return next(iter(memory.combination_insights(obs, existing, NOW)), None)


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("back", [0, 180])
def test_observation_inside_lookback_counts(key, back):
    found = insight(key, observations(key, back), [])
    assert (found.value, found.status, len(found.evidence)) == (memory.POOR, "active", 6)


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("back", [181, -1])
def test_observation_outside_lookback_is_ignored(key, back):
    assert insight(key, observations(key, back), []) is None


@pytest.mark.parametrize("key", KEYS)
def test_old_and_future_observations_do_not_shift_the_conclusion(key):
    noise = [o.model_copy(update={"date": NOW.date() - timedelta(days=back), "value": 1.0})
             for o in observations(key)[:3] for back in (181, 400, -1)]
    found = insight(key, observations(key) + noise, [])
    assert (found.value, len(found.evidence)) == (memory.POOR, 6)


@pytest.mark.parametrize("key", KEYS)
def test_active_insight_is_suspended_when_evidence_expires(key):
    active = insight(key, observations(key), [])
    before = active.model_copy(deep=True)
    expired = insight(key, observations(key, 181), [active])
    assert (expired.id, expired.status, expired.revised_at) == (active.id, "candidate", NOW)
    assert expired.evidence == active.evidence
    assert active == before  # the caller's object is not changed
    assert memory.signal([expired], key) is None
    assert insight(key, observations(key, 181), [expired]) is None  # nothing more to update
    assert insight(key, observations(key), [expired]).status == "active"  # new evidence restores it


@pytest.mark.parametrize("key", KEYS)
def test_retracted_insight_stays_retracted(key):
    retracted = CoachInsight(key=key, statement="", status="retracted")
    assert insight(key, observations(key), [retracted]) is None
    assert insight(key, observations(key, 181), [retracted]) is None


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("evidence", [[], [Evidence(date=NOW.date(), ref="user", value=1)]])
def test_insight_set_by_the_user_does_not_expire(key, evidence):
    manual = CoachInsight(key=key, statement="", value=memory.POOR, status="active", confidence=0.9, evidence=evidence)
    assert insight(key, [], [manual]) is None


@pytest.mark.parametrize(("back", "supported"), [(175, True), (182, False), (-7, False)])
def test_busy_weekday_uses_the_same_lookback(back, supported):
    def missed(days: int) -> cce.ActivityAnalysis:
        return cce.ActivityAnalysis(id=str(days), date=MONDAY - timedelta(days=days), planned_is_key=True,
                                    outcome=cce.Outcome.FAILED, feedback={"reason": "time"})

    found = memory.schedule_insights([missed(7), missed(14), missed(back)], [], NOW)
    assert [(i.key, i.value) for i in found] == ([("busy_weekday.0", "avoid_key")] if supported else [])


@pytest.mark.parametrize("key", KEYS)
def test_suspended_insight_leaves_the_week_as_without_memory(key):
    expired = insight(key, observations(key, 181), [insight(key, observations(key), [])])
    plans = [neutral(cce.build_week(make_context(insights=insights), MONDAY)) for insights in ([], [expired])]
    assert plans[0] == plans[1]
