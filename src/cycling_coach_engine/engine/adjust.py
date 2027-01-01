"""Week adjustments: missed and displaced key sessions, unplanned load."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import INTENSITY_TYPES, Outcome, Slot, TrainingPlanType, Venue, WorkoutType
from cycling_coach_engine.domain.models import Activity, ActivityAnalysis, PlannedWorkout, WeeklyPlan, new_id
from cycling_coach_engine.domain.workout import Workout
from cycling_coach_engine.engine import library, memory, plan_actual, planning_policy, response, season
from cycling_coach_engine.engine.analysis import is_ride as analysis_is_ride
from cycling_coach_engine.engine.context import PlanningContext, resolve_day
from cycling_coach_engine.engine.recovery import active_health, assess
from cycling_coach_engine.engine.safety import constrain, enforce_plan
from cycling_coach_engine.engine.stimulus import StimulusPolicy, actual_keys, key_stimulus, recovery_blocked, remaining_keys
from cycling_coach_engine.engine.weekly import MOVED_PREFIX, ext_id
from cycling_coach_engine.engine.workout_facts import data_confidence


@dataclass(frozen=True)
class LoadPolicy:
    """Reaction thresholds for unplanned load; values come from the `unplanned_load` threshold section."""

    significant_unplanned_tss: float = 60
    significant_excess_tss: float = 50
    rest_day_significant_tss: float = 40
    shorten_excess_tss: float = 80
    second_day_excess_tss: float = 150
    hard_if: float = 0.85
    easy_if: float = 0.75
    acute_7d_ratio_high: float = 1.3
    acute_14d_ratio_high: float = 1.2
    form_fatigued: float = -20
    form_replace: float = -30
    key_shorten_factor: float = 0.75
    long_shorten_factor: float = 0.7
    endurance_shorten_factor: float = 0.75
    endurance_replace_factor: float = 0.5

    @classmethod
    def load(cls) -> LoadPolicy:
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in methodology.thresholds("unplanned_load").items() if k in known})


# confirmed signals of poor recovery (objective wellness, how the athlete feels, illness/pain);
# acute-load flags from recovery.assess are excluded here: they are the same TSS number
RECOVERY_SIGNALS = frozenset({"hrv_low", "rhr_high", "short_sleep", "illness_systemic", "illness_mild", "alcohol",
                              "poor_sleep", "jet_lag", "life_stress", "fatigue", "injury_severe",
                              "injury_persistent", "subjective_tired", "subjective_bad"})
# one is enough: illness, serious pain, "bad" subjective rating
STRONG_SIGNALS = frozenset({"illness_systemic", "illness_mild", "injury_severe", "injury_persistent", "subjective_bad"})

KEEP, SHORTEN, REPLACE = "keep", "shorten", "replace"


@dataclass
class LoadResponse:
    action: str = KEEP
    reason_codes: list[str] = field(default_factory=list)
    factors: dict = field(default_factory=dict)
    ask_feeling: bool = False  # intensity unknown: ask the athlete how they feel


@dataclass
class AdjustResult:
    changes: list[str] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)
    touched_dates: set[date] = field(default_factory=set)
    message: str | None = None
    restructure: bool = False
    factors: dict = field(default_factory=dict)

    def merge(self, other: AdjustResult) -> None:
        self.changes += other.changes
        self.reason_codes += other.reason_codes
        self.factors |= other.factors
        self.touched_dates |= other.touched_dates
        self.message = self.message or other.message
        self.restructure = self.restructure or other.restructure


def _keys_dates(plan: WeeklyPlan) -> list[date]:
    return [d.date for d in plan.days if any(s.is_key and s.status in ("planned", "done") for s in d.sessions)]


def _move_within_focus(ctx: PlanningContext, plan: WeeklyPlan, key: PlannedWorkout) -> bool:
    from cycling_coach_engine.engine.periodization import key_quota

    origin = plan.day(key.date)
    if plan.training_plan_type == TrainingPlanType.CLASSIC and (not origin or origin.training_plan_type is None):
        return True
    ctx = replace(ctx, prefs=ctx.prefs.model_copy(update={"training_plan_type": plan.training_plan_type}))
    allowed = remaining_keys(ctx, plan.week_start, key_quota(ctx, plan.week_start, plan))
    scheduled = [s.type for day in plan.days if day.date >= ctx.today for s in day.sessions
                 if s.status == "planned" and s.type in INTENSITY_TYPES and s.id != key.id]
    return len(scheduled) < len(allowed) and scheduled.count(key.type) < allowed.count(key.type)


def redistribute_key(ctx: PlanningContext, plan: WeeklyPlan, key: PlannedWorkout, after: date) -> AdjustResult:
    """move -> shorten -> drop. Never place a key session next to another key/long one or on a rest day."""
    res = AdjustResult()
    kind = key.type
    if kind == WorkoutType.LONG_RIDE:
        return _substitute_long(ctx, plan, key, after)
    if kind in INTENSITY_TYPES and not _move_within_focus(ctx, plan, key):
        return AdjustResult(changes=[f"{key.workout.name}: not moved, it does not fit the remaining intensity of the week"],
                            reason_codes=["key_move_outside_weekly_focus"])
    need = library.min_duration_min(kind)
    keys = [k for k in _keys_dates(plan) if k != key.date]
    for day in plan.days:
        d = day.date
        if d <= after or d < ctx.today:
            continue
        if day.rest or assess(ctx, d).rest or assess(ctx, d).no_intensity or recovery_blocked(ctx, d) or any(abs((d - k).days) < 2 for k in keys):
            continue
        if d.weekday() in planning_policy.avoided_weekdays(ctx.state, d):
            continue
        if season.after_a_race(ctx.events, d) or season.before_start(ctx.events, d):
            continue
        av = resolve_day(ctx, d)
        if av.unavailable or av.tentative:
            continue
        flex = [s for s in day.sessions if s.flexible and s.status == "planned" and s.type in
                (WorkoutType.ENDURANCE, WorkoutType.RECOVERY)]
        if not flex:
            continue
        target = flex[0]
        win = av.window(target.slot) or av.best_window()
        if not win or win.max_min < need:
            continue
        minutes = max(need, min(win.max_min, key.workout.duration_min))
        same = next((x for x in (key.base_workout, key.workout) if x and x.kind == kind and x.duration_min == minutes), None)
        variant = key.variant if same or key.variant != "control" else "classic"
        w = same or plan_actual.build_personal(ctx, kind, minutes, variant=variant)
        new = target.model_copy(update={"workout": w, "base_workout": w, "is_key": True, "flexible": False,
                                        "variant": variant, "basis": key.basis, "moved_from": key.moved_from or key.date,
                                        "delivery": "pending",
                                        "reason": f"{MOVED_PREFIX} {key.date.strftime('%d.%m')}",
                                        "venue": Venue.INDOOR if win.slot == Slot.MORNING else target.venue})
        if constrain(ctx, new) != new:
            continue
        day.sessions = [new if s is target else s for s in day.sessions]
        res.changes.append(f"{key.workout.name} moved to {_weekday(d.weekday())} {d.strftime('%d.%m')}")
        res.reason_codes.append("key_moved")
        res.touched_dates.add(d)
        return res
    res.changes.append(f"{key.workout.name} dropped: no suitable day left this week")
    res.reason_codes.append("key_dropped")
    return res


_CONTENT = ("workout", "base_workout", "is_key", "flexible", "variant", "basis")  # what travels on a move


def move_session(ctx: PlanningContext, plan: WeeklyPlan, src: PlannedWorkout, to: date) -> AdjustResult:
    """Move on request: content of `src` goes to day `to` of the same week, the easy workout of `to` (if any)
    goes to the freed day. Slots, ids and dates stay in place. Refusal is a `message` with the reason and a
    `move_refused_*` code, and the plan is not changed. Weekly load does not grow: it is a swap."""
    res = AdjustResult()

    def refuse(code: str, why: str) -> AdjustResult:
        res.reason_codes.append(f"move_refused_{code}")
        res.message = why
        return res

    day = next((x for x in plan.days if x.date == to), None)
    if day is None:
        return refuse("other_week", "workouts can only be moved within the current weekly plan")
    if src.status != "planned":
        return refuse("not_planned", "this workout is already done or cancelled")
    if to == src.date:
        return refuse("same_day", "it is already on that day")
    if to < ctx.today:
        return refuse("past", "that day has passed")
    probe = src.model_copy(update={"date": to})
    if constrain(ctx, probe) != probe:
        return refuse("health", "recovery restrictions apply on the target date")
    rec = assess(ctx, to)
    if rec.rest or (rec.no_intensity and (src.is_key or src.type == WorkoutType.STRENGTH)):
        return refuse("health", "recovery restrictions apply on the target date")
    av = resolve_day(ctx, to)
    if av.unavailable:
        return refuse("unavailable", f"{_weekday(to.weekday())} is marked as busy")
    win = av.best_window()
    need = library.min_duration_min(src.type) if src.is_key else 30
    if not win or win.max_min < need:
        return refuse("no_time", f"no {need} min window on {_weekday(to.weekday())}")
    if src.type == WorkoutType.STRENGTH:
        return _move_strength(ctx, plan, src, day, win.slot, res, refuse)
    if src.is_key:
        keys = [k for k in _keys_dates(plan) if k not in (src.date, to)]
        if any(abs((to - k).days) < 2 for k in keys):
            return refuse("adjacent_key", "another key session is adjacent; two hard days in a row are not scheduled")
        if to.weekday() in planning_policy.avoided_weekdays(ctx.state, to):
            return refuse("avoid_weekday", f"key sessions are disabled on {_weekday(to.weekday())} by your settings")
    busy = [x for x in day.sessions if x.status == "planned" and x.type not in (WorkoutType.STRENGTH, WorkoutType.REST)]
    if any(x.is_key or not x.flexible for x in busy):
        return refuse("occupied", f"{_weekday(to.weekday())} already has a key session")
    src_day = next(x for x in plan.days if x.date == src.date)
    if busy:  # swap: the easy workout of day `to` moves to the freed day
        other = busy[0]
        back = other.model_copy(update={"date": src.date})
        if constrain(ctx, back) != back:
            return refuse("health", "the swap would violate restrictions on the original date")
        a = {k: getattr(src, k) for k in _CONTENT}
        b = {k: getattr(other, k) for k in _CONTENT}
        src_new = src.model_copy(update={**b, "delivery": "pending", "reason": f"{MOVED_PREFIX} {to.strftime('%d.%m')}"})
        to_new = other.model_copy(update={**a, "delivery": "pending", "moved_from": src.moved_from or src.date,
                                          "reason": f"{MOVED_PREFIX} {src.date.strftime('%d.%m')}"})
        src_day.sessions = [src_new if x is src else x for x in src_day.sessions]
        day.sessions = [to_new if x is other else x for x in day.sessions]
    else:  # day `to` is free: the workout moves as a whole, the original day becomes rest
        idx = sum(1 for x in day.sessions if x.slot == win.slot)
        moved = src.model_copy(update={"id": new_id(), "date": to, "slot": win.slot, "delivery": "pending",
                                       "moved_from": src.moved_from or src.date,
                                       "external_id": ext_id(to, win.slot, idx), "intervals_event_id": None,
                                       "reason": f"{MOVED_PREFIX} {src.date.strftime('%d.%m')}"})
        src_day.sessions = [x for x in src_day.sessions if x is not src]  # the caller removes the calendar event (not in the plan any more)
        src_day.rest = not any(x.type != WorkoutType.STRENGTH for x in src_day.sessions)
        day.sessions = [*day.sessions, moved]
        day.rest = False
    if win.max_min < src.workout.duration_min:
        res.changes.append(f"window on {_weekday(to.weekday())} is {win.max_min} min; the engine will shorten the duration")
        res.restructure = True
    res.changes.insert(0, f"{src.workout.name} moved to {_weekday(to.weekday())} {to.strftime('%d.%m')}")
    res.reason_codes.append("session_moved")
    res.touched_dates |= {src.date, to}
    return res


def strength_alternative(ctx: PlanningContext, s: PlannedWorkout) -> Workout | None:
    """Bike instead of strength: steady Z2 of the same duration indoors. Day recovery sets the limits: rest
    needed means no alternative; a duration limit shortens it; red level gives recovery instead of Z2."""
    if s.type != WorkoutType.STRENGTH or s.status != "planned":
        return None
    rec = assess(ctx, s.date)
    if rec.rest:
        return None
    minutes = min(s.workout.duration_min, rec.max_duration_min or s.workout.duration_min)
    kind = WorkoutType.RECOVERY if rec.level == "red" else WorkoutType.ENDURANCE
    w = library.build(library.BuildRequest(kind, minutes, outdoor=False))
    safe = constrain(ctx, s.model_copy(update={"workout": w, "base_workout": w}))
    return safe.workout if safe else None


def replace_with_alternative(plan: WeeklyPlan, s: PlannedWorkout, alt: Workout) -> AdjustResult:
    """Explicit athlete choice: the day's strength session is replaced by a bike alternative (same slot and id;
    strength progression is not advanced). Weekly load changes by the difference between the two."""
    res = AdjustResult()
    day = next(d for d in plan.days if d.date == s.date)
    new = s.model_copy(update={"workout": alt, "base_workout": alt, "venue": Venue.INDOOR,
                               "is_key": False, "flexible": True, "variant": "",
                               "basis": None, "delivery": "pending", "reason": "instead of strength, by your choice"})
    day.sessions = [new if x is s else x for x in day.sessions]
    day.rest = False
    res.changes.append(f"{_weekday(s.date.weekday())} {s.date:%d.%m}: strength -> {alt.name} {alt.duration_min} min")
    res.reason_codes.append("strength_replaced_by_ride")
    res.touched_dates.add(s.date)
    return res


def _move_strength(ctx: PlanningContext, plan: WeeklyPlan, src: PlannedWorkout, day, slot, res: AdjustResult,
                   refuse) -> AdjustResult:
    """Strength moves as a whole, without swapping with the ride of day `to`, under the same rules as in
    engine.weekly: not before a key or long session; on a key day only with two sessions a day."""
    to = day.date
    hard = {d.date for d in plan.days for s in d.sessions if s.status == "planned" and s.date != src.date
            and (s.is_key or s.type == WorkoutType.LONG_RIDE)}
    if to + timedelta(days=1) in hard:
        return refuse("strength_before_hard", "strength is not placed the day before a key or long session")
    if to in hard and not ctx.prefs.allow_double_days:
        return refuse("strength_on_key", "strength is not placed on a key-session day, per your settings")
    if any(s.status == "planned" and s.type == WorkoutType.STRENGTH for s in day.sessions):
        return refuse("occupied", f"{_weekday(to.weekday())} already has strength")
    src_day = next(x for x in plan.days if x.date == src.date)
    idx = sum(1 for x in day.sessions if x.slot == slot)
    moved = src.model_copy(update={"id": new_id(), "date": to, "slot": slot, "delivery": "pending",
                                   "external_id": ext_id(to, slot, idx), "intervals_event_id": None,
                                   "reason": f"{MOVED_PREFIX} {src.date.strftime('%d.%m')}"})
    src_day.sessions = [x for x in src_day.sessions if x is not src]
    src_day.rest = not src_day.sessions
    day.sessions = [*day.sessions, moved]
    day.rest = False
    res.changes.append(f"{src.workout.name} moved to {_weekday(to.weekday())} {to.strftime('%d.%m')}")
    res.reason_codes.append("session_moved")
    res.touched_dates |= {src.date, to}
    return res


def done_early(plan: WeeklyPlan, src: PlannedWorkout, on: date) -> AdjustResult:
    """The athlete did planned `src` early, on day `on`: contents of `src` and of day `on` are swapped
    (statuses stay on dates) so that `src` does not repeat. Weekly load does not grow."""
    res = AdjustResult()
    day = next((x for x in plan.days if x.date == on), None)
    other = next((x for x in (day.sessions if day else []) if x.type.is_ride), None)
    if other is None:
        res.reason_codes.append("done_early_refused_no_session")
        res.message = (f"no workout was planned on {_weekday(on.weekday())}: the ride will be counted as unplanned")
        return res
    if src.status != "planned" or src.date <= on:
        res.reason_codes.append("done_early_refused_not_ahead")
        res.message = "this workout is not planned for a later date"
        return res
    a = {k: getattr(src, k) for k in _CONTENT}
    b = {k: getattr(other, k) for k in _CONTENT}
    src_day = next(x for x in plan.days if x.date == src.date)
    src_new = src.model_copy(update={**b, "delivery": "pending", "reason": f"swap: {src.workout.name} done on {on:%d.%m}"})
    on_new = other.model_copy(update={**a, "reason": f"done early, from {src.date:%d.%m}"})
    src_day.sessions = [src_new if x is src else x for x in src_day.sessions]
    day.sessions = [on_new if x is other else x for x in day.sessions]
    res.changes.append(f"{src.workout.name} marked done on {_weekday(on.weekday())} {on:%d.%m}; "
                       f"{_weekday(src.date.weekday())} {src.date:%d.%m}: {other.workout.name}")
    res.reason_codes.append("session_done_early")
    res.touched_dates |= {src.date}
    return res


def _substitute_long(ctx: PlanningContext, plan: WeeklyPlan, key: PlannedWorkout, after: date) -> AdjustResult:
    res = AdjustResult()
    keys = [k for k in _keys_dates(plan) if k != key.date]
    for day in plan.days:
        d = day.date
        if d <= after or d < ctx.today or day.rest:
            continue
        if any(abs((d - k).days) <= 1 for k in keys):
            continue
        if season.after_a_race(ctx.events, d) or season.before_start(ctx.events, d):
            continue
        av = resolve_day(ctx, d)
        if av.unavailable or av.tentative:
            continue
        win = av.best_window([Slot.DAY])
        if not win or win.max_min < 120:
            continue
        if any(s.is_key for s in day.sessions if s.status == "planned"):
            continue
        minutes = min(key.workout.duration_min, win.max_min)
        venue = Venue.INDOOR if av.indoor_only else Venue.OUTDOOR
        w = library.build(library.BuildRequest(kind=WorkoutType.LONG_RIDE, duration_min=max(120, minutes),
                                               outdoor=venue == Venue.OUTDOOR))
        used = {s.external_id for s in day.sessions}
        idx = 0
        while ext_id(d, win.slot, idx) in used:
            idx += 1
        new = PlannedWorkout(date=d, slot=win.slot, workout=w, venue=venue, is_key=True, flexible=False,
                             external_id=ext_id(d, win.slot, idx),
                             variant="steady", moved_from=key.moved_from or key.date,
                             reason=f"long ride moved from {key.date.strftime('%d.%m')}")
        if constrain(ctx, new) != new:
            continue
        day.sessions = [s for s in day.sessions if s.slot != win.slot or s.status != "planned"] + [new]
        res.changes.append(f"Long ride moved to {_weekday(d.weekday())} {d.strftime('%d.%m')} ({new.workout.duration_min} min)")
        res.reason_codes.append("long_moved")
        res.touched_dates.add(d)
        return res
    res.changes.append("The long ride will not happen this week; volume is not made up")
    res.reason_codes.append("long_dropped")
    return res


def _excused(ctx: PlanningContext, d: date) -> bool:
    """Day on which a missed key session says nothing about the week structure: illness, break, busy day."""
    ill = any(h.kind == "illness" for h in active_health(ctx, d))
    paused = bool(ctx.state.paused_until and d <= ctx.state.paused_until)
    return ill or paused or resolve_day(ctx, d).unavailable


def handle_missed(ctx: PlanningContext, plan: WeeklyPlan, d: date, activities: list[Activity],
                  matched_ids: set[str], opaque_dates: set[date] | frozenset[date] = frozenset()) -> AdjustResult:
    """Called in the evening: planned sessions of the day without a completed activity become missed."""
    res = AdjustResult()
    if ctx.state.avoid_key_weekdays and ctx.state.avoid_key_since is None:
        ctx.state.avoid_key_since = d  # a ban from older versions was open-ended: its term counts from today
    day = plan.day(d)
    if not day:
        return res
    if (d in opaque_dates and not any(a.date == d for a in activities)
            or any(a.date == d and a.data_quality == "empty" for a in activities)):
        # there was an activity (possibly without data): not a miss
        res.reason_codes.append("missed_check_opaque_activity")
        return res
    if any(not a.analyzed and a.data_quality != "empty" for a in activities if a.date == d):
        # an activity exists but is not analysed yet: decide later (next morning)
        res.reason_codes.append("missed_check_deferred")
        return res
    gym_day = any(a.date == d and a.type in ("WeightTraining", "Workout") for a in activities)
    if gym_day:
        ctx.state.consecutive_missed_strength = 0  # strength was done (even without matching the plan): reset the miss count
    for s in day.sessions:
        if s.status != "planned" or s.id in matched_ids:
            continue
        if s.type == WorkoutType.STRENGTH and gym_day:
            s.status = "done"  # strength was done that day: the planned one is not a miss
            continue
        if s.type == WorkoutType.STRENGTH:
            s.status = "missed"
            res.changes.append("Strength missed: not rescheduled")
            res.reason_codes.append("strength_missed_drop")
            ctx.state.consecutive_missed_strength += 1
            if ctx.state.consecutive_missed_strength == planning_policy.STRENGTH_MISS_LIMIT:
                res.changes.append(f"Strength missed {planning_policy.STRENGTH_MISS_LIMIT} times in a row: not planned for now; "
                                   "log a strength session and it will be planned again")
                res.reason_codes.append("strength_paused_missed")
            continue
        s.status = "missed"
        res.touched_dates.add(d)
        if s.is_key:
            # one workout is one miss: moved copies and days when riding was impossible do not count
            counted = s.moved_from is None and not _excused(ctx, d)
            ctx.state.consecutive_missed_key += counted
            wd = d.weekday()
            if counted:
                ctx.state.missed_key_weekdays = (ctx.state.missed_key_weekdays + [wd])[-5:]
            res.reason_codes.append("key_missed")
            if counted and ctx.state.consecutive_missed_key >= 3:
                res.restructure = True
                bad = sorted(set(ctx.state.missed_key_weekdays[-3:]))
                ctx.state.avoid_key_weekdays, ctx.state.avoid_key_since = bad, d
                res.reason_codes.append("three_keys_missed_restructure")
                res.message = ("Three key sessions in a row were missed. This week structure does not fit your schedule. "
                               "Intensity goes to other days; "
                               f"{', '.join(_weekday(x) for x in bad)} will not hold key sessions for {planning_policy.AVOID_KEY_DAYS // 7} weeks.")
                ctx.state.consecutive_missed_key = 0
            sub = redistribute_key(ctx, plan, s, d)
            res.merge(sub)
        else:
            res.changes.append(f"{s.workout.name} missed: not moved, volume is not made up")
            res.reason_codes.append("z2_missed_drop")
    return res


def projected_form(ctx: PlanningContext, d: date) -> float | None:
    """TSB after day d: CTL/ATL from the last wellness record before d plus actual loads through d (EWMA 42/7).

    Does not wait for the platform to recalculate: wellness for d may not include today's activity yet.
    """
    base = next((w for w in reversed(ctx.wellness) if w.date < d and w.ctl is not None and w.atl is not None), None)
    if base is None:
        return None
    ctl, atl = base.ctl, base.atl
    day = base.date + timedelta(days=1)
    while day <= d:
        load = ctx.load_between(day, day)
        ctl += (load - ctl) / 42
        atl += (load - atl) / 7
        day += timedelta(days=1)
    return round(ctl - atl, 1)


def load_response(ctx: PlanningContext, a: Activity, excess: float, pol: LoadPolicy | None = None) -> LoadResponse:
    """Decision for the next day after significant unplanned load (pure function).

    replace (recovery) only with confirmed signals: recovery signals (wellness/subjective/illness) or deep
    accumulated fatigue (TSB). Otherwise shorten, and with known easy intensity and fresh form, keep. Low data
    confidence (no power or heart rate) is not by itself a reason to replace.
    """
    pol = pol or LoadPolicy.load()
    r = LoadResponse()
    d = a.date
    if all(x.id != a.id for x in ctx.activities):
        ctx = replace(ctx, activities=[*ctx.activities, a])
    conf = data_confidence(a)
    ctl = ctx.ctl() or 40.0
    load7 = ctx.load_between(d - timedelta(days=6), d)
    load14 = ctx.load_between(d - timedelta(days=13), d)
    ratio7 = load7 / (7 * ctl)
    ratio14 = load14 / (14 * ctl)
    form_before = ctx.form()
    form_after = projected_form(ctx, d)
    signals = sorted({f for day in (d, d + timedelta(days=1)) for f in assess(ctx, day).flags} & RECOVERY_SIGNALS)
    r.factors = {"confidence": conf, "intensity": a.intensity, "excess_tss": round(excess, 1), "ctl": ctl,
                 "load_7d": load7, "load_14d": load14, "ratio_7d": round(ratio7, 2), "ratio_14d": round(ratio14, 2),
                 "form_before": form_before, "form_after": form_after, "recovery_signals": signals}

    known = conf == "high" and a.intensity is not None
    hard = known and a.intensity >= pol.hard_if
    easy = known and a.intensity < pol.easy_if
    if conf in ("low", "none"):
        r.reason_codes.append("load_low_confidence")
        r.ask_feeling = True
    elif hard:
        r.reason_codes.append("load_intensity_hard")
    elif easy:
        r.reason_codes.append("load_intensity_easy")

    deep_fatigue = (form_before is not None and form_before < pol.form_replace) or \
        (form_after is not None and form_after < pol.form_replace and conf in ("high", "medium"))
    accumulated = ratio7 >= pol.acute_7d_ratio_high or ratio14 >= pol.acute_14d_ratio_high or \
        (form_after is not None and form_after < pol.form_fatigued)
    if signals:
        r.reason_codes.append("load_recovery_signals")
    if deep_fatigue:
        r.reason_codes.append("load_form_deep")
    elif accumulated:
        r.reason_codes.append("load_fatigue_accumulated")

    # one weak signal (short night, tiredness) does not cancel a key session: shorten, adapt_day decides in the morning
    strong = len(signals) >= 2 or bool(STRONG_SIGNALS.intersection(signals)) or any(
        h.kind in signals and h.severity >= 7 for h in active_health(ctx, d))
    if strong or deep_fatigue:
        r.action = REPLACE
    elif signals or accumulated or hard or excess >= pol.shorten_excess_tss or (not easy and excess >= pol.significant_excess_tss):
        r.action = SHORTEN
    else:
        r.action = KEEP

    # coach memory and athlete response model: personal reaction (only active, confident insights)
    # a cautious signal (poor/slow) wins over a permissive one (tolerant/fast)
    mem = memory.signal(ctx.insights, memory.KEY_AFTER_LOAD)
    rec = memory.signal(ctx.insights, response.LOAD_RECOVERY)
    if mem:
        r.factors["memory"] = memory.signal_factors(mem)
    if rec:
        r.factors["response"] = memory.signal_factors(rec)
    cautious = [c for c, s in (("memory_key_after_load_poor", mem and mem.value == memory.POOR),
                               ("response_recovery_slow", rec and rec.value == response.SLOW)) if s]
    permissive = [c for c, s in (("memory_key_after_load_tolerant", mem and mem.value == memory.TOLERANT),
                                 ("response_recovery_fast", rec and rec.value == response.FAST)) if s]
    if cautious:
        if r.action == KEEP and conf != "none":
            r.action = SHORTEN
            r.reason_codes += cautious
    elif (permissive and r.action == SHORTEN and not (hard or accumulated)
          and conf in ("high", "medium") and excess < pol.second_day_excess_tss):
        r.action = KEEP
        r.reason_codes += permissive
    r.reason_codes.append(f"load_response_{r.action}")
    return r


STIMULUS_RU = {WorkoutType.SWEET_SPOT: "Sweet Spot", WorkoutType.THRESHOLD: "threshold work",
               WorkoutType.VO2MAX: "VO2max"}



def after_key_stimulus(ctx: PlanningContext, plan: WeeklyPlan, a: Activity, planned: PlannedWorkout | None,
                       pol: StimulusPolicy | None = None) -> AdjustResult:
    """Key work done on a non-key day (Z2 ridden as Sweet Spot, unplanned intervals): the same stimulus is not
    repeated later in the week (becomes Z2 of the same duration), and another intense session on the next day
    moves further down the week (redistribute_key): never two hard days in a row."""
    res = AdjustResult()
    if not analysis_is_ride(a):
        return res
    found = key_stimulus(a, pol, planned.type if planned else None)
    if found is None:
        return res
    kind, minutes = found
    # Include the incoming activity even for callers that have not persisted it yet.
    facts = replace(ctx, activities=[x for x in ctx.activities if x.id != a.id] + [a],
                    prefs=ctx.prefs.model_copy(update={"training_plan_type": plan.training_plan_type}))
    from cycling_coach_engine.engine.periodization import key_quota

    quotas = Counter(key_quota(facts, plan.week_start, plan))
    ledger = {**actual_keys(facts), a.id: (a.date, kind)}  # the analysis of this ride may not be in ctx yet
    credited = Counter(k for d, k in ledger.values() if 0 <= (d - plan.week_start).days < 7)
    for day in sorted(plan.days, key=lambda day: day.date):
        if day.date <= a.date:
            continue
        for s in list(day.sessions):
            if s.status != "planned" or s.type not in INTENSITY_TYPES:
                continue
            blocked = recovery_blocked(facts, day.date)
            quota_used = (sum(credited.values()) >= sum(quotas.values())
                          or s.type == kind and credited[kind] >= max(1, quotas[kind]))
            if not blocked and not quota_used:
                credited[s.type] += 1
                continue
            if quota_used and "weekly_intensity_budget_used" not in res.reason_codes:
                res.reason_codes.append("weekly_intensity_budget_used")
            if not quota_used:
                res.merge(redistribute_key(facts, plan, s, day.date))
            w = library.build(library.BuildRequest(kind=WorkoutType.ENDURANCE, duration_min=s.workout.duration_min,
                                                   outdoor=s.venue == Venue.OUTDOOR))
            _swap(day, s, w, reason=f"{STIMULUS_RU[kind]} already done on {a.date.strftime('%d.%m')}",
                  is_key=False, flexible=True)
            res.changes.append(f"{_weekday(day.date.weekday())}: {s.workout.name} -> {w.name} {w.duration_min} min")
            res.touched_dates.add(day.date)
    if res.changes:
        res.reason_codes = ["key_stimulus_done", f"key_stimulus_{kind.value}", *res.reason_codes]
        res.factors["key_stimulus"] = {"type": kind.value, "minutes": minutes, "date": a.date.isoformat()}
        res.message = (f"The ride on {_weekday(a.date.weekday())} {a.date.strftime('%d.%m')} actually contained "
                       f"{STIMULUS_RU[kind]} ({minutes} min in zone), so it is not repeated: " + "; ".join(res.changes))
    return res


def after_activity(ctx: PlanningContext, plan: WeeklyPlan, a: Activity, an: ActivityAnalysis,
                   planned: PlannedWorkout | None, pol: LoadPolicy | None = None) -> AdjustResult:
    """Key stimulus outside a key day, unplanned/excess load: adjust the coming days."""
    # Enforce health here; actual-stimulus spacing and quotas have their own reconciliation below.
    # Do not apply the same physical-load response a second time through recovery.assess.
    health_ctx = replace(ctx, activities=[], analyses=[], wellness=[], garmin={}, insights=[],
                         health=[h for h in ctx.health if h.kind == "illness"])
    health_dates = enforce_plan(health_ctx, plan)
    stim = after_key_stimulus(ctx, plan, a, planned)
    res = _after_load(ctx, plan, a, an, planned, pol)
    if health_dates:
        res.touched_dates |= health_dates
        res.reason_codes.append("assignment_health_restricted")
        res.changes.append("Future sessions are limited by current recovery")
    if stim.changes:
        stim.merge(res)
        stim.message = "\n".join(x for x in (stim.message, res.message) if x)
        return stim
    return res


def _after_load(ctx: PlanningContext, plan: WeeklyPlan, a: Activity, an: ActivityAnalysis,
                planned: PlannedWorkout | None, pol: LoadPolicy | None = None) -> AdjustResult:
    pol = pol or LoadPolicy.load()
    res = AdjustResult()
    load = a.load or 0
    excess = load if planned is None else load - planned.load
    if an.outcome == Outcome.COMPLETED and planned and planned.is_key:
        ctx.state.consecutive_missed_key = 0
        ctx.state.avoid_key_weekdays = [x for x in ctx.state.avoid_key_weekdays if x != a.date.weekday()]
    if an.outcome == Outcome.COMMUTE and load < pol.significant_unplanned_tss:
        return res

    day_plan = plan.day(a.date)
    was_rest = day_plan is not None and (day_plan.rest or not day_plan.sessions)
    significant = (planned is None and load >= pol.significant_unplanned_tss) \
        or excess >= pol.significant_excess_tss or (was_rest and load >= pol.rest_day_significant_tss)
    if not significant:
        return res

    res.reason_codes.append("unplanned_load" if planned is None else "excess_load")
    lr = load_response(ctx, a, excess, pol)
    res.reason_codes += lr.reason_codes
    res.factors = lr.factors
    if lr.action == KEEP:
        return res
    days_affected = 2 if excess >= pol.second_day_excess_tss else 1
    for i in range(1, days_affected + 1):
        nd = a.date + timedelta(days=i)
        day = plan.day(nd)
        if not day:
            continue
        for s in list(day.sessions):
            if s.status != "planned" or s.type == WorkoutType.STRENGTH:
                continue
            if s.type in INTENSITY_TYPES or s.type == WorkoutType.LONG_RIDE:
                if i != 1:
                    continue
                if lr.action == REPLACE:
                    sub = redistribute_key(ctx, plan, s, nd)
                    w = library.build(library.BuildRequest(kind=WorkoutType.RECOVERY, duration_min=45))
                    _swap(day, s, w, reason="recovery after extra load", is_key=False, flexible=True)
                    res.changes.append(f"{_weekday(nd.weekday())}: {s.workout.name} -> recovery 45 min")
                    res.touched_dates.add(nd)
                    res.merge(sub)
                else:
                    w = _shortened_key(ctx, s, pol)
                    if w.duration_min >= s.workout.duration_min:
                        continue
                    _swap(day, s, w, reason="shortened after extra load", variant=_plain(s.variant))
                    res.changes.append(f"{_weekday(nd.weekday())}: {s.workout.name} shortened to {w.duration_min} min")
                    res.touched_dates.add(nd)
            elif s.type == WorkoutType.ENDURANCE:
                replace_now = i == 1 and lr.action == REPLACE
                factor = pol.endurance_replace_factor if replace_now else pol.endurance_shorten_factor
                new_min = max(30, int(s.workout.duration_min * factor))
                kind = WorkoutType.RECOVERY if replace_now else WorkoutType.ENDURANCE
                w = library.build(library.BuildRequest(kind=kind, duration_min=new_min))
                _swap(day, s, w, reason="reduced after extra load")
                res.changes.append(f"{_weekday(nd.weekday())}: {s.workout.name} -> {w.name} {new_min} min")
                res.touched_dates.add(nd)
    if res.changes:
        res.message = (f"Accounted for {'unplanned' if planned is None else 'extra'} load of "
                       f"{load:.0f} TSS: " + "; ".join(res.changes))
        if lr.ask_feeling and lr.action != REPLACE:
            res.message += (". Intensity is unknown, so the session was only shortened. "
                            "If you feel very tired, say so and it will become recovery.")
    return res


def _shortened_key(ctx: PlanningContext, s: PlannedWorkout, pol: LoadPolicy):
    if s.type == WorkoutType.LONG_RIDE:
        minutes = max(120, int(s.workout.duration_min * pol.long_shorten_factor))
        return library.build(library.BuildRequest(kind=WorkoutType.LONG_RIDE, duration_min=minutes,
                                                  outdoor=s.venue == Venue.OUTDOOR))
    minutes = max(library.min_duration_min(s.type), int(s.workout.duration_min * pol.key_shorten_factor))
    level = max(1, ctx.state.levels.get(s.type.value, 1) - 1)
    return plan_actual.build_personal(ctx, s.type, minutes, level=level, variant=_plain(s.variant))


def _plain(variant: str) -> str:
    """A shortened re-test is no longer a re-test."""
    return "classic" if variant == "control" else variant


def _swap(day, s: PlannedWorkout, w, reason: str, **upd) -> None:
    # base_workout is the version morning adapt_day starts from; without updating it the old workout would return
    new = s.model_copy(update={"workout": w, "base_workout": w, "delivery": "pending", "reason": reason, **upd})
    day.sessions = [new if x is s else x for x in day.sessions]


def _weekday(wd: int) -> str:
    return ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][wd]


def relevel_next(ctx: PlanningContext, plan: WeeklyPlan, kind: WorkoutType, after: date) -> AdjustResult:
    """New level after feedback goes into the next planned session of the same type this week: same duration and
    variant, different level. Otherwise "the next one will be easier" would only apply to a new week."""
    res = AdjustResult()
    level = ctx.state.levels.get(kind.value, 1)
    for day in plan.days:
        s = next((x for x in day.sessions if day.date > after and x.status == "planned" and x.type == kind), None)
        if s is None:
            continue
        if s.workout.training_level in (None, level):
            return res  # an old session without a recorded level, or already at it: leave it
        if s.variant == "control":
            continue  # a re-test must stay exactly as before
        w = plan_actual.build_personal(ctx, kind, s.workout.duration_min, level=level, variant=s.variant,
                                       outdoor=s.venue == Venue.OUTDOOR)
        candidate = s.model_copy(update={"workout": w, "base_workout": w})
        if constrain(ctx, candidate) != candidate:
            continue
        res.changes.append(f"{_weekday(day.date.weekday())} {day.date:%d.%m}: {s.workout.name} → {w.name}")
        res.reason_codes.append("feedback_relevel")
        res.touched_dates.add(day.date)
        _swap(day, s, w, f"level {s.workout.training_level} -> {level} based on previous sessions")
        return res
    return res
