"""Structure variety: variants per type and deterministic rotation; load, day and volume are unchanged."""

from __future__ import annotations

from collections import Counter

from cycling_coach_engine.domain.enums import WorkoutType
from cycling_coach_engine.domain.workout import Repeat
from cycling_coach_engine.engine import library

# the first variant is the base; others change structure only, not duration or target zone
VARIANTS: dict[WorkoutType, tuple[str, ...]] = {
    WorkoutType.THRESHOLD: ("classic", "over_under", "broken", "pyramid"),
    WorkoutType.SWEET_SPOT: ("classic", "progressive", "broken", "waves", "pyramid"),  # progressive: each effort goes tempo -> Sweet Spot
    WorkoutType.VO2MAX: ("classic", "short", "broken", "pyramid"),  # short: 30/15 sets instead of 3-5 minute efforts
    WorkoutType.LONG_RIDE: ("steady", "steps", "segments", "waves"),
    WorkoutType.ENDURANCE: ("steady", "steps", "segments", "cadence", "free", "waves"),  # cadence: Z2 power, cadence 100+/70
}


def candidates(kind: WorkoutType) -> tuple[str, ...]:
    return VARIANTS.get(kind, ())


def is_valid(kind: WorkoutType, variant: object) -> bool:
    return isinstance(variant, str) and variant in VARIANTS.get(kind, ())


# with slow recovery (planning_policy.slow_recovery) no tempo on Z2 days: moderate intensity accumulates
# fatigue and the engine has already decided not to raise load; low cadence strength is also extra muscle stress,
# so Z2 stays steady in such periods
SLOW_RECOVERY_EXCLUDED_VARIANTS = frozenset({"tempo_blocks", "cadence"})


def rotation(kind: WorkoutType, recent: list[str], *, slow_recovery: bool = False, scores: dict[str, float] | None = None) -> str:
    """The variant used least in recent plans but not the same as last time; ties go to the base (VARIANTS order)."""
    opts = tuple(v for v in VARIANTS.get(kind, ()) if not (slow_recovery and v in SLOW_RECOVERY_EXCLUDED_VARIANTS))
    if not opts:
        return ""
    scores = scores or {}
    allowed = tuple(v for v in opts if scores.get(v, 0) >= 0)
    opts = allowed or opts[:1]
    last = next((v for v in reversed(recent) if v in opts), None)
    pool = tuple(v for v in opts if v != last) or opts
    seen = Counter(v for v in recent if v in opts)
    return min(pool, key=lambda v: (-scores.get(v, 0), seen[v], opts.index(v)))


def dose_signature(workout) -> tuple:
    """Work and inter-bout recovery, excluding warmup and trailing easy riding.

    Separate from the display/variety fingerprint: rest inside the main set matters.
    """
    steps = workout.flat_steps()
    indices = [i for i, step in enumerate(steps) if step.work]
    if not indices:
        return signature(workout)
    return tuple((s.duration_s, s.power_low, s.power_high, s.kind, s.work)
                 for s in steps[indices[0]:indices[-1] + 1])


def comparable_dose(a, b) -> bool:
    """Same dose with a different structure: level, work time (+/-10 %), mean power (+/-5 %) and rest (+/-15 %).
    Rotation changes structure weekly, so a second-by-second match would never happen."""
    if a.training_level != b.training_level:
        return False
    if (sa := dose_signature(a)) == (sb := dose_signature(b)):
        return True

    def dose(sig):
        try:
            work = [(d, (lo + hi) / 2) for d, lo, hi, _, w in sig if w]
        except ValueError:  # a session without work intervals
            return None
        total = sum(d for d, _ in work)
        return total and (total, sum(d * p for d, p in work) / total, sum(x[0] for x in sig if not x[4]))

    da, db = dose(sa), dose(sb)
    return bool(da and db and all(abs(x - y) <= tol * max(x, y) for x, y, tol in zip(da, db, (.10, .05, .15), strict=True)))


def signature(workout) -> tuple:
    """Structure of the main set (no warm-up/cool-down): efforts, reps, power, for the "do not repeat the same
    workout" rule. The same signature means the same workout for the athlete."""
    out: list[tuple] = []
    for it in workout.items:
        if isinstance(it, Repeat):
            out.append(("x", it.count, tuple((st.duration_s, st.power_low, st.power_high, st.work) for st in it.steps)))
        elif it.kind != "ramp":
            out.append(("s", it.duration_s, it.power_low, it.power_high, it.work))
    return tuple(out)


# work of a key session: target zones and minimum minutes (only keys of these types allow a re-test)
KEY_TARGET: dict[WorkoutType, tuple[frozenset[str], int]] = {
    WorkoutType.THRESHOLD: (frozenset({"threshold"}), 16),
    WorkoutType.SWEET_SPOT: (frozenset({"sweet_spot"}), 20),
    WorkoutType.VO2MAX: (frozenset({"vo2"}), 8),
}


def describe(session) -> dict:
    """Actual dose descriptors for the chosen structure, never an equivalence claim."""
    steps = session.workout.flat_steps()
    work = [s for s in steps if s.work]
    bouts: list[int] = []
    rests: list[int] = []
    current, gap = 0, 0
    for step in steps:
        if step.work:
            if gap and bouts:
                rests.append(gap)
            gap = 0
            current += step.duration_s
        else:
            if current:
                bouts.append(current)
                current, gap = 0, 0
            gap += step.duration_s
    if current:
        bouts.append(current)
    return {'objective': session.workout.objective, 'variant': session.variant,
            'duration_s': session.workout.duration_s,
            'minimum_window_min': library.min_duration_min(session.type),
            'work_s': sum(s.duration_s for s in work), 'work_bouts': len(bouts),
            'longest_work_s': max(bouts, default=0),
            'power_peak_ftp': max((max(s.power_low, s.power_high) for s in steps), default=0),
            'work_fraction': round(sum(s.duration_s for s in work) / max(1, session.workout.duration_s), 3),
            'recovery_between_bouts_s': rests,
            'indoor_ok': session.workout.indoor_ok, 'outdoor_ok': session.workout.outdoor_ok,
            'complexity': 'variable' if session.variant not in ('', 'steady', 'classic') else 'simple',
            'basis': 'project_template', 'confidence': 'practical_heuristic',
            'limitations': 'FTP fractions are operational targets; equal work or TSS does not establish physiological equivalence.'}
