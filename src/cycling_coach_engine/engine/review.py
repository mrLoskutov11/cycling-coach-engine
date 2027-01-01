"""Periodic training review (every 4 weeks): compare plan with actuals and adjust parameters.

Pure function over weekly plans (active versions), activities, analyses, wellness and the decision log. The only
adjusted parameter is `TrainingState.review_load_scale` (multiplier of the weekly target in
`periodization.week_target`), within narrow bounds and in steps of 0.05.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from cycling_coach_engine.domain import models as m
from cycling_coach_engine.domain.enums import Outcome, WorkoutType
from cycling_coach_engine.engine import feedback
from cycling_coach_engine.engine.performance import performance_lines

REVIEW_WEEKS = 4
MIN_PLANNED_WEEKS = 3
SCALE_MIN, SCALE_MAX, SCALE_STEP = 0.85, 1.05, 0.05
LOW_COMPLIANCE, HIGH_COMPLIANCE, OK_COMPLIANCE = 0.8, 1.15, 0.95
KEY_OK = 0.8
KEY_LOW = 0.7
FORM_FLOOR = -20.0


@dataclass
class WeekFact:
    week_start: date
    planned: float
    actual: float
    deload: bool
    complete: bool = True

    @property
    def compliance(self) -> float | None:
        return round(self.actual / self.planned, 2) if self.planned > 0 else None


@dataclass
class Review:
    start: date
    end: date
    status: str  # insufficient | consistent | underdelivered | overdelivered | recovered
    weeks: list[WeekFact] = field(default_factory=list)
    compliance: float | None = None
    keys_done: int = 0
    keys_total: int = 0
    ctl_start: float | None = None
    ctl_end: float | None = None
    atl_end: float | None = None
    eftp_start: float | None = None
    eftp_end: float | None = None
    decisions: dict[str, int] = field(default_factory=dict)
    top_reasons: list[str] = field(default_factory=list)
    scale_before: float = 1.0
    scale_after: float = 1.0
    reason_codes: list[str] = field(default_factory=list)
    explanation: str = ""
    performance: list[str] = field(default_factory=list)
    progress: dict = field(default_factory=dict)
    incomplete_activities: int = 0
    activity_count: int = 0
    restricted_activities: int = 0
    hrv_days: int = 0  # days with morning HRV out of 28: how reliable the recovery estimate is

    @property
    def key_rate(self) -> float | None:
        return round(self.keys_done / self.keys_total, 2) if self.keys_total else None


def _first_last(ws: list[m.Wellness], attr: str) -> tuple[float | None, float | None]:
    vals = [getattr(w, attr) for w in sorted(ws, key=lambda w: w.date) if getattr(w, attr) is not None]
    return (vals[0], vals[-1]) if vals else (None, None)


def _key_with_margin(a: m.ActivityAnalysis, feedback_enabled: bool) -> bool:
    """Surveys on: the athlete's effort answer (not "all-out"). Surveys off: the same objective rule as intensity
    progression: completed with execution >= 95 %."""
    if feedback_enabled:
        return feedback.effort(None, a) in ("easy", "ok", "hard")
    return a.outcome == Outcome.COMPLETED and a.scores.get("execution", 0) >= 0.95


_OUTCOME_RU = {Outcome.FAILED: "not done", Outcome.PARTIAL: "partially done"}


def _keys_phrase(keys: list[m.ActivityAnalysis]) -> str:
    """The real state of key sessions: volume growth tolerates up to 20 % missed (KEY_OK), and they must be named."""
    done = sum(a.outcome == Outcome.COMPLETED for a in keys)
    if done == len(keys):
        return f"all key sessions completed ({done} of {done})"
    missed = ", ".join(f"{a.date:%d.%m} {_OUTCOME_RU[a.outcome]}" for a in keys if a.outcome in _OUTCOME_RU)
    return f"key sessions completed {done} of {len(keys)} (threshold {KEY_OK * 100:.0f} %; {missed})"


def training_review(end: date, state: m.TrainingState, plans: list[m.WeeklyPlan], acts: list[m.Activity],
                    analyses: list[m.ActivityAnalysis], wellness: list[m.Wellness],
                    decisions: list[m.DecisionLog], feedback_enabled: bool = True) -> Review:
    """Window: 28 days up to and including end; calendar weeks at the edges are cut."""
    start = end - timedelta(days=7 * REVIEW_WEEKS - 1)
    r = Review(start=start, end=end, status="insufficient", scale_before=state.review_load_scale,
               scale_after=state.review_load_scale)
    ws = start - timedelta(days=start.weekday())
    while ws <= end:
        candidates = [p for p in plans if p.week_start == ws and p.status == "active"]
        if candidates:
            p = max(candidates, key=lambda x: x.version)
            lo, hi = max(ws, start), min(ws + timedelta(days=6), end)
            complete = lo == ws and hi == ws + timedelta(days=6)
            planned = (p.planned_load or p.target_load) if complete else sum(d.load for d in p.days if lo <= d.date <= hi)
            load = sum(a.load or 0 for a in acts if lo <= a.date <= hi)
            r.weeks.append(WeekFact(ws, planned, round(load), p.deload, complete))
        ws += timedelta(days=7)
    keys = [a for a in analyses if start <= a.date <= end and a.planned_is_key
            and not {"execution_unknown", "structure_not_followed"}.intersection(a.flags) and not feedback.overshoot_only(a)
            and a.outcome in (Outcome.COMPLETED, Outcome.PARTIAL, Outcome.FAILED)]
    r.keys_total = len(keys)
    r.keys_done = sum(a.outcome == Outcome.COMPLETED for a in keys)
    win = [w for w in wellness if start <= w.date <= end]
    r.ctl_start, r.ctl_end = _first_last(win, "ctl")
    _, r.atl_end = _first_last(win, "atl")
    r.eftp_start, r.eftp_end = _first_last(win, "eftp")
    dl = [d for d in decisions if start <= d.date <= end]
    r.decisions = dict(Counter(d.kind for d in dl).most_common())
    r.top_reasons = [c for c, _ in Counter(c for d in dl for c in d.reason_codes).most_common(3)]

    z2 = frozenset(a.id for a in analyses if start <= a.date <= end and a.planned_type == WorkoutType.ENDURANCE)
    r.performance = performance_lines([a for a in acts if start <= a.date <= end], keys, z2)
    r.hrv_days = sum(w.hrv is not None for w in win)
    period_acts = [a for a in acts if start <= a.date <= end]
    r.activity_count = len(period_acts)
    r.restricted_activities = sum(a.api_restricted or a.provenance == "strava" for a in period_acts)
    # incomplete means without load: a record without details still has a known day load
    r.incomplete_activities = sum(a.load is None for a in acts if start <= a.date <= end)
    if r.incomplete_activities:
        r.reason_codes = ["review_incomplete_history"]
        r.explanation = f"incomplete records: {r.incomplete_activities}; data gaps are not counted as missed sessions, target unchanged"
        return r
    planned = [w for w in r.weeks if w.planned > 0 and w.complete]
    if len(planned) < MIN_PLANNED_WEEKS:
        r.reason_codes = ["review_insufficient_plans"]
        r.explanation = f"too few plans in the period ({len(planned)} of {REVIEW_WEEKS} weeks): parameters unchanged"
        return r
    r.compliance = round(sum(w.actual for w in planned) / sum(w.planned for w in planned), 2)
    kr = r.key_rate
    form = (r.ctl_end - r.atl_end) if r.ctl_end is not None and r.atl_end is not None else None
    s = state.review_load_scale
    if r.compliance < LOW_COMPLIANCE and kr is not None and kr < KEY_LOW:
        r.status, r.scale_after = "underdelivered", max(SCALE_MIN, round(s - SCALE_STEP, 2))
        r.reason_codes = ["review_underdelivered"]
        r.explanation = "the plan is not met in volume or key sessions: lowering the weekly target"
    elif (r.compliance > HIGH_COMPLIANCE and kr is not None and kr >= KEY_OK
          and form is not None and form > FORM_FLOOR
          and len(keys) >= 3 and all(_key_with_margin(a, feedback_enabled) for a in keys[-3:])):
        r.status, r.scale_after = "overdelivered", min(SCALE_MAX, round(s + SCALE_STEP, 2))
        r.reason_codes = ["review_overdelivered"]
        r.explanation = (f"load is consistently above plan ({r.compliance * 100:.0f} %), {_keys_phrase(keys)}: raising the weekly "
                         "target; this review does not change interval difficulty")
    elif s < 1.0 and r.compliance >= OK_COMPLIANCE and (kr is None or kr >= KEY_OK):
        r.status, r.scale_after = "recovered", min(1.0, round(s + SCALE_STEP, 2))
        r.reason_codes = ["review_recovered"]
        r.explanation = "the plan is met again: weekly target back to normal"
    else:
        r.status = "consistent"
        r.reason_codes = ["review_consistent"]
        r.explanation = "the model matches the actuals: no parameter change"
        if r.compliance < LOW_COMPLIANCE:
            r.reason_codes.append("review_volume_short")
            r.explanation = f"volume below plan, {_keys_phrase(keys) if keys else 'no key sessions in the period'}: target unchanged"
    if r.scale_after == s and r.status != "consistent":
        r.reason_codes.append("review_scale_at_limit")
    return r

