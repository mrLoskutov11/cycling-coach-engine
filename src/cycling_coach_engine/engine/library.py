"""Library of structured workouts.

Everything is a fraction of canonical FTP. Level is the progression step for a type; scale adapts to
eFTP / fatigue (work intervals only).
"""

from __future__ import annotations

from dataclasses import dataclass

from cycling_coach_engine.domain.enums import Discipline, WorkoutType
from cycling_coach_engine.domain.workout import Repeat, Step, Workout

ZONES: dict[str, tuple[float, float]] = {
    "recovery": (0.45, 0.55),
    "z2": (0.65, 0.72),
    "z2_low": (0.60, 0.68),
    "tempo": (0.78, 0.86),
    "sweet_spot": (0.88, 0.93),
    "threshold": (0.95, 1.00),
    "vo2": (1.10, 1.18),
    "anaerobic": (1.25, 1.40),
    "sprint": (1.60, 2.00),
    "rest": (0.45, 0.55),
}

# (reps, work, rest) in seconds by level
PROGRESSIONS: dict[WorkoutType, list[tuple[int, int, int]]] = {
    WorkoutType.VO2MAX: [(4, 180, 180), (5, 180, 180), (6, 180, 180), (5, 240, 240), (6, 240, 240), (5, 300, 240)],
    WorkoutType.THRESHOLD: [(3, 480, 240), (3, 600, 300), (2, 900, 300), (3, 720, 300), (2, 1200, 300), (3, 900, 300)],
    WorkoutType.SWEET_SPOT: [(3, 600, 300), (3, 720, 300), (3, 900, 300), (2, 1500, 300), (3, 1200, 300)],  # work never decreases
    WorkoutType.TEMPO: [(2, 900, 300), (2, 1200, 300), (3, 1200, 300), (2, 1800, 300)],
    WorkoutType.ANAEROBIC: [(6, 60, 240), (8, 60, 240), (6, 90, 270), (8, 90, 270)],
    WorkoutType.SPRINT: [(6, 15, 285), (8, 15, 285), (6, 20, 280), (8, 20, 280)],
    WorkoutType.RACE_SPECIFIC: [(3, 480, 300), (3, 600, 300), (4, 600, 300), (3, 840, 300)],
}

MAX_LEVEL = {k: len(v) for k, v in PROGRESSIONS.items()}

WU_S = 12 * 60
CD_S = 8 * 60

TITLES = {
    WorkoutType.RECOVERY: "Recovery",
    WorkoutType.ENDURANCE: "Z2 endurance",
    WorkoutType.TEMPO: "Tempo",
    WorkoutType.SWEET_SPOT: "Sweet Spot",
    WorkoutType.THRESHOLD: "Threshold",
    WorkoutType.VO2MAX: "VO2max",
    WorkoutType.ANAEROBIC: "High-intensity intervals",
    WorkoutType.SPRINT: "Sprints",
    WorkoutType.LONG_RIDE: "Long ride",
    WorkoutType.RACE_SPECIFIC: "Over-under threshold intervals",
    WorkoutType.STRENGTH: "Strength",
    WorkoutType.RACE: "Event",
}

OBJECTIVES = {
    WorkoutType.RECOVERY: "Active recovery, minimal load",
    WorkoutType.ENDURANCE: "Aerobic endurance and manageable volume",
    WorkoutType.TEMPO: "Muscular endurance at tempo",
    WorkoutType.SWEET_SPOT: "Work near threshold",
    WorkoutType.THRESHOLD: "Work at FTP",
    WorkoutType.VO2MAX: "Aerobic power development",
    WorkoutType.ANAEROBIC: "High-intensity intervals",
    WorkoutType.SPRINT: "Neuromuscular power",
    WorkoutType.LONG_RIDE: "Long aerobic endurance, fuelling on the move",
    WorkoutType.RACE_SPECIFIC: "Variable work around threshold",
    WorkoutType.STRENGTH: "Strength development and muscle maintenance",
    WorkoutType.RACE: "Event",
}


@dataclass
class BuildRequest:
    kind: WorkoutType
    duration_min: int
    level: int = 1
    scale: float = 1.0
    discipline: Discipline = Discipline.ANY
    outdoor: bool = False
    variant: str = ""  # structure within a type (engine/variety); empty means the base one


