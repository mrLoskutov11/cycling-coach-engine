"""Strength: session plan from working weights and progression without 1RM tests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from statistics import mean

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.models import StrengthSession, StrengthState

# Default programme: compound lifts; the row counterbalances pressing.
DEFAULT_EXERCISES: list[dict] = [
    {"id": "hip_thrust", "exercise": "Barbell hip thrust", "sets": 4, "reps": 8,
     "increment_kg": 5.0},
    {"id": "bulgarian_split_squat", "exercise": "Bulgarian split squat (dumbbells)", "sets": 3, "reps": 8,
     "increment_kg": 2.0},
    {"id": "rdl", "exercise": "Romanian deadlift", "sets": 3, "reps": 8, "increment_kg": 2.5},
    {"id": "db_bench", "exercise": "Dumbbell bench press", "sets": 4, "reps": 8, "increment_kg": 2.0},
    {"id": "db_ohp", "exercise": "Seated dumbbell overhead press", "sets": 3, "reps": 8, "increment_kg": 2.0},
    {"id": "lateral_raise", "exercise": "Dumbbell lateral raise", "sets": 3, "reps": 12, "increment_kg": 1.0},
    {"id": "db_row", "exercise": "One-arm dumbbell row", "sets": 3, "reps": 10, "increment_kg": 2.0},
    {"id": "core_plank", "exercise": "Plank / anti-rotation", "sets": 3, "reps": 1, "increment_kg": 0.0},
]


def program(states: list[StrengthState]) -> list[StrengthState]:
    """Exercise states of the current programme in its order; a new exercise starts with weight 0.
    shortcut: the programme is DEFAULT_EXERCISES; custom weights reuse the same ids."""
    by_id = {s.id: s for s in states}
    return [by_id.get(ex["id"]) or StrengthState(id=ex["id"], exercise=ex["exercise"], working_weight_kg=0.0,
                                                 reps=ex["reps"], sets=ex["sets"], increment_kg=ex["increment_kg"])
            for ex in DEFAULT_EXERCISES]


@dataclass(frozen=True)
class StrengthBlock:
    """Seasonal strength block. Weights increase only in the `strength` block."""

    name: str  # strength | power | maintenance
    title: str
    sets_delta: int  # added to the base sets of the exercise
    reps: int | None  # None: the exercise's base reps
    load_pct: float  # fraction of the working weight
    rir: int
    progresses: bool
    extras: tuple[dict, ...] = ()
    rest_min: str = "2–3"  # rest between sets of working exercises


STRENGTH = StrengthBlock("strength", "strength", 0, None, 1.0, 2, True, (
    {"exercise": "Finisher EMOM 8 min: 5 kettlebell swings + 5 push-ups (optional, not on a key day)",
     "sets": 1, "reps": 1, "weight_kg": None, "rir": 3},))
POWER = StrengthBlock("power", "power", -1, 3, 0.85, 3, False, (
    {"exercise": "Box jumps (soft landing)", "sets": 3, "reps": 5, "weight_kg": None, "rir": 4},
    {"exercise": "Explosive push-ups", "sets": 3, "reps": 5, "weight_kg": None, "rir": 4}), "2")
MAINTENANCE = StrengthBlock("maintenance", "maintenance", -2, 5, 1.0, 3, False, rest_min="1,5–2")

# mobility in every strength session (all blocks): hips, thoracic spine, hamstrings, the areas of the bike
# position; no weight, no progression
MOBILITY: tuple[dict, ...] = (
    {"exercise": "Mobility: lunge with thoracic rotation", "sets": 2, "reps": 6, "weight_kg": None, "rir": 5},
    {"exercise": "Mobility: hip flexor stretch (kneeling)", "sets": 2, "reps": 1, "weight_kg": None,
     "rir": 5},
    {"exercise": "Mobility: cat-cow + 90/90 hips", "sets": 1, "reps": 8, "weight_kg": None, "rir": 5},
)


def block_for(month: int, phase: str) -> StrengthBlock:
    """Winter/base: strength; March-April or build in winter: convert to power; summer, build/specific, taper: maintain."""
    if month in (5, 6, 7, 8, 9) or phase in ("specific", "taper"):
        return MAINTENANCE
    if month in (3, 4) or phase == "build":
        return POWER
    return STRENGTH


KINDS = ("heavy_legs", "upper_core", "full_body")
KIND_TITLES = {"heavy_legs": "heavy legs", "upper_core": "upper and core", "full_body": "full body"}
KIND_EXERCISES = {
    "heavy_legs": ("hip_thrust", "bulgarian_split_squat", "rdl", "core_plank"),
    "upper_core": ("db_bench", "db_ohp", "lateral_raise", "db_row", "core_plank"),
    "full_body": ("hip_thrust", "db_bench", "db_row", "rdl"),
}
_LEG_WORDS = ("squat", "lunge", "deadlift", "hip", "bridge", "glute", "squat", "rdl", "thrust")
_UPPER_WORDS = ("press", "push-up", "pull-up", "raise", "bench", "press", "row", "plank")


def infer_kind(exercises: list[str]) -> str | None:
    """Strength kind from exercise names (if not recorded): legs only / upper only / both."""
    low = [e.lower() for e in exercises]
    legs = any(any(w in e for w in _LEG_WORDS) for e in low)
    upper = any(any(w in e for w in _UPPER_WORDS) for e in low)
    return "full_body" if legs and upper else "heavy_legs" if legs else "upper_core" if upper else None


def _circuit(states: list[StrengthState], week_parity: int) -> list[dict]:
    """Full body: EMOM (even week) or AMRAP; about 60 % of working weight, at least 3 reps in reserve."""
    by_id = {st.id: st for st in states}

    def w(i: str) -> float | None:
        st = by_id.get(i)
        return round(st.working_weight_kg * 0.6 / 2.5) * 2.5 or None if st and st.working_weight_kg else None

    moves = [("hip_thrust", "5 hip thrusts"), ("db_bench", "5 dumbbell presses"), ("db_row", "6 dumbbell rows per side")]
    if week_parity % 2 == 0:
        return [{"exercise": "EMOM 12 min: " + " → ".join(f"{m[1]}" for m in moves) + " (one exercise per minute)",
                 "sets": 4, "reps": 3, "weight_kg": None, "rir": 3, "format": "emom"}]
    return [{"exercise": "AMRAP 12 min: " + ", ".join(m[1] for m in moves) + ": as many rounds as possible, not to failure",
             "sets": 1, "reps": 1, "weight_kg": None, "rir": 3, "format": "amrap"}]


def session_plan(states: list[StrengthState], block: StrengthBlock, *, adaptation: bool = False,
                 kind: str | None = None, week: int = 0) -> list[dict]:
    if kind == "full_body":
        return _circuit(states, week) + [dict(x) for x in MOBILITY]
    if kind in KIND_EXERCISES:
        keep = KIND_EXERCISES[kind]
        order = {k: i for i, k in enumerate(keep)}
        states = sorted((st for st in states if st.id in order), key=lambda st: order[st.id])
    plan = []
    for st in states:
        wt = round(st.working_weight_kg * block.load_pct / 2.5) * 2.5 if st.working_weight_kg else None
        plan.append({"exercise": st.exercise, "sets": 2 if adaptation else max(2, st.sets + block.sets_delta),
                     "reps": block.reps or st.reps, "weight_kg": wt or None,
                     "rir": max(3, block.rir) if adaptation else block.rir, "rest_min": block.rest_min})
    extras = [] if adaptation or kind in KIND_EXERCISES else [dict(x) for x in block.extras]
    return plan + extras + [dict(x) for x in MOBILITY]


def _mean_rir(session: StrengthSession, exercise: str) -> float | None:
    rirs = [x.rir for x in session.sets if x.exercise == exercise and x.rir is not None]
    return mean(rirs) if rirs else None


def progress(state: StrengthState, session: StrengthSession, on: date,
             block: StrengthBlock = STRENGTH, history: list[StrengthSession] | None = None) -> tuple[StrengthState, str]:
    """Strength block: all sets done with RIR>=1 (or RPE<=8) gives +step; two failures (different days) in a row give
    -10 %. Power/maintenance blocks have lower volume by plan: only the date is recorded, weights are untouched.
    The day's rating is idempotent: a repeated call the same day (sets arrive one by one) starts from the state
    before the first rating. Fewer sets than planned with full reps is "partial" (not a failure)."""
    done = [s for s in session.sets if s.exercise == state.exercise]
    if not done:
        return state, "not_performed"
    base = state
    if state.last_date == on and state.day_base_weight_kg is not None:
        base = state.model_copy(update={"working_weight_kg": state.day_base_weight_kg,
                                        "stalls": state.day_base_stalls or 0})
    new = base.model_copy(update={"last_date": on, "day_base_weight_kg": base.working_weight_kg,
                                  "day_base_stalls": base.stalls})
    if not block.progresses:
        return new, "hold"
    reps_ok = all(s.reps >= base.reps for s in done)
    easy = all((s.rir is None or s.rir >= 1) for s in done) and (session.rpe is None or session.rpe <= 8) \
        and session.effort != "max"
    top_weight = max((s.weight_kg or 0) for s in done)
    if top_weight and top_weight != base.working_weight_kg:
        new.working_weight_kg = top_weight
    if reps_ok and len(done) < base.sets:
        return new, "partial"
    cur = _mean_rir(session, state.exercise)
    if cur is not None:  # RIR recorded: compare with the block target; "stable" means several sessions in a row
        th = methodology.thresholds("strength")
        need = int(th.get("rir_stable_sessions", 2))
        prev = sorted((h for h in (history or []) if h.date < on and _mean_rir(h, state.exercise) is not None),
                      key=lambda h: h.date)[-(need - 1):]
        rirs = [*(_mean_rir(h, state.exercise) for h in prev), cur]
        if len(rirs) >= need and reps_ok and base.increment_kg > 0 and all(
                r >= block.rir + th.get("rir_above_target", 1) for r in rirs):
            new.working_weight_kg = round(new.working_weight_kg + base.increment_kg, 1)
            new.stalls = 0
            return new, "increase"
        if len(rirs) >= need and all(r < block.rir - 1 for r in rirs):
            new.working_weight_kg = round(new.working_weight_kg * (1 - th.get("low_rir_decrease_pct", 0.05)) / 0.5) * 0.5
            new.stalls = 0
            return new, "rir_low_decrease"
        return new, "hold" if reps_ok else "stall"
    if reps_ok and easy and base.increment_kg > 0:
        new.working_weight_kg = round(new.working_weight_kg + base.increment_kg, 1)
        new.stalls = 0
        return new, "increase"
    if not reps_ok:
        new.stalls += 1
        if new.stalls >= 2:
            new.working_weight_kg = round(new.working_weight_kg * 0.9, 1)
            new.stalls = 0
            return new, "deload"
        return new, "stall"
    return new, "hold"


def week_kinds(n: int, heavy_ok: bool) -> list[str]:
    """Strength kinds for the week by count: heavy legs (if block/phase allow) -> upper and core -> full body."""
    first = "heavy_legs" if heavy_ok else "full_body"
    return {0: [], 1: [first], 2: [first, "upper_core"]}.get(n, [first, "upper_core", "full_body"] + ["upper_core"] * (n - 3))[:n]
