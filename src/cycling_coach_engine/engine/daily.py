"""Daily adjustment: does not rebuild the week, only the current day.

Order: red flags -> availability -> recovery (amber) -> weather/indoor.
A displaced key session is handled by adjust.redistribute_key.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from cycling_coach_engine.domain.enums import INTENSITY_TYPES, Slot, TrainingPlanType, Venue, WorkoutType
from cycling_coach_engine.domain.models import DayPlan, HealthEntry, PlannedWorkout, WeeklyPlan
from cycling_coach_engine.engine import library, memory, plan_actual, response
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.context import PlanningContext, resolve_day
from cycling_coach_engine.engine.recovery import AMBER, RED, RecoveryStatus, assess, needs_subjective_check
from cycling_coach_engine.engine.weather_rules import OutdoorVerdict, best_start, outdoor_verdict


@dataclass
class DailyDecision:
    date: date
    sessions: list[PlannedWorkout]
    changed: bool
    reason_codes: list[str] = field(default_factory=list)
    explanation: list[str] = field(default_factory=list)
    alternative: str | None = None
    weather: OutdoorVerdict | None = None
    recovery: RecoveryStatus | None = None
    displaced_key: PlannedWorkout | None = None
    medical_advice: bool = False
    ask_subjective: bool = False
    factors: dict = field(default_factory=dict)


def _rebuild(ctx: PlanningContext, s: PlannedWorkout, kind: WorkoutType, minutes: int, scale: float = 1.0,
             venue: Venue | None = None, variant_override: str | None = None) -> PlannedWorkout:
    venue = venue or s.venue
    variant = variant_override if variant_override is not None else s.variant if kind == s.workout.kind else ""
    if variant == "control":  # re-test: same structure, otherwise there is nothing to compare with
        if minutes == s.workout.duration_min:
            w = plan_actual.soften(s.workout, scale / (ctx.state.target_scale or 1.0))
            return s.model_copy(update={"workout": w, "venue": venue, "delivery": "pending"})
        variant = "classic"  # the test does not fit another duration: a regular session, not a "test"
        s = s.model_copy(update={"variant": variant})
    w = plan_actual.build_personal(ctx, kind, minutes, outdoor=venue == Venue.OUTDOOR, variant=variant, scale=scale)
    return s.model_copy(update={"workout": w, "venue": venue, "is_key": kind.is_key and s.is_key,
                                "delivery": "pending"})


def adapt_day(ctx: PlanningContext, day: DayPlan, *, plan_type: TrainingPlanType | None = None,
              plan: WeeklyPlan | None = None) -> DailyDecision:
    mode = day.training_plan_type or plan_type
    if mode is not None and mode != ctx.prefs.training_plan_type:
        ctx = replace(ctx, prefs=ctx.prefs.model_copy(update={"training_plan_type": mode}))
    d = day.date
    rec = assess(ctx, d)
    av = resolve_day(ctx, d)
    codes: list[str] = []
    factors: dict = {"memory": []}
    expl: list[str] = []
    out: list[PlannedWorkout] = []
    displaced: PlannedWorkout | None = None
    weather: OutdoorVerdict | None = None
    alternative: str | None = None
    fc = ctx.forecasts.get(d)

    from cycling_coach_engine.engine.periodization import key_quota
    from cycling_coach_engine.engine.stimulus import actual_keys, awaiting_review

    hard_dates = [on for on, _ in actual_keys(ctx).values()]
    monday = d - timedelta(days=d.weekday())
    completed_keys = sum(monday <= on <= d for on in hard_dates)
    budget_used = False
    if completed_keys:
        budget_used = completed_keys >= len(key_quota(ctx, monday, plan))

    ridden = {s.id for s in day.sessions if awaiting_review(ctx, s)}
    todo = [s for s in day.sessions if s.status == "planned" and s.id not in ridden]
    kept_done = [s for s in day.sessions if s.status != "planned" or s.id in ridden]

    if rec.rest and todo:
        codes.append("red_flag_rest")
        expl.append("Rest today: " + "; ".join(rec.reasons))
        displaced = next((s for s in todo if s.is_key and s.type != WorkoutType.LONG_RIDE), None)
        return DailyDecision(d, kept_done, True, codes, expl, "an easy walk, sleep, water",
                             None, rec, displaced, rec.medical_advice)

    if av.unavailable and todo:
        codes.append("unavailable")
        expl.append("No time for training today" + (f" ({', '.join(av.reasons)})" if av.reasons else ""))
        displaced = next((s for s in todo if s.is_key), None)
        return DailyDecision(d, kept_done, True, codes, expl, None, None, rec, displaced)

    for s in todo:
        if s.type == WorkoutType.STRENGTH and (rec.no_intensity or rec.level == RED):
            codes.append("assignment_health_restricted")
            expl.append("Strength cancelled because of recovery restrictions")
            continue
        previous_workout = s.workout
        base = s.base_workout or s.workout  # adaptation always starts from the weekly plan version, so it does not accumulate
        if s.base_workout is None:
            s = s.model_copy(update={"base_workout": s.workout})
        elif s.workout is not base:
            s = s.model_copy(update={"workout": base})
        cur = s
        kind = base.kind
        minutes = base.duration_min
        if kind in INTENSITY_TYPES and budget_used:
            kind = WorkoutType.ENDURANCE
            codes.append("weekly_intensity_budget_used")
            expl.append("The week's key load is already done; easy aerobic work today")
        if kind == WorkoutType.ENDURANCE and d - timedelta(days=1) in hard_dates:
            minutes = min(minutes, 75)
            codes.append("post_key_duration_cap")

        # --- window ---
        win = av.window(s.slot)
        if win is None or win.max_min < 30:
            alt = next((w for slot in (Slot.EVENING, Slot.MORNING, Slot.DAY)
                        if (w := av.window(slot)) and w.max_min >= 30), None)  # a shorter window is not trainable
            if alt and alt.slot not in {x.slot for x in out}:
                cur = cur.model_copy(update={"slot": alt.slot})
                win = alt
                codes.append("moved_slot")
                expl.append(f"moved to {_slot_label(alt.slot)}")
            else:
                codes.append("no_window")
                if s.is_key:
                    displaced = s
                expl.append(f"{s.workout.name}: no window, cancelled")
                continue
        if minutes > win.max_min:
            if kind in INTENSITY_TYPES and win.max_min < library.min_duration_min(kind):
                displaced = s if s.is_key else displaced
                kind = WorkoutType.ENDURANCE
                codes.append("key_does_not_fit_window")
                expl.append(f"{s.workout.name} does not fit into {win.max_min} min: Z2 today, the key session will be moved")
            else:
                codes.append("shortened_to_window")
                expl.append(f"shortened to {win.max_min} min to fit the available time")
            minutes = win.max_min

        # Confirmed personal response only lowers today's intensity, never changes FTP.
        if kind in INTENSITY_TYPES:
            previous = ctx.activities_between(d - timedelta(days=1),
                                              d - timedelta(days=1))
            for key, exposed in (
                (memory.KEY_AFTER_LONG, any(is_ride(a) and a.moving_time_s >= 150 * 60 for a in previous)),
                (memory.KEY_AFTER_STRENGTH,
                 any(a.type in ("WeightTraining", "Workout") for a in previous)
                 or any(a.date == d - timedelta(days=1) for a in ctx.strength_history))):
                ins = memory.signal(ctx.insights, key)
                if exposed and ins and ins.value == memory.POOR:
                    displaced = s if s.is_key else displaced
                    kind, minutes = WorkoutType.ENDURANCE, min(minutes, 60)
                    codes.append(f"memory_{key}_poor")
                    expl.append("Easy Z2 today: " + ins.statement)
                    factors["memory"].append(memory.signal_factors(ins))
                    break
        if kind == WorkoutType.LONG_RIDE:
            ins = memory.signal(ctx.insights, response.response_key(kind))
            if ins and ins.value == response.STRUGGLING and minutes > 30:
                minutes = max(30, int(minutes * 0.85))
                codes.append("memory_long_response_shorten")
                expl.append("Long ride shortened by 15 %: " + ins.statement)
                factors["memory"].append(memory.signal_factors(ins))
        # --- recovery ---
        scale = ctx.state.target_scale if kind in INTENSITY_TYPES else 1.0
        if kind in INTENSITY_TYPES or kind in (WorkoutType.RACE_SPECIFIC, WorkoutType.RACE):
            if rec.no_intensity or rec.level == RED:
                displaced = s if s.is_key else displaced
                kind = WorkoutType.RECOVERY if rec.level == RED and rec.max_duration_min else WorkoutType.ENDURANCE
                minutes = min(minutes, rec.max_duration_min or 60)
                codes.append("recovery_downgrade")
                expl.append("Intensity removed: " + "; ".join(rec.reasons))
            elif rec.level == AMBER:
                scale *= 0.97
                codes.append("amber_soften")
                expl.append("Targets lowered by 3 %: " + "; ".join(rec.reasons))
                alternative = "if the legs are empty after the warm-up: 60 min Z2 instead of intervals"
        elif kind == WorkoutType.LONG_RIDE:
            if rec.level == RED:
                kind = WorkoutType.ENDURANCE
                minutes = min(minutes, rec.max_duration_min or 90)
                codes.append("long_downgrade_red")
                expl.append("Long ride replaced with easy Z2: " + "; ".join(rec.reasons))
            elif rec.level == AMBER:
                minutes = int(minutes * 0.85)
                codes.append("long_shortened_amber")
                expl.append("Long ride shortened by 15 %: " + "; ".join(rec.reasons))
        if rec.max_duration_min and minutes > rec.max_duration_min:
            minutes = rec.max_duration_min
            codes.append("capped_by_health")
        if rec.avoid_provoking and any(p == kind.value or (p == "ride" and kind.is_ride)
                                       for p in rec.avoid_provoking):
            if s.is_key:
                displaced = s
            codes.append("provoking_activity_removed")
            expl.append("Workout cancelled: it is recorded as causing pain; check how you are")
            continue

        remove_embedded = (kind in (WorkoutType.ENDURANCE, WorkoutType.RECOVERY, WorkoutType.LONG_RIDE)
                           and (rec.no_intensity or rec.level == RED)
                           and any(max(step.power_low, step.power_high) > library.ZONES["z2"][1]
                                   for step in base.flat_steps()))
        if remove_embedded:
            codes.append("recovery_remove_embedded_intensity")
            expl.append("Intense efforts inside the easy workout removed because of recovery")

        # --- weather / venue ---
        venue = cur.venue
        if kind == WorkoutType.STRENGTH:
            venue = Venue.GYM
        elif av.indoor_only or av.no_bike:
            venue = Venue.INDOOR
        elif venue in (Venue.ANY, Venue.OUTDOOR):
            weather = outdoor_verdict(fc, d, win.start if win else None, minutes, ctx.prefs)
            shifted = best_start(fc, d, win.start, win.max_min, minutes, ctx.prefs) if (
                weather.ok is False and win) else None
            if shifted:  # there is a dry hour in the window: move the start rather than force the trainer
                st, weather = shifted
                codes.append("weather_start_shifted")
                expl.append(f"Weather: at window start {', '.join(outdoor_verdict(fc, d, win.start, minutes, ctx.prefs).reasons)}"
                            f"; head out at {st:%H:%M}: {weather.summary}")
                alternative = alternative or "if you cannot go out at that time, ride the same indoors"
                venue = Venue.OUTDOOR if venue == Venue.ANY else venue
            elif weather.ok is False:
                if kind == WorkoutType.LONG_RIDE:
                    minutes = min(minutes, ctx.prefs.indoor_long_pref_max_min)
                    codes.append("weather_long_to_indoor")
                    expl.append(f"Weather: {', '.join(weather.reasons)}; long ride indoors, {minutes} min")
                    alternative = "or move the long ride to the other weekend day if its forecast is better"
                else:
                    codes.append("weather_to_indoor")
                    expl.append(f"Weather: {', '.join(weather.reasons)}; ride indoors")
                venue = Venue.INDOOR
            elif weather.ok and venue == Venue.ANY and kind in (WorkoutType.ENDURANCE, WorkoutType.LONG_RIDE,
                                                                  WorkoutType.RECOVERY):
                venue = Venue.OUTDOOR
                alternative = alternative or "or the same indoors in ERG"

        if venue == Venue.INDOOR and minutes > ctx.prefs.indoor_long_hard_max_min:
            minutes = ctx.prefs.indoor_long_hard_max_min
            codes.append("indoor_cap")

        softened = "amber_soften" in codes and kind in INTENSITY_TYPES
        changed = kind != s.type or minutes != s.workout.duration_min or venue != s.venue or softened
        if changed or cur is not s or remove_embedded:
            new = _rebuild(ctx, cur, kind, minutes, scale=scale, venue=venue,
                           variant_override="steady" if remove_embedded else None)
            if kind != s.type:
                new.reason = f"replaces {s.workout.name}"
            out.append(new)
        else:
            out.append(s)
        if not remove_embedded and out[-1].workout == base and previous_workout != base:
            codes.append("recovery_restore_baseline")
            expl.append("Restored the original workout structure given current recovery")

    if not alternative and out:
        main = out[0]
        if main.type in INTENSITY_TYPES:
            alternative = "if you feel bad: 60 min Z2"
        elif main.type in (WorkoutType.ENDURANCE, WorkoutType.LONG_RIDE):
            alternative = "if short of time: 45 min Z2 indoors"
    ask = needs_subjective_check(ctx, rec, out, d) and _answer_matters(ctx, day, plan)
    if ask:
        codes.append("subjective_check_asked")
    return DailyDecision(d, kept_done + out, bool(set(codes) - {"subjective_check_asked"}), codes, expl,
                         alternative, weather, rec, displaced, rec.medical_advice, ask, factors)


def _answer_matters(ctx: PlanningContext, day: DayPlan, week: WeeklyPlan | None = None) -> bool:
    """Morning question only if the answer changes the decision (type, duration or venue differ between
    "great" and "tired"). The answer is in the context, so there is no recursion."""
    def plan(feeling: str) -> list[tuple]:
        h = HealthEntry(date=day.date, kind="subjective", feeling=feeling, severity=0)
        dec = adapt_day(replace(ctx, health=[*ctx.health, h]), day, plan=week)
        return [(s.type, s.workout.duration_min, s.venue) for s in dec.sessions]
    return plan("good") != plan("tired")


def _slot_label(s: Slot) -> str:
    return {Slot.MORNING: "morning", Slot.EVENING: "evening", Slot.DAY: "day"}[s]