def _warmup() -> Step:
    return Step(duration_s=WU_S, power_low=0.50, power_high=0.72, kind="ramp", text="Warm-up")


def _cooldown() -> Step:
    return Step(duration_s=CD_S, power_low=0.60, power_high=0.45, kind="ramp", text="Cool-down")


def _steady(sec: int, zone: str, text: str | None = None, work: bool = False, scale: float = 1.0) -> Step:
    lo, hi = ZONES[zone]
    if work:
        lo, hi = lo * scale, hi * scale
    return Step(duration_s=max(1, int(sec)), power_low=round(lo, 3), power_high=round(hi, 3), text=text, work=work)


def _fit(kind: WorkoutType, level: int, avail: int, variant: str) -> tuple[int, int, int]:
    """(reps, work, rest) of the level fitted into the window."""
    reps, on_s, off_s = PROGRESSIONS[kind][level - 1]
    # reduce reps to fit the time, minimum 2 (sprint/anaerobic: 3)
    min_reps = 3 if kind in (WorkoutType.SPRINT, WorkoutType.ANAEROBIC) else 2
    while reps > min_reps and reps * (on_s + off_s) > avail:
        reps -= 1
    if avail < reps * 60:
        return reps, 0, off_s
    # At the minimum repeat count reduce work duration as well; never exceed the requested window.
    max_on = (avail - reps * off_s) // reps
    if max_on < 1:
        off_s = max(0, avail // (2 * reps))
        max_on = (avail - reps * off_s) // reps
    if on_s > max_on:
        on_s = max(1, max_on)
    if variant == "broken" and kind in (WorkoutType.SWEET_SPOT, WorkoutType.THRESHOLD, WorkoutType.VO2MAX):
        # Shorter uninterrupted work, unchanged peaks and rest per repeat. Never add work to fit a window.
        original_work = reps * on_s
        on_s = max(60, on_s // 2)
        reps = max(1, min(reps * 2, avail // (on_s + off_s), original_work // on_s))
    return reps, on_s, off_s


def build(req: BuildRequest) -> Workout:
    kind = req.kind
    dur_s = max(20 * 60, req.duration_min * 60)
    title = TITLES.get(kind, kind.value)
    base = dict(name=title, kind=kind, objective=OBJECTIVES.get(kind, ""),
                training_level=min(max(req.level, 1), MAX_LEVEL[kind]) if kind in MAX_LEVEL else None)

    if kind == WorkoutType.STRENGTH:
        return Workout(**base, planned_duration_s=dur_s, indoor_ok=True, outdoor_ok=False)

    if kind == WorkoutType.RACE:
        return Workout(**base, items=[Step(duration_s=dur_s, power_low=0.75, power_high=0.90, kind="freeride",
                                           text="Event")], indoor_ok=False)

    if kind in (WorkoutType.RECOVERY, WorkoutType.ENDURANCE, WorkoutType.LONG_RIDE):
        zone = "recovery" if kind == WorkoutType.RECOVERY else ("z2_low" if kind == WorkoutType.LONG_RIDE else "z2")
        wu = 10 * 60 if kind != WorkoutType.RECOVERY else 5 * 60
        cd = 5 * 60
        main = dur_s - wu - cd
        items: list[Step | Repeat] = [
            Step(duration_s=wu, power_low=0.50, power_high=ZONES[zone][0], kind="ramp", text="Warm-up"),
        ]
        if req.variant == "waves" and main >= 600:
            # Low-amplitude endurance waves; no hidden tempo or sprint workload.
            powers = (.60, .64, .68, .64) if kind == WorkoutType.LONG_RIDE else (.62, .66, .70, .66)
            remaining, i = main, 0
            while remaining:
                sec = min(180, remaining)
                p = powers[i % len(powers)]
                items.append(Step(duration_s=sec, power_low=p, power_high=p,
                                  text="Aerobic wave: easy, no surges, free cadence"))
                remaining -= sec
                i += 1
            base["name"] = f"{title}: aerobic waves"
        elif req.variant in ("steps", "segments") and main >= 600:
            powers = (.62, .66, .70, .66) if req.variant == "steps" else (.68, .60, .68, .60, .68)
            if kind == WorkoutType.LONG_RIDE:
                powers = tuple(min(p, .68) for p in powers)
            lengths = [main // len(powers)] * len(powers)
            lengths[-1] += main - sum(lengths)
            items += [Step(duration_s=sec, power_low=p, power_high=p,
                           text="Easy, conversational effort; free cadence")
                      for sec, p in zip(lengths, powers, strict=True)]
            base["name"] = f"{title}: " + ("smooth steps" if req.variant == "steps" else "easy blocks")
        elif req.variant == "free" and kind == WorkoutType.ENDURANCE:
            items.append(Step(duration_s=main, kind="freeride", power_low=.60, power_high=.68,
                              text="Free and easy, no accelerations; power is a guide, not ERG"))
            base["name"] = f"{title}: free riding"
        elif kind == WorkoutType.LONG_RIDE and req.outdoor:
            items.append(_steady(main, zone, "Steady Z2, eat every 30-40 min"))
        elif kind == WorkoutType.ENDURANCE and req.variant == "tempo_blocks" and main >= 40 * 60 \
                and main - 3 * (240 + 180) >= 10 * 60:
            # Z2 with three tempo blocks (4 min tempo / 3 min Z2) in the middle
            base["name"] = f"{title} with tempo blocks"
            base["objective"] = "Aerobic endurance with tempo work"
            rest = main - 3 * (240 + 180)
            first = rest // 2
            items.append(_steady(first, zone, "Steady Z2"))
            items.append(Repeat(count=3, steps=[_steady(240, "tempo", "Tempo, hold steady", work=True),
                                                _steady(180, "z2", "Z2 rest")]))
            items.append(_steady(rest - first, zone, "Steady Z2"))
        elif kind == WorkoutType.ENDURANCE and req.variant == "cadence" and main - CADENCE_BLOCK_S >= 10 * 60:
            items += _cadence_main(main, zone)
            base["name"] = f"{title} with cadence work"
        elif kind == WorkoutType.ENDURANCE and main >= 50 * 60:
            # split into blocks with cadence cues
            half = main // 2
            items.append(_steady(half, zone, "Steady Z2"))
            items.append(_steady(main - half, zone, "Z2, free cadence 85-95"))
        else:
            items.append(_steady(main, zone, "Steady, no surges"))
        items.append(Step(duration_s=cd, power_low=ZONES[zone][0], power_high=0.45, kind="ramp", text="Cool-down"))
        return Workout(**base, items=items, indoor_ok=kind != WorkoutType.LONG_RIDE or req.duration_min <= 180,
                       outdoor_ok=True)

    level = min(max(req.level, 1), len(PROGRESSIONS[kind]))
    avail = dur_s - WU_S - CD_S
    # A short window cuts reps, so long intervals of a high level could give less work than the level below.
    # Take the dose with more work from levels up to the current one; no new doses are invented.
    reps, on_s, off_s = max((_fit(kind, lv, avail, req.variant) for lv in range(1, level + 1)),
                            key=lambda x: (x[0] * x[1], x[1]))
    if avail < reps * 60:
        return Workout(**base, items=[_steady(dur_s, "recovery", "Short window: easy work instead of intervals")])
    zone = {
        WorkoutType.VO2MAX: "vo2",
        WorkoutType.THRESHOLD: "threshold",
        WorkoutType.SWEET_SPOT: "sweet_spot",
        WorkoutType.TEMPO: "tempo",
        WorkoutType.ANAEROBIC: "anaerobic",
        WorkoutType.SPRINT: "sprint",
        WorkoutType.RACE_SPECIFIC: "threshold",
    }[kind]
    work_text = {
        WorkoutType.VO2MAX: "Hard and steady, cadence 95+",
        WorkoutType.SPRINT: "Fast, power on target",
        WorkoutType.ANAEROBIC: "High power on target",
    }.get(kind, "Steady on target")
    rest_zone = "z2_low" if kind in (WorkoutType.TEMPO, WorkoutType.SWEET_SPOT, WorkoutType.THRESHOLD) else "recovery"

    if (kind == WorkoutType.VO2MAX and req.variant == "short"
            and avail >= 2 * 6 * (SHORT_ON_S + SHORT_OFF_S) + SHORT_SET_REST_S):
        return _vo2_short(base, title, dur_s, reps * on_s, req.scale)

    if req.variant == "pyramid" and kind in (WorkoutType.VO2MAX, WorkoutType.THRESHOLD, WorkoutType.SWEET_SPOT):
        # Same work seconds and peaks as classic; vary bout length, retain recovery ratio.
        # Symmetric shorter-to-longer bouts; a different dose shape, not a claim of physiological equivalence.
        count = max(4, reps + 1)
        weights = [1 + min(i, count - 1 - i) * .25 for i in range(count)]
        total_work = reps * on_s
        lengths = [int(total_work * weight / sum(weights)) for weight in weights]
        lengths[-1] += total_work - sum(lengths)
        total_rest = reps * off_s
        rests = [total_rest // count] * count
        rests[-1] += total_rest - sum(rests)
        body = []
        for sec, rest in zip(lengths, rests, strict=True):
            body.append(_steady(sec, zone, "Pyramid: steady on target", work=True, scale=req.scale))
            if rest:
                body.append(_steady(rest, rest_zone, "Easy recovery"))
        filler = dur_s - WU_S - CD_S - sum(s.duration_s for s in body)
        if filler:
            body.append(_steady(filler, "z2", "Z2 after the pyramid"))
        base["name"] = f"{title}: pyramid " + "–".join(_fmt(sec) for sec in lengths)
        return Workout(**base, items=[_warmup(), *body, _cooldown()])

    if kind == WorkoutType.THRESHOLD and req.variant == "over_under":
        # over-unders at threshold: 2 min 1.00-1.03 / 2 min 0.90-0.94; rest of the block steady at threshold
        blocks = max(1, on_s // 240)
        cycle_s = min(240, on_s)
        rem = on_s - blocks * cycle_s
        inner = [
            Step(duration_s=cycle_s // 2, power_low=round(1.00 * req.scale, 3), power_high=round(1.03 * req.scale, 3),
                 text="Over", work=True),
            Step(duration_s=cycle_s - cycle_s // 2, power_low=round(0.90 * req.scale, 3),
                 power_high=round(0.94 * req.scale, 3), text="Under", work=True),
        ]
        body: list[Step | Repeat] = []
        for i in range(reps):
            body.append(Repeat(count=blocks, steps=inner))
            if rem > 0:
                body.append(_steady(rem, "threshold", "Steady at threshold", work=True, scale=req.scale))
            if i < reps - 1:
                body.append(_steady(off_s, "recovery", "Rest"))
        used = WU_S + sum(it.duration_s for it in body) + CD_S
        if dur_s - used >= 10 * 60:  # as in the base structure: fill the window with Z2
            body.append(_steady(dur_s - used, "z2", "Z2 after the main set"))
        w = Workout(**base, items=[_warmup(), *body, _cooldown()])
        w.name = f"{title} {reps}×{_fmt(on_s)} over-under"
        return w

    if kind == WorkoutType.RACE_SPECIFIC:
        # over-unders: 2 min 1.02-1.05 / 2 min 0.88-0.92 inside a work block
        blocks = max(1, on_s // 240)
        cycle_s = min(240, on_s)
        rem = on_s - blocks * cycle_s
        inner = [
            Step(duration_s=cycle_s // 2, power_low=round(1.02 * req.scale, 3), power_high=round(1.06 * req.scale, 3),
                 text="Over", work=True),
            Step(duration_s=cycle_s - cycle_s // 2, power_low=round(0.88 * req.scale, 3), power_high=round(0.92 * req.scale, 3),
                 text="Under", work=True),
        ]
        body: list[Step | Repeat] = []
        for i in range(reps):
            body.append(Repeat(count=blocks, steps=inner))
            if rem > 0:
                body.append(_steady(rem, "threshold", "Steady at threshold", work=True, scale=req.scale))
            if i < reps - 1:
                body.append(_steady(off_s, "recovery", "Rest"))
        items = [_warmup(), *body, _cooldown()]
    else:
        work = [_steady(on_s, zone, work_text, work=True, scale=req.scale)]
        if kind == WorkoutType.SWEET_SPOT and req.variant == "progressive" and on_s >= 6 * 60:
            # ladder: first third at tempo, then Sweet Spot; load not above the base
            work = [_steady(on_s // 3, "tempo", "Tempo, build", work=True, scale=req.scale),
                    _steady(on_s - on_s // 3, zone, "Sweet Spot", work=True, scale=req.scale)]
        if kind == WorkoutType.SWEET_SPOT and req.variant == "waves":
            lengths = [on_s // 3, on_s // 3, on_s - 2 * (on_s // 3)]
            work = [Step(duration_s=sec, power_low=round(p * req.scale, 3),
                         power_high=round(p * req.scale, 3), work=True, text="Sweet Spot wave, no surges")
                    for sec, p in zip(lengths, (.88, .93, .90), strict=True) if sec > 0]
        rep = Repeat(count=reps, steps=[*work, _steady(off_s, rest_zone, "Rest")])
        items = [_warmup(), rep]
        used = WU_S + rep.duration_s + CD_S
        filler = dur_s - used
        if filler >= 10 * 60:
            items.append(_steady(filler, "z2", "Z2 after the main set"))
        items.append(_cooldown())

    w = Workout(**base, items=items)
    w.name = f"{title} {reps}×{_fmt(on_s)}" + (" ladder" if len(rep_work_steps(items)) > 1 else "")
    if req.variant == "waves":
        w.name = f"{title} {reps}x{_fmt(on_s)}: waves"
    return w


def rep_work_steps(items: list) -> list[Step]:
    """Work steps of the first rep (used for the "ladder" name)."""
    rep = next((it for it in items if isinstance(it, Repeat)), None)
    return [st for st in rep.steps if st.work] if rep else []


CADENCE_BLOCK_S = 4 * (180 + 180)  # 4 x (3' cadence 100-105 / 3' cadence 70-75), Z2 power
SHORT_VO2 = (1.15, 1.20)  # 30/15: shorter effort, slightly more power, same work time as base
SHORT_ON_S, SHORT_OFF_S, SHORT_SET_REST_S = 30, 15, 180


def _cadence_main(main: int, zone: str) -> list[Step | Repeat]:
    """Z2 with cadence work: power and load as steady Z2, only cadence changes."""
    rest = main - CADENCE_BLOCK_S
    first = rest // 2
    drills = Repeat(count=4, steps=[_steady(180, zone, "Z2, cadence 100-105 rpm"),
                                    _steady(180, zone, "Z2, cadence 70-75 rpm only if comfortable; otherwise free")])
    return [_steady(first, zone, "Steady Z2"), drills, _steady(rest - first, zone, "Steady Z2")]


def _vo2_short(base: dict, title: str, dur_s: int, work_s: int, scale: float) -> Workout:
    """Short VO2max intervals: 30/15 sets with the same work time as the base structure."""
    avail = dur_s - WU_S - CD_S
    sets = 3 if work_s >= 18 * SHORT_ON_S else 2
    if sets == 3 and avail < 3 * 6 * (SHORT_ON_S + SHORT_OFF_S) + 2 * SHORT_SET_REST_S:
        sets = 2
    per_set = max(6, min(13, work_s // SHORT_ON_S // sets))
    while sets * per_set * (SHORT_ON_S + SHORT_OFF_S) + (sets - 1) * SHORT_SET_REST_S > avail and per_set > 6:
        per_set -= 1
    lo, hi = SHORT_VO2
    inner = [Step(duration_s=SHORT_ON_S, power_low=round(lo * scale, 3), power_high=round(hi * scale, 3),
                  text="30 s hard", work=True), _steady(SHORT_OFF_S, "recovery", "15 s easy")]
    body: list[Step | Repeat] = []
    for i in range(sets):
        body.append(Repeat(count=per_set, steps=inner))
        if i < sets - 1:
            body.append(_steady(SHORT_SET_REST_S, "recovery", "Rest between sets"))
    used = WU_S + sum(it.duration_s for it in body) + CD_S
    if dur_s - used >= 10 * 60:
        body.append(_steady(dur_s - used, "z2", "Z2 after the main set"))
    return Workout(**{**base, "name": f"{title} {sets}×({per_set}×30/15)"}, items=[_warmup(), *body, _cooldown()])


def _fmt(sec: int) -> str:
    if sec < 60:
        return f"{sec}s"
    if sec % 60 == 0:
        return f"{sec // 60}′"
    return f"{sec / 60:.1f}′"


def min_duration_min(kind: WorkoutType) -> int:
    if kind in PROGRESSIONS:
        reps, on_s, off_s = PROGRESSIONS[kind][0]
        min_reps = 3 if kind in (WorkoutType.SPRINT, WorkoutType.ANAEROBIC) else 2
        return (WU_S + CD_S + min_reps * (on_s + off_s)) // 60
    return 30

