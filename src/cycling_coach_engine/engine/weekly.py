"""Weekly plan builder.

Key sessions and the long ride are fixed first; Z2/recovery/strength fill the rest and are scaled to the target
load. A mid-week replan keeps past days.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import (
    INTENSITY_TYPES,
    Outcome,
    Phase,
    Priority,
    Slot,
    TrainingPlanType,
    Venue,
    WorkoutType,
)
from cycling_coach_engine.domain.models import DayPlan, PlannedWorkout, TimeWindow, WeeklyPlan
from cycling_coach_engine.engine import (
    habits,
    library,
    memory,
    plan_actual,
    planning_policy,
    season,
    strength,
    strength_rules,
)
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.context import DayAvailability, PlanningContext, resolve_day
from cycling_coach_engine.engine.intensity import eftp_scale
from cycling_coach_engine.engine.periodization import LOAD_HEADROOM, WeekTarget, week_target
from cycling_coach_engine.engine.recovery import assess
from cycling_coach_engine.engine.stimulus import actual_keys, awaiting_review, recovery_blocked, remaining_keys

KEY_DAY_ORDER = [1, 3, 2, 4, 0, 5, 6]  # Tue, Thu, Wed, Fri, Mon, Sat, Sun; with enough history, follows actual rides (habits)
_WD_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_WD_RU = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MIN_Z2_MIN = 45
MIN_LONG_MIN = 150
RACE_WEEK_KEY_MIN = 45  # key session in the week of an A event: same intensity, minimal volume (project assumption)
LONG_DONE_SHARE = 0.8  # a ride of 80 % of the planned long ride or more (and at least MIN_LONG_MIN) covers the week's long ride
ADAPTED_SUFFIX = "after extra load"  # engine.adjust.after_activity: reason of adapted sessions
MOVED_PREFIX = "moved from"  # engine.adjust: moved because of how the athlete felt, a miss, or a request: the athlete already knows
REQUESTED_SUFFIX = "on request"  # a workout placed on explicit request: replanning keeps it


@dataclass
class WeekBuildResult:
    plan: WeeklyPlan
    target: WeekTarget
    reason_codes: list[str] = field(default_factory=list)
    factors: dict = field(default_factory=dict)
    explanation: list[str] = field(default_factory=list)
    ftp_note: str | None = None


def week_start_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def ext_id(d: date, slot: Slot, idx: int = 0) -> str:
    return f"coach-{d.isoformat()}-{slot.value}-{idx}"


def _mk(ctx: PlanningContext, d: date, slot: Slot, kind: WorkoutType, minutes: int, venue: Venue,
        is_key: bool, flexible: bool, scale: float, reason: str, idx: int = 0) -> PlannedWorkout:
    eid = ext_id(d, slot, idx)
    override = ctx.workout_overrides.get(eid)
    if override is not None and override.kind == kind:  # re-test of a previous key session
        w, variant = override, "control"
    else:
        variant = ctx.variant_choices.get(eid, "")
        w = plan_actual.build_personal(ctx, kind, minutes, outdoor=venue == Venue.OUTDOOR, variant=variant, scale=scale)
    return PlannedWorkout(date=d, slot=slot, workout=w, venue=venue, is_key=is_key, flexible=flexible,
                          external_id=eid, reason=reason, variant=variant)


def _insight_prefers_morning(ctx: PlanningContext, kind: WorkoutType) -> bool:
    ins = memory.signal(ctx.insights, f"{kind.value}.slot")
    return bool(ins and ins.value == "morning")


def _pick_window(av: DayAvailability, prefer: list[Slot], need_min: int) -> TimeWindow | None:
    for s in prefer:
        w = av.window(s)
        if w and w.max_min >= need_min:
            return w
    ws = [w for w in av.windows if w.max_min >= need_min]
    return max(ws, key=lambda w: w.max_min) if ws else None


# shorter with the same emphasis: sweet spot/tempo -> threshold (44 min); others have no substitute
MIN_WEEK_FALLBACK = {WorkoutType.SWEET_SPOT: (WorkoutType.THRESHOLD,), WorkoutType.TEMPO: (WorkoutType.SWEET_SPOT,
                                                                                         WorkoutType.THRESHOLD)}


def build_week(ctx: PlanningContext, week_start: date, *, existing: WeeklyPlan | None = None,
               from_date: date | None = None, reason: str = "weekly",
               keep_rest_days: frozenset[date] = frozenset()) -> WeekBuildResult:
    mode = ctx.prefs.training_plan_type
    from_date = max(from_date or week_start, week_start)
    if existing and existing.training_plan_type != mode:
        from_date = max(from_date, ctx.today + timedelta(days=1))
    dates = [week_start + timedelta(days=i) for i in range(7)]
    avs = {d: resolve_day(ctx, d) for d in dates}
    future = [d for d in dates if d >= from_date]
    capacity = sum(avs[d].capacity_min for d in dates)
    # A switch must not cancel a scheduled deload, but a stricter profile can add one.
    force_deload = existing.deload if existing and (existing.deload or existing.training_plan_type == mode) else None
    tgt = week_target(ctx, week_start, capacity, force_deload=force_deload)
    codes = list(tgt.reason_codes)
    expl = list(tgt.explanation)
    objective = planning_policy.block_objective(ctx)
    expl += [f"4-week block: {objective['objective']}. Criterion: {objective['metric']}"]
    if objective["provisional"]:
        expl.append("This is a working guide for the general goal; set a specific sporting goal to replace it")
    used_memory = []
    avoid_days = {wd for wd in range(7) if (ins := memory.signal(ctx.insights, f"{memory.BUSY_WEEKDAY}.{wd}"))
                  and ins.value == "avoid_key"}
    long_signal = memory.signal(ctx.insights, memory.KEY_AFTER_LONG)
    strength_signal = memory.signal(ctx.insights, memory.KEY_AFTER_STRENGTH)
    separate_long = bool(long_signal and long_signal.value == memory.POOR) or planning_policy.slow_recovery(ctx)
    separate_strength = bool(strength_signal and strength_signal.value == memory.POOR) or planning_policy.slow_recovery(ctx)
    for ins in ctx.insights:
        if ((ins.key == memory.KEY_AFTER_LONG and separate_long)
                or (ins.key == memory.KEY_AFTER_STRENGTH and separate_strength)
                or ins.key in {f"{memory.BUSY_WEEKDAY}.{wd}" for wd in avoid_days}) and memory.signal(ctx.insights, ins.key) is ins:
            used_memory.append(memory.signal_factors(ins))
            codes.append(f"memory_{ins.key}")
            expl.append(ins.statement)
    if planning_policy.slow_recovery(ctx):
        ins = memory.signal(ctx.insights, "load_recovery")
        used_memory.append(memory.signal_factors(ins))
        expl.append(ins.statement)
    sc = eftp_scale(ctx)
    scale = sc.scale
    codes += sc.reason_codes
    if sc.explanation:
        expl.append(sc.explanation)

    sessions: dict[date, list[PlannedWorkout]] = {d: [] for d in dates}
    rest: set[date] = set()

    # --- replan: past days and days with done/missed sessions are kept as is ---
    done_load = 0.0
    done_keys: list[WorkoutType] = []
    frozen: set[date] = set()
    frozen_notes: dict[date, str | None] = {}
    frozen_modes: dict[date, TrainingPlanType] = {}
    facts = actual_keys(ctx)
    credited = Counter(k for d, k in facts.values() if week_start <= d < week_start + timedelta(days=7))
    quotas = Counter(tgt.key_types)
    if existing:
        for dp in existing.days:
            has_fact = any(x.status != "planned" or awaiting_review(ctx, x) for x in dp.sessions)
            # adaptation after extra load (engine.adjust) is a fact-based decision; a replan (e.g. for memory or another
            # day's availability) must not bring back a removed long/key session
            adapted = any(x.status == "planned" and (x.reason.endswith((ADAPTED_SUFFIX, REQUESTED_SUFFIX))
                                                     or x.moved_from or x.reason.startswith(MOVED_PREFIX))
                          for x in dp.sessions) and dp.date >= ctx.today and not avs[dp.date].unavailable
            # a rest day already in the plan does not become training when other days change (keep_rest_days is set only
            # for availability-driven recalculation, excluding days the athlete asked about)
            kept_rest = dp.date in keep_rest_days and dp.rest and not dp.sessions
            if dp.date < from_date or (has_fact and dp.date <= ctx.today) or adapted or kept_rest:
                previous_mode = dp.training_plan_type or existing.training_plan_type
                sessions[dp.date] = [x.model_copy() for x in dp.sessions]
                if dp.date >= max(from_date, ctx.today):
                    for s in sessions[dp.date]:
                        quota_used = (sum(credited.values()) >= len(tgt.key_types)
                                      or credited[s.type] and credited[s.type] >= max(1, quotas[s.type]))
                        outside_focus = previous_mode != mode and not quotas[s.type]
                        if (s.status == "planned" and s.type in INTENSITY_TYPES and not awaiting_review(ctx, s)
                                and (recovery_blocked(ctx, dp.date) or quota_used or outside_focus)):
                            s.workout = library.build(library.BuildRequest(kind=WorkoutType.ENDURANCE,
                                                                          duration_min=s.workout.duration_min))
                            s.base_workout, s.is_key, s.flexible = s.workout, False, True
                            if outside_focus:
                                s.reason = f"plan type changed; {ADAPTED_SUFFIX}"
                                codes.append("training_plan_frozen_key_downgrade")
                            else:
                                s.reason = "actual intense work accounted for"
                                codes.append("actual_key_recovery")
                if dp.rest:
                    rest.add(dp.date)
                frozen.add(dp.date)
                frozen_notes[dp.date] = dp.note
                if previous_mode != mode:
                    frozen_modes[dp.date] = previous_mode
    if keep_rest_days & frozen:
        codes.append("rest_day_kept")
    last_fact = min(ctx.today, week_start + timedelta(days=6))
    done_load = ctx.load_between(week_start, last_fact) if last_fact >= week_start else 0.0
    done_keys = [k for d, k in actual_keys(ctx).values() if week_start <= d < week_start + timedelta(days=7)]
    # a key session already planned today or later and frozen by a recalculation from tomorrow covers its type
    # like a completed one: otherwise the same type was added a second time later in the week
    done_keys += [s.type for d in frozen for s in sessions[d]
                  if s.is_key and (s.status == "done" or (s.status == "planned" and d >= ctx.today
                                                          and not (s.type in done_keys and awaiting_review(ctx, s))))]
    future = [d for d in future if d not in frozen]
    # an upcoming A event does not use up the day limit of the days before it: otherwise only rest stood from
    # Monday to the activation; days after the event are counted with it, recovery is needed there
    a_race = tgt.event.date if tgt.event and tgt.event.date in future else None
    loaded = {a.id for a in ctx.activities if a.load is not None and a.date <= ctx.today}
    matched = {a.planned_id for a in ctx.analyses if a.id in loaded and a.planned_id and a.date <= ctx.today
               and a.outcome in (Outcome.COMPLETED, Outcome.PARTIAL)}
    frozen_planned_load = sum(s.load for d in frozen if d >= ctx.today for s in sessions[d]
                              if s.status == "planned" and s.id not in matched and s.external_id not in matched
                              and not (awaiting_review(ctx, s) and any(
                                  a.id in loaded and a.date == d for a in ctx.activities)))
    remaining_target = max(0.0, tgt.target_load - done_load - frozen_planned_load)

    rec_today = assess(ctx, ctx.today)
    unavailable = {d for d in future if avs[d].unavailable or avs[d].capacity_min < 30}
    for d in unavailable:
        rest.add(d)

    # --- 1. events ---
    event_days: set[date] = set()
    planned_events = sorted((e for e in ctx.events if e.status == "planned" and e.meta.status == "active"),
                            key=lambda e: e.date)
    week_events = [e for e in planned_events if e.date in future]
    race_days = {e.date for e in week_events}
    for ev in week_events:
        speed = 22 if ev.discipline.value == "gravel" else 28
        minutes = int(ev.distance_km / speed * 60) if ev.distance_km else 180
        pw = _mk(ctx, ev.date, Slot.DAY, WorkoutType.RACE, minutes, Venue.OUTDOOR, True, False, 1.0,
                 f"event {ev.priority.value}: {ev.name}")
        pw.workout.name = f"Event: {ev.name}"
        sessions[ev.date] = [pw]
        rest.discard(ev.date)
        event_days.add(ev.date)
        codes.append(f"event_{ev.priority.value}")

    def easy_window(d: date) -> tuple[Slot, int]:  # day window; none or under 30 min: previous slot, adapt_day decides in the morning
        win = _pick_window(avs[d], [Slot.EVENING if d.weekday() < 5 else Slot.DAY], 30)
        return (win.slot, min(45, win.max_min)) if win else (Slot.EVENING if d.weekday() < 5 else Slot.DAY, 45)

    # event on Monday of next week: Sunday before it is activation, not a long ride; a past event of this week
    # still gives a recovery day on recalculation
    for ev in [e for e in planned_events if week_start <= e.date <= week_start + timedelta(days=7)]:
        if ev.priority not in (Priority.A, Priority.B):
            continue
        before = ev.date - timedelta(days=1)
        after = ev.date + timedelta(days=1)
        if before in future and before not in race_days and before not in event_days and before not in unavailable:
            slot, minutes = easy_window(before)
            w = _mk(ctx, before, slot, WorkoutType.SPRINT, minutes, Venue.ANY, False, False, 1.0, "pre-event activation")
            w.workout.name = "Pre-event activation"
            sessions[before] = [w]
            event_days.add(before)
        if after in future and after not in race_days and after not in event_days and after not in unavailable:
            slot, minutes = easy_window(after)
            sessions[after] = [_mk(ctx, after, slot, WorkoutType.RECOVERY, minutes, Venue.ANY, False, True, 1.0, "recovery after the event")]
            event_days.add(after)

    free = [d for d in future if d not in rest and d not in event_days]
    near_start = {d for d in dates if season.after_a_race(ctx.events, d) or season.before_start(ctx.events, d)}

    # --- 2. long ride ---
    long_day: date | None = None
    long_done = any(s.type == WorkoutType.LONG_RIDE and s.status in ("planned", "done", "unverified")
                    and (s.status != "planned" or d >= ctx.today) for d in frozen for s in sessions[d])
    long_need = max(MIN_LONG_MIN, LONG_DONE_SHARE * min(tgt.long_ride_min, planning_policy.duration_cap(
        ctx, week_start, WorkoutType.LONG_RIDE)))
    long_done = long_done or any(week_start <= a.date <= last_fact and is_ride(a) and a.moving_time_s >= long_need * 60
                                 for a in ctx.activities)
    if tgt.long_ride and long_done:
        codes.append("long_already_in_week")
    elif tgt.long_ride:
        cands = [d for d in free if d not in near_start and d.weekday() >= 5 and avs[d].capacity_min >= MIN_LONG_MIN]
        if not cands:
            cands = [d for d in free if d not in near_start and avs[d].capacity_min >= MIN_LONG_MIN and not avs[d].working_day]
        if cands:
            cands.sort(key=lambda d: (avs[d].tentative, -avs[d].capacity_min, -d.weekday()))
            long_day = cands[0]
            win = avs[long_day].best_window([Slot.DAY])
            classic = mode == TrainingPlanType.CLASSIC
            cap = planning_policy.duration_cap(ctx, week_start, WorkoutType.LONG_RIDE,
                                               allow_growth=classic or not tgt.deload)
            minutes = min(tgt.long_ride_min, win.max_min if win else tgt.long_ride_min, cap)
            venue = Venue.OUTDOOR
            if avs[long_day].indoor_only:
                minutes = min(minutes, ctx.prefs.indoor_long_pref_max_min)
                venue = Venue.INDOOR
            if long_day == ctx.today and rec_today.level == "red":
                long_day = None
                codes.append("long_skipped_red_flags")
            else:
                sessions[long_day] = [_mk(ctx, long_day, win.slot if win else Slot.DAY, WorkoutType.LONG_RIDE,
                                          max(MIN_LONG_MIN, minutes) if classic else minutes, venue, True, False, 1.0,
                                          "long ride: the backbone of the week")]
                free.remove(long_day)
        else:
            codes.append("no_long_ride_window")
            expl.append("no window for a long ride this week")

    # --- 3. rest days ---
    existing_rest = len(rest)
    need_rest = max(0, ctx.prefs.min_rest_days_per_week - existing_rest)
    if tgt.deload or tgt.phase == Phase.RECOVERY:
        need_rest = max(need_rest, 2 - existing_rest)
    base_need = max(0, ctx.prefs.min_rest_days_per_week - existing_rest)
    for i in range(need_rest):
        if not free:
            break
        after_long = long_day + timedelta(days=1) if long_day else None
        prev_day_load = ctx.load_between(week_start - timedelta(days=1), week_start - timedelta(days=1))
        monday_after_long = week_start in free and (prev_day_load >= 80 or not ctx.activities)
        if after_long and after_long in free:
            pick = after_long
        elif monday_after_long:
            pick = week_start  # Monday after a Sunday long ride
        else:
            pick = min(free, key=lambda d: (avs[d].capacity_min, d.weekday()))
        rest.add(pick)
        free.remove(pick)
        if i >= base_need:  # rest day set by the deload rule, not by a request or availability
            codes.append("deload_rest_days")
            expl.insert(0, f"a deload week needs at least two rest days; rest day set: "
                           f"{_WD_SHORT[pick.weekday()]} {pick:%d.%m}")

    # --- 4. key sessions ---
    key_types = remaining_keys(ctx, week_start, tgt.key_types)
    if existing:  # a missed key session does not displace one already planned later
        ahead = {s.type for dp in existing.days if dp.date >= from_date for s in dp.sessions
                 if s.is_key and s.status == "planned"}
        key_types.sort(key=lambda k: k not in ahead)
    if tgt.key_types and not key_types:
        codes.append("weekly_intensity_budget_used")
    # Frozen future keys also consume a quota, but a done session is already represented by its activity.
    for d in frozen:
        for s in sessions[d]:
            if d >= ctx.today and s.status == "planned" and s.type in INTENSITY_TYPES and key_types:
                if s.type in key_types:
                    key_types.remove(s.type)
                else:
                    key_types.pop(0)
    key_days: list[date] = [d for d in dates if any(s.is_key for s in sessions[d])]
    blocked_near = {long_day} if long_day else set()
    for d in list(event_days):
        blocked_near.add(d)
    rates = habits.weekday_ride_rates(ctx, week_start)  # which weekdays the athlete really rides (no surveys)
    day_order = habits.key_day_order(KEY_DAY_ORDER, rates)
    for kind in key_types:
        need = library.min_duration_min(kind)
        chosen = None
        for wd in day_order:
            d = week_start + timedelta(days=wd)
            if d not in free or d in near_start or avs[d].tentative or recovery_blocked(ctx, d):
                continue
            if wd in planning_policy.avoided_weekdays(ctx.state, d) or wd in avoid_days:
                continue
            if separate_long and any(a.date == d - timedelta(days=1) and is_ride(a)
                                     and a.moving_time_s >= 150 * 60 for a in ctx.activities):
                continue
            if separate_strength and (any(a.date == d - timedelta(days=1) and a.type in ("WeightTraining", "Workout")
                                         for a in ctx.activities)
                                      or any(a.date == d - timedelta(days=1) for a in ctx.strength_history)):
                continue
            if any(0 < (d - a.date).days <= 2 and is_ride(a) and a.moving_time_s >= 240 * 60
                   and (a.load or 0) >= 200 for a in ctx.activities):
                codes.append("key_spaced_after_long_actual")
                continue
            if d == ctx.today and (rec_today.no_intensity or rec_today.rest):
                continue
            if d >= ctx.today:
                rec_d = assess(ctx, d)
                if rec_d.no_intensity or rec_d.rest:
                    continue
            if any(abs((d - b).days) <= 1 for b in blocked_near if b):
                continue
            if any(abs((d - k).days) < (3 if planning_policy.slow_recovery(ctx) else 2) for k in key_days):
                continue
            prefer = [Slot.MORNING, Slot.EVENING] if _insight_prefers_morning(ctx, kind) else [Slot.EVENING,
                                                                                               Slot.MORNING]
            win = _pick_window(avs[d], prefer, need)
            if not win:
                continue
            chosen = (d, win)
            break
        if not chosen:
            codes.append(f"no_slot_for_{kind.value}")
            expl.append(f"no suitable day found for {library.TITLES[kind]}")
            continue
        d, win = chosen
        if rates and day_order != KEY_DAY_ORDER and "key_day_by_habit" not in codes and d.weekday() != KEY_DAY_ORDER[0]:
            codes.append("key_day_by_habit")
            expl.append(f"Key session on {_WD_RU[d.weekday()]}: of the suitable days your history shows you ride this one more often")
        cap = 75 if kind in (WorkoutType.VO2MAX, WorkoutType.ANAEROBIC, WorkoutType.SPRINT) else 90
        if a_race:
            cap = RACE_WEEK_KEY_MIN
        minutes = min(win.typical_min or win.max_min, win.max_min, cap)
        minutes = max(minutes, need)
        venue = Venue.INDOOR if win.slot == Slot.MORNING or avs[d].indoor_only else Venue.ANY
        sessions[d].append(_mk(ctx, d, win.slot, kind, minutes, venue, True, False, scale,
                               f"key: {library.OBJECTIVES[kind].lower()}"))
        key_days.append(d)
        free.remove(d)

    # --- 4b. minimum useful week: the key session fits no window, so a short key of the same family goes into the
    # longest suitable window; Z2 in the rest ---
    if key_types and not key_days and not done_keys:
        shorter = MIN_WEEK_FALLBACK.get(key_types[0], ()) if mode == TrainingPlanType.CLASSIC else ()
        fallback = [k for k in (*key_types, *shorter) if k not in done_keys]
        cands = [d for d in free if d not in near_start and not avs[d].tentative and not recovery_blocked(ctx, d) and not (long_day and abs((d - long_day).days) <= 1)
                 and d.weekday() not in planning_policy.avoided_weekdays(ctx.state, d)
                 and not (assess(ctx, d).no_intensity or assess(ctx, d).rest)]
        best = max(cands, key=lambda d: (avs[d].capacity_min, -d.weekday()), default=None)
        win = avs[best].best_window() if best else None
        kind = next((k for k in fallback if win and library.min_duration_min(k) <= win.max_min), None)
        if kind and best:
            minutes = min(win.max_min, RACE_WEEK_KEY_MIN if a_race else 75)
            venue = Venue.INDOOR if win.slot == Slot.MORNING or avs[best].indoor_only else Venue.ANY
            sessions[best].append(_mk(ctx, best, win.slot, kind, minutes, venue, True, False, scale,
                                      f"key (short week): {library.OBJECTIVES[kind].lower()}"))
            key_days.append(best)
            free.remove(best)
            codes.append("min_week_short_key")
            expl.append(f"Little time: the minimum useful week is one short key session ({library.TITLES[kind]}, "
                        f"{minutes} min), the rest Z2. Volume is not made up")

    # --- 5. strength ---
    strength_days: list[date] = []
    # strength already in kept days (done or planned) counts towards the weekly norm; otherwise every
    # recalculation added it again and strength displaced aerobic rides
    kept_str = sum(s.type == WorkoutType.STRENGTH and (s.status in ("done", "unverified", "missed")
                                                        or s.status == "planned" and d >= ctx.today)
                   for d in frozen for s in sessions[d])  # a missed one takes its place in the norm: it is not moved
    n_str = max(0, tgt.strength_sessions - kept_str)
    codes.append("strength_individualized")
    expl.append(f"Strength: up to {tgt.strength_sessions} this week, given experience and recovery" if tgt.strength_sessions else
                "No gym planned: a home block instead" if ctx.prefs.home_strength else
                "No strength planned: missed several times in a row (returns when you log a session)"
                if ctx.state.consecutive_missed_strength >= planning_policy.STRENGTH_MISS_LIMIT else
                "No strength planned: taper before the event, freshness is needed" if tgt.phase == Phase.TAPER else
                "No strength planned: set in your preferences" if ctx.prefs.strength_sessions_per_week == 0 else
                "No strength planned: not in the scheme at this time of the season")
    str_block = strength.block_for(week_start.month, tgt.phase.value)
    kinds = strength.week_kinds(tgt.strength_sessions, str_block.name == "strength"
                                and tgt.phase in (Phase.BASE, Phase.BUILD, Phase.TRANSITION))[kept_str:]
    key_moments = [strength_rules.at(k, s.slot.value) for k in key_days for s in sessions[k] if s.is_key]
    key_moments += [strength_rules.at(e, "day") for e in event_days]
    before_hard = {k - timedelta(days=1) for k in key_days} | ({long_day - timedelta(days=1)} if long_day else set())
    before_hard |= {d - timedelta(days=1) for d in event_days}
    str_cands = [d for d in future if d not in rest and d != long_day and d not in event_days
                 and d not in before_hard and not avs[d].unavailable
                 and not (assess(ctx, d).no_intensity or assess(ctx, d).rest)
                 and (ctx.prefs.allow_double_days or d not in key_days)
                 and (not separate_strength or all(abs((d - k).days) >= 2 for k in key_days))
]
    # hard day hard: days with a key session first
    str_cands.sort(key=lambda d: (0 if d in key_days and ctx.prefs.allow_double_days else 1, d))
    for d in str_cands:
        if len(strength_days) >= n_str:
            break
        if any(abs((d - s).days) < 2 for s in strength_days):
            continue
        used_slots = {s.slot for s in sessions[d]}
        other = [w for w in avs[d].windows if w.slot not in used_slots and w.max_min >= 45]
        if not other and d in key_days:
            continue
        win = other[0] if other else avs[d].best_window()
        if not win or win.max_min < 45:
            continue
        candidate = _mk(ctx, d, win.slot, WorkoutType.STRENGTH, min(60, win.max_min), Venue.GYM, False, True, 1.0,
                        "strength: force and muscle function")
        from cycling_coach_engine.engine.safety import constrain

        candidate = constrain(ctx, candidate)
        if candidate is None:
            continue  # do not consume an aerobic slot for a forbidden strength assignment
        kind = kinds[len(strength_days)] if len(strength_days) < len(kinds) else "full_body"
        if kind == "heavy_legs" and not strength_rules.heavy_legs_allowed(d, win.slot.value, key_moments):
            kind = "upper_core"  # heavy legs no closer than 48 h before a key session
            codes.append("heavy_legs_48h_before_key")
        candidate.workout = candidate.workout.model_copy(update={"strength_kind": kind})
        codes.append(f"strength_kind_{kind}")
        sessions[d].append(candidate)
        strength_days.append(d)
        if d in free and not other:
            free.remove(d)

    # --- 6. Z2/recovery ---
    for d in list(free):
        if sessions[d]:
            continue
        av = avs[d]
        after_long = long_day is not None and d == long_day + timedelta(days=1)
        after_key = any(d == k + timedelta(days=1) for k in key_days)
        kind = WorkoutType.RECOVERY if after_long else WorkoutType.ENDURANCE
        prefer = [Slot.EVENING, Slot.MORNING, Slot.DAY]
        win = _pick_window(av, prefer, 30)
        if not win:
            rest.add(d)
            continue
        if kind == WorkoutType.RECOVERY:
            minutes = min(45, win.max_min)
        elif win.slot == Slot.DAY:
            minutes = min(120 if not av.tentative else 150, win.max_min)
        else:
            minutes = min(win.typical_min or 60, win.max_min)
        if after_key and kind == WorkoutType.ENDURANCE:
            minutes = min(minutes, 75)
        venue = Venue.INDOOR if win.slot == Slot.MORNING or av.indoor_only else Venue.ANY
        sessions[d].append(_mk(ctx, d, win.slot, kind, max(30, minutes), venue, False, True, 1.0,
                               "recovery after the long ride" if kind == WorkoutType.RECOVERY else "aerobic base"))

    # --- 7. volume scaling ---
    volume_limits: list[str] = []
    _fit_volume(ctx, sessions, avs, [d for d in future if d != a_race], remaining_target, codes, volume_limits, returning="return" in tgt.calculation)
    if "volume_at_limits" in codes:
        expl.append("volume limits: " + (", ".join(volume_limits) if volume_limits else "session durations are limited")
                    + "; hours are not added just for TSS, the weekly guide is not reached")

    # --- 7b. habitual venue: weekdays the athlete almost always rides indoors are not "outdoor/indoor" ---
    #
    share = habits.indoor_share(ctx, week_start)
    for d in future:
        group = share["weekend" if d.weekday() >= 5 else "weekday"]
        if group is None or group < habits.INDOOR_HABIT:
            continue
        for s in sessions[d]:
            if s.status == "planned" and s.type.is_ride and s.venue == Venue.ANY:
                s.venue = Venue.INDOOR
                if "indoor_by_habit" not in codes:
                    codes.append("indoor_by_habit")

    # --- 8. today's recovery restrictions ---
    if ctx.today in sessions and ctx.today >= from_date and rec_today.rest:
        sessions[ctx.today] = [s for s in sessions[ctx.today] if s.status != "planned"]
        rest.add(ctx.today)
        codes.append("today_rest_red_flag")

    days = [DayPlan(date=d, sessions=sorted(sessions[d], key=lambda s: list(Slot).index(s.slot)),
                    rest=(d in rest and not sessions[d]), note=frozen_notes.get(d),
                    load_limited_rest=bool(existing and d in frozen and existing.day(d).load_limited_rest),
                    training_plan_type=frozen_modes.get(d))
            for d in dates]
    version = (existing.version + 1) if existing else 1
    plan = WeeklyPlan(
        id=f"{week_start.isoformat()}:v{version}",
        week_start=week_start,
        version=version,
        phase=tgt.phase,
        training_plan_type=mode,
        block_week=tgt.block_week,
        deload=tgt.deload,
        target_load=tgt.target_load,
        key_types=list(tgt.key_types),
        days=days,
        reason=reason,
        created_at=datetime.now(),
    )
    if tgt.phase == Phase.TAPER and tgt.event is not None and planning_policy.history_quality(ctx, week_start)["complete"]:
        # The publication is about reducing training VOLUME (hours); the engine checks a corridor of TARGET load in TSS
        rides = [s for dp in plan.days for s in dp.sessions if s.status == "planned" and s.type.is_ride]
        past = [a for a in ctx.activities_between(week_start - timedelta(days=28), week_start - timedelta(days=1)) if is_ride(a)]
        usual_h = sum(a.moving_time_s for a in past) / 3600 / 4
        if usual_h > 0:
            h = sum(s.workout.duration_min for s in rides) / 60
            cut = 1 - h / usual_h
            how = (f"{cut:.0%} less than usual" if cut > 0.05 else f"{-cut:.0%} more than usual" if cut < -0.05
                   else "as usual")
            expl.append(f"taper, hours: {h:.1f} h planned against the usual {usual_h:.1f} h or so per week: {how}"
                        + ("; the reduction in hours the publication describes (41-60 % of volume) is not reproduced here" if cut < 0.41 else "")
                        + "; the target load in TSS was checked, not hours: different quantities")
    from cycling_coach_engine.engine.safety import enforce_plan

    restricted = enforce_plan(ctx, plan)
    if restricted:
        codes.append("assignment_health_restricted")
        expl.append("Current health restrictions are applied to each date; recovery is not assumed in advance")
    # Budget actual step loads after all adaptations. Never rewrite a frozen day or remove a race.
    committed = done_load + frozen_planned_load
    limit = round(tgt.target_load * LOAD_HEADROOM, 1)
    adjustable = []
    race_load = plan.day(a_race).load if a_race else 0.0
    for day in plan.days:
        if day.date not in future:
            continue
        for session in day.sessions:
            if session.status != "planned":
                continue
            if day.date == a_race:
                continue
            if day.date in event_days:
                committed += session.load
            else:
                adjustable.append((day, session))
    # Keep the main stimulus first, then strength and aerobic filler, in calendar order within each group.
    prefer_long = mode in (TrainingPlanType.ENDURANCE_ULTRA, TrainingPlanType.GRAVEL) or (
        mode == TrainingPlanType.CLASSIC and planning_policy.slow_recovery(ctx))
    adjustable.sort(key=lambda pair: (not pair[1].is_key,
                                      pair[1].is_key and prefer_long and pair[1].type != WorkoutType.LONG_RIDE,
                                      pair[1].flexible, pair[1].type != WorkoutType.STRENGTH))
    removed = []
    for day, session in adjustable:
        after_race = race_load if a_race and day.date > a_race else 0.0
        if round(committed + after_race + session.load, 1) <= limit:
            committed += session.load
            continue
        day.sessions.remove(session)
        day.rest = not day.sessions
        if day.rest:
            day.load_limited_rest = True
            day.note = "Rest day to keep the weekly load limit."
        removed.append(day.date.isoformat())
    if removed:
        codes.append("weekly_load_capped")
        expl.append(f"Weekly limit {limit:g} TSS. No sessions added on " + ", ".join(sorted(removed)))
    if round(committed, 1) > limit:
        codes.append("protected_load_above_limit")
        expl.append(f"Actuals, pinned days and the event programme already give {committed:.1f} TSS against a limit of {limit:g}. "
                    "No extra sessions are added.")
    factors = {
        "weekly_load_limit": limit, "committed_load": round(committed, 1), "removed_for_load": removed,
        "phase": tgt.phase.value,
        "training_plan_type": mode.value,
        "deload": tgt.deload,
        "target_load": tgt.target_load,
        "target_calculation": tgt.calculation,
        "ctl": ctx.ctl(),
        "form": ctx.form(),
        "scale": scale,
        "eftp_ratio": sc.ratio,
        "capacity_min": capacity, "memory": used_memory,
        "history_quality": planning_policy.history_quality(ctx, week_start), "block_objective": objective,
        "event": tgt.event.name if tgt.event else None,
        "done_load": done_load,
        "frozen_planned_load": round(frozen_planned_load, 1), "remaining_target": round(remaining_target, 1),
        "recovery": rec_today.level, "recovery_confidence": rec_today.confidence,
    }
    return WeekBuildResult(plan=plan, target=tgt, reason_codes=codes, factors=factors, explanation=expl)


def _fit_volume(ctx: PlanningContext, sessions: dict[date, list[PlannedWorkout]], avs: dict[date, DayAvailability],
                future: list[date], target: float, codes: list[str], limits: list[str] | None = None, *,
                returning: bool = False) -> None:
    def total() -> float:
        return sum(s.load for d in future for s in sessions[d])

    groups = [
        [(d, s) for d in future for s in sessions[d] if s.workout.kind == WorkoutType.ENDURANCE],
        [(d, s) for d in future for s in sessions[d] if s.workout.kind == WorkoutType.LONG_RIDE],
    ]

    hard_days = {d for d, rows in sessions.items() for s in rows if s.type in INTENSITY_TYPES}
    hard_days.update(d for d, _ in actual_keys(ctx).values())
    original_minutes = {s.id: s.workout.duration_min for group in groups for _, s in group}

    bound: dict[str, tuple[int, str]] = {}  # session id -> (duration cap, what set it)

    def resize(d: date, s: PlannedWorkout, minutes: int) -> None:
        win = avs[d].window(s.slot) or avs[d].best_window()
        parts = [(win.max_min if win else minutes, "day window"),
                 (planning_policy.duration_cap(ctx, min(avs), s.workout.kind), "easy-ride ceiling")]
        if s.type == WorkoutType.ENDURANCE and d - timedelta(days=1) in hard_days:
            parts.append((75, "after a key session"))
            if "post_key_duration_cap" not in codes:
                codes.append("post_key_duration_cap")
        if returning and s.workout.kind == WorkoutType.ENDURANCE:  # same limit as in the protocol's easy days
            parts.append((int(methodology.thresholds("return").get("easy_max_duration_min", 90)), "first week back"))
        if s.workout.kind == WorkoutType.LONG_RIDE:
            parts += [(original_minutes[s.id], "phase long-ride duration"),
                      (ctx.prefs.weekend_long_min[1] if s.venue != Venue.INDOOR else ctx.prefs.indoor_long_pref_max_min,
                       "preferences")]
        cap, why = min(parts, key=lambda p: p[0])
        bound[s.id] = (cap, why)
        if s.workout.kind == WorkoutType.LONG_RIDE:
            lo = MIN_LONG_MIN
        else:
            lo = MIN_Z2_MIN if s.slot != Slot.MORNING else 30
        minutes = int(max(min(lo, cap), min(cap, minutes)))
        if minutes == s.workout.duration_min:
            return
        s.workout = library.build(library.BuildRequest(kind=s.workout.kind, duration_min=minutes,
                                                       outdoor=s.venue == Venue.OUTDOOR, variant=s.variant))

    for group in groups:
        for d, s in group:
            resize(d, s, s.workout.duration_min)

    codes.append("duration_bounded_by_history")
    codes.append("long_duration_from_objective")
    for gi, flex in enumerate(groups):  # Z2 first, the long ride only if Z2 hits its limits
        tol = 0.08 if gi == 0 else 0.15  # the long (key) ride is touched only on a noticeable gap
        for _ in range(12):
            cur = total()
            if not flex or abs(cur - target) / max(target, 1) < tol:
                break
            flex_load = sum(s.load for _, s in flex)
            if flex_load <= 0:
                break
            factor = max(0.3, (flex_load + (target - cur)) / flex_load)
            changed = False
            for d, s in flex:
                old = s.workout.duration_min
                want = round(old * factor / 5) * 5
                if want != old:
                    resize(d, s, want)
                    changed = changed or s.workout.duration_min != old
            if not changed:
                break
    if abs(total() - target) / max(target, 1) >= 0.15:
        codes.append("volume_above_limits" if total() > target else "volume_at_limits")
        if limits is not None and total() < target:  # which limits actually hold the assignment (not "limits" in general)
            held: dict[str, set[int]] = {}
            for _, s in (row for g in groups for row in g):
                cap, why = bound.get(s.id, (0, ""))
                if cap and s.workout.duration_min >= cap:
                    held.setdefault(why, set()).add(cap)
            limits += [f"{why}: {' and '.join(f'{c} min' for c in sorted(v))}" for why, v in held.items()]
