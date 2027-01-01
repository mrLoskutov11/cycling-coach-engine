"""Power target adaptation: eFTP trend, history of similar sessions, FTP policy.

The canonical FTP is never changed here, only suggested (ftp_suggestion).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

from cycling_coach_engine.domain.enums import Outcome, WorkoutType
from cycling_coach_engine.domain.models import ActivityAnalysis, CoachInsight
from cycling_coach_engine.engine.context import PlanningContext
from cycling_coach_engine.engine.feedback import effort, struggle
from cycling_coach_engine.engine.library import MAX_LEVEL
from cycling_coach_engine.engine.response import STRUGGLING

TREND_THRESHOLD = 0.03
MIN_POINTS = 5
FTP_SUGGEST_THRESHOLD = 0.05
FTP_SUGGEST_MIN_POINTS = 10


@dataclass
class ScaleDecision:
    scale: float
    ratio: float | None
    points: int
    reason_codes: list[str] = field(default_factory=list)
    explanation: str = ""
    ftp_suggestion: float | None = None


def eftp_scale(ctx: PlanningContext) -> ScaleDecision:
    ftp = ctx.ftp
    series = ctx.eftp_series(days=21)
    if not ftp or len(series) < MIN_POINTS:
        return ScaleDecision(1.0, None, len(series), ["eftp_insufficient_data"], "")
    ratio = median(v for _, v in series) / ftp
    # persistence: >=70 % of points on one side of the threshold
    above = sum(1 for _, v in series if v / ftp >= 1 + TREND_THRESHOLD)
    below = sum(1 for _, v in series if v / ftp <= 1 - TREND_THRESHOLD)
    n = len(series)
    codes: list[str] = []
    expl = ""
    if above / n >= 0.7:
        codes.append("eftp_above_ftp")
    elif below / n >= 0.7:
        codes.append("eftp_below_ftp")
    else:
        codes.append("eftp_consistent")
    suggestion = None
    series28 = ctx.eftp_series(days=28)
    if len(series28) >= FTP_SUGGEST_MIN_POINTS:
        r28 = median(v for _, v in series28) / ftp
        if abs(r28 - 1) >= FTP_SUGGEST_THRESHOLD:
            suggestion = round(median(v for _, v in series28))
            codes.append("ftp_update_suggested")
    if "eftp_above_ftp" in codes or "eftp_below_ftp" in codes:
        codes.append("eftp_advisory_only")
        expl = "eFTP differs from FTP; it is an estimate to verify, workout power is not changed"
    return ScaleDecision(1.0, round(ratio, 3), n, codes, expl, suggestion)


def similar_history(analyses: list[ActivityAnalysis], kind: WorkoutType, last: int = 3) -> list[ActivityAnalysis]:
    same = sorted((a for a in analyses if a.planned_type == kind), key=lambda a: (a.date, a.id))
    if same and same[-1].planned_snapshot is not None:
        from cycling_coach_engine.engine.variety import comparable_dose

        target = same[-1].planned_snapshot.workout
        same = [a for a in same if a.planned_snapshot is not None
                and comparable_dose(a.planned_snapshot.workout, target)]
    return same[-last:]


def progress_level(cur: int, kind: WorkoutType, analyses: list[ActivityAnalysis],
                   response: CoachInsight | None = None, *, ctx: PlanningContext | None = None) -> tuple[int, str | None]:
    """Level progression, called once after analysing a session of this type.

    response is a confident athlete-response insight per type: struggling postpones a level increase.
    """
    if kind not in MAX_LEVEL:
        return cur, None
    hist = similar_history(analyses, kind, last=4 if ctx and not ctx.prefs.workout_feedback_enabled else 3)
    if not hist:
        return cur, None
    # "could not" (load), not "cut short" (time, equipment, pain): engine.feedback.struggle
    fails = sum(1 for a in hist[-3:] if struggle(a))
    if fails >= 2:
        return max(1, cur - 1), "level_down_repeated_fail"
    if response is not None and response.value == STRUGGLING:
        return cur, "response_progression_hold"
    if struggle(hist[-1]):  # one failure does not lower the level: hold and wait for the next comparable session
        return cur, "progression_struggle_hold"
    if len(hist) < 3 or len({a.date for a in hist}) < 3:
        return cur, "progression_need_repeated_success"
    if any("flexible_intervals" in a.flags for a in hist):
        return cur, "progression_incomparable_dose"
    if any(effort(None, a) is None for a in hist[-3:]):
        if ctx is not None and not ctx.prefs.workout_feedback_enabled:
            return _objective_progression(cur, kind, hist, ctx)
        return cur, "progression_missing_rpe"
    if any(a.feedback.get("legs") in ("heavy", "empty") or a.feedback.get("reason") == "fatigue" for a in hist[-3:]):
        return cur, "progression_recovery_hold"
    levels = [a.scores.get("planned_level") for a in hist[-3:]]
    doses = [a.scores.get("planned_minutes") for a in hist[-3:]]
    if any(v is None for v in levels + doses) or any(v != cur for v in levels):
        return cur, "progression_incomparable_dose"
    if min(doses) <= 0 or (not all(a.planned_snapshot for a in hist[-3:]) and max(doses) / min(doses) > 1.2):
        return cur, "progression_incomparable_dose"
    if all(a.outcome == Outcome.COMPLETED and effort(None, a) in ("easy", "ok", "hard")  # with margin: not "all-out"
           and a.scores.get("execution", 0) >= 0.95 for a in hist[-3:]):
        return min(MAX_LEVEL[kind], cur + 1), "level_up"
    return cur, "level_hold"


def _objective_progression(cur: int, kind: WorkoutType, hist: list[ActivityAnalysis],
                           ctx: PlanningContext) -> tuple[int, str]:
    """Opt-out of surveys: four verified doses, stable FTP and observed recovery.

    This is a bounded coaching policy, not an inference about subjective effort.
    Legacy records without snapshots/power/FTP cannot authorize an increase.
    """
    from dataclasses import replace
    from datetime import timedelta

    from cycling_coach_engine.engine import planning_policy
    from cycling_coach_engine.engine.recovery import assess

    if len(hist) < 4 or len({a.date for a in hist}) < 4:
        return cur, "progression_objective_need_repeats"
    if ctx.intervals_stale or planning_policy.slow_recovery(ctx):
        return cur, "progression_recovery_hold"
    if hist[0].date < ctx.today - timedelta(days=84) or (hist[-1].date - hist[0].date).days < 14:
        return cur, "progression_objective_need_repeats"
    acts = {a.id: a for a in ctx.activities if a.date <= ctx.today}
    bad_flags = {"execution_unknown", "structure_not_followed", "different_workout", "flexible_intervals",
                 "strong_fade", "too_intense"}
    for an in hist:
        a = acts.get(an.id)
        if (not an.planned_snapshot or an.scores.get("planned_level") != cur
                or not (an.outcome == Outcome.COMPLETED or an.outcome == Outcome.PARTIAL and "main_done" in an.flags)
                or an.scores.get("execution", 0) < .95
                or bad_flags.intersection(an.flags) or not a or not a.has_power or not a.ftp_at_time
                or not ctx.ftp or abs(a.ftp_at_time / ctx.ftp - 1) > .01):
            return cur, "progression_incomparable_dose"
        if (effort(None, an) == "max" or an.feedback.get("legs") in ("heavy", "empty")
                or an.feedback.get("reason") in ("fatigue", "pain")):
            return cur, "progression_recovery_hold"
        # Assess each historical morning with only observations available by that date.
        past = replace(ctx, today=an.date, activities=[x for x in ctx.activities if x.date < an.date],
                       analyses=[x for x in ctx.analyses if x.date < an.date])
        rec = assess(past, an.date)
        if rec.level != "green" or rec.rest or rec.no_intensity or rec.confidence == "low":
            return cur, "progression_recovery_hold"
    from cycling_coach_engine.engine.library import BuildRequest, build

    if cur >= MAX_LEVEL[kind]:
        return cur, "level_hold"
    old = hist[-1].planned_snapshot
    candidate = build(BuildRequest(kind, old.workout.duration_min, level=cur + 1, variant=old.variant))
    old_work, new_work = old.workout.work_steps(), candidate.work_steps()
    if (not old_work or not new_work
            or sum(s.duration_s for s in new_work) > 1.25 * sum(s.duration_s for s in old_work)
            or max(s.power_high for s in new_work) > max(s.power_high for s in old_work)):
        return cur, "progression_step_too_large"
    return cur + 1, "level_up_objective"
