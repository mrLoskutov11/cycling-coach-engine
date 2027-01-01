"""Planned vs actual: completion of work intervals per type and the rule "below 90 % three times in a row".

Step completion = min(1, average power / target) x data coverage; a workout is the mean of its steps. With the
last `last_n` workouts of a type below `min_pct`: lower the type target by 3-5 % (more for a deeper shortfall)
or, for a deep shortfall with long intervals, switch to shorter ones (5x4 -> 6x3). FTP is not changed; the
athlete decides. The rule holds until the next three workouts reach `restore_pct` (then it is removed)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from statistics import mean

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import INTENSITY_TYPES, WorkoutType
from cycling_coach_engine.domain.models import ActivityAnalysis, IntervalExecution, IntervalStepResult, TrainingState
from cycling_coach_engine.domain.workout import Repeat, Workout
from cycling_coach_engine.engine import library
from cycling_coach_engine.engine.execution import StreamExecution


def _name(kind: WorkoutType) -> str:
    from cycling_coach_engine.engine.library import TITLES
    return TITLES.get(kind, kind.value)


def _th() -> dict:
    return methodology.thresholds("plan_actual")


def from_stream(kind: WorkoutType | None, stream: StreamExecution | None) -> IntervalExecution | None:
    if kind is None or kind not in INTENSITY_TYPES or stream is None or not stream.steps:
        return None
    steps = []
    for target, planned_s, actual, cover in stream.steps:
        pct = 0.0 if actual is None or not target else min(1.0, actual / target) * cover
        steps.append(IntervalStepResult(target_w=target, planned_s=planned_s, actual_w=actual, pct=round(pct, 3)))
    return IntervalExecution(kind=kind, pct=round(mean(x.pct for x in steps), 3), steps=steps,
                             step_s=max(x.planned_s for x in steps))


def line(ex: IntervalExecution) -> str:
    return (f"Interval execution: {ex.pct:.0%}: " +
            ", ".join(f"{x.actual_w if x.actual_w is not None else '-'}/{x.target_w} W" for x in ex.steps[:8]) + ".")


def history(analyses: list[ActivityAnalysis], kind: WorkoutType, since: date | None = None) -> list[ActivityAnalysis]:
    rows = [a for a in analyses if a.interval_execution and a.interval_execution.kind == kind
            and (since is None or a.date > since)]
    return sorted(rows, key=lambda a: (a.date, a.id))


def by_type(analyses: list[ActivityAnalysis], start: date, end: date) -> dict[str, float]:
    """Average completion per type over a period (for a weekly summary)."""
    acc: dict[str, list[float]] = {}
    for a in analyses:
        if a.interval_execution and start <= a.date <= end:
            acc.setdefault(a.interval_execution.kind.value, []).append(a.interval_execution.pct)
    return {k: round(mean(v), 3) for k, v in acc.items()}


@dataclass
class Adjustment:
    kind: WorkoutType
    action: str  # reduce | shorter | restore
    scale: float  # resulting target multiplier of the type
    fmt: str | None
    codes: list[str] = field(default_factory=list)
    text: str = ""
    through: date | None = None  # date of the last counted workout: the next three are counted after it


def review(state: TrainingState, analyses: list[ActivityAnalysis], kind: WorkoutType, today: date) -> Adjustment | None:
    """Rule per type; None means nothing to change. The caller applies it to state and logs the reasons."""
    th = _th()
    n = int(th.get("last_n", 3))
    since = state.type_adjusted_on.get(kind.value)
    rows = history(analyses, kind, since)[-n:]
    if len(rows) < n:
        return None
    pcts = [a.interval_execution.pct for a in rows]
    cur = state.type_scale.get(kind.value, 1.0)
    fmt = state.type_format.get(kind.value)
    if (cur < 1.0 or fmt) and all(p >= th.get("restore_pct", 0.95) for p in pcts):
        return Adjustment(kind, "restore", 1.0, None, ["plan_actual_restore"],
                          through=rows[-1].date, text=f"{_name(kind)}: three workouts in a row at {th.get('restore_pct', 0.95):.0%} or more; plan target restored.")
    low = th.get("min_pct", 0.90)
    if not all(p < low for p in pcts):
        return None
    m = mean(pcts)
    step_s = rows[-1].interval_execution.step_s
    if m < th.get("format_below", 0.80) and step_s >= th.get("format_min_step_s", 240) and fmt != "shorter":
        return Adjustment(kind, "shorter", cur, "shorter", ["plan_actual_format_shorter"],
                          through=rows[-1].date, text=f"{_name(kind)}: completion {', '.join(f'{p:.0%}' for p in pcts)} (below {low:.0%} three times): "
                          "switching to shorter intervals, total work unchanged.")
    lo, hi = th.get("reduce_min", 0.03), th.get("reduce_max", 0.05)
    red = min(hi, max(lo, lo + (low - m) / 0.10 * (hi - lo)))
    new = max(1 - th.get("max_total_reduction", 0.10), round(cur * (1 - red), 3))
    if new >= cur:
        return None
    return Adjustment(kind, "reduce", new, fmt, ["plan_actual_reduce_target"],
                      through=rows[-1].date, text=f"{_name(kind)}: completion {', '.join(f'{p:.0%}' for p in pcts)} (below {low:.0%} three times): "
                      f"lowering the type target by {1 - new / cur:.0%}. FTP is not changed.")


def apply(state: TrainingState, adj: Adjustment, today: date) -> None:
    k = adj.kind.value
    if adj.action == "restore":
        state.type_scale.pop(k, None)
        state.type_format.pop(k, None)
    else:
        state.type_scale[k] = adj.scale
        if adj.fmt:
            state.type_format[k] = adj.fmt
    state.type_adjusted_on[k] = adj.through or today


def scale_for(state: TrainingState, kind: WorkoutType) -> float:
    return state.type_scale.get(kind.value, 1.0)


def build_personal(ctx, kind: WorkoutType, minutes: int, *, outdoor: bool = False, variant: str = "",
                   level: int | None = None, scale: float | None = None) -> Workout:
    """The single way to build a session for an athlete: level, personal target multiplier and format per type.
    A direct `library.build` call in moves and shortening lost the personal correction."""
    return shape(library.build(library.BuildRequest(
        kind=kind, duration_min=minutes, level=level or ctx.state.levels.get(kind.value, 1),
        scale=(ctx.state.target_scale if scale is None else scale) * scale_for(ctx.state, kind),
        outdoor=outdoor, variant=variant)), ctx.state)


def soften(w: Workout, factor: float) -> Workout:
    """Same structure, work power x factor (a re-test cannot be rebuilt from the library)."""
    def one(s):
        return s.model_copy(update={"power_low": round(s.power_low * factor, 3),
                                    "power_high": round(s.power_high * factor, 3)}) if s.work else s

    return w.model_copy(update={"items": [it.model_copy(update={"steps": [one(s) for s in it.steps]})
                                          if isinstance(it, Repeat) else one(it) for it in w.items]})


def shape(w: Workout, state: TrainingState) -> Workout:
    """"Shorter" format: long work reps become x0.75 reps, count adjusted to keep the same work."""
    if state.type_format.get(w.kind.value) != "shorter":
        return w
    th = _th()
    items = []
    for it in w.items:
        works = [s for s in it.steps if s.work] if isinstance(it, Repeat) else []
        if len(works) == 1 and works[0].duration_s >= th.get("format_min_step_s", 240):
            old = works[0].duration_s
            new = max(60, round(old * th.get("format_step_ratio", 0.75) / 30) * 30)
            count = max(it.count, int(it.count * old / new))  # downwards: total work never above the previous (5x4 -> 6x3)
            steps = [s.model_copy(update={"duration_s": new}) if s.work else s for s in it.steps]
            items.append(Repeat(count=min(count, 50), steps=steps))
        else:
            items.append(it)
    return w.model_copy(update={"items": items})
