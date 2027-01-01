"""Periodisation: block phase, target weekly load, dynamic deload."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import GoalType, Phase, Priority, TrainingPlanType, WorkoutType
from cycling_coach_engine.domain.models import Event, WeeklyPlan
from cycling_coach_engine.engine import kb_rules, planning_policy, return_protocol, season, strength_rules
from cycling_coach_engine.engine.context import PlanningContext, resolve_day
from cycling_coach_engine.engine.feedback import overshoot_only

# CTL gain per week by phase (conservative)
RAMP_CTL = {
    Phase.BASE: 3.0,
    Phase.BUILD: 4.0,
    Phase.SPECIFIC: 2.0,
    Phase.TAPER: 0.0,
    Phase.RECOVERY: 0.0,
    Phase.TRANSITION: 1.5,
    Phase.MAINTENANCE: 0.0,
}
DEFAULT_CTL = 40.0
VERY_LOW_FORM = -35
LOAD_HEADROOM = 1.10
CTL_WEEKLY_RESPONSE = 1 - (41 / 42) ** 7  # about 0.155: share of (load - CTL) that moves into CTL in a week


@dataclass
class WeekTarget:
    phase: Phase
    block_week: int
    target_load: float
    deload: bool
    key_types: list[WorkoutType]
    long_ride: bool
    long_ride_min: int
    strength_sessions: int
    event: Event | None = None
    event_week: bool = False
    reason_codes: list[str] = field(default_factory=list)
    explanation: list[str] = field(default_factory=list)
    calculation: dict = field(default_factory=dict)


def next_a_event(ctx: PlanningContext, week_start: date) -> Event | None:
    evs = [e for e in ctx.upcoming_events() if e.priority == Priority.A and e.date >= week_start]
    return evs[0] if evs else None


def last_a_event_before(ctx: PlanningContext, week_start: date) -> Event | None:
    evs = [e for e in ctx.events if e.priority == Priority.A and e.date < week_start and e.meta.status == "active"
           and e.status != "cancelled"]
    return max(evs, key=lambda e: e.date) if evs else None


def phase_for(ctx: PlanningContext, week_start: date) -> tuple[Phase, Event | None, list[str]]:
    """Week phase from the event calendar (engine.season) on Monday; an A event inside the week means taper."""
    sd = season.day_phase(ctx.events, week_start)
    if sd.phase is not None:
        phase, ev, codes = sd.phase, sd.event, list(sd.codes)
        nxt = next((e for e in ctx.upcoming_events() if e.priority == Priority.A and e.date >= week_start), None)
        if phase != Phase.RECOVERY and nxt and (nxt.date - week_start).days < 7:
            return Phase.TAPER, nxt, codes + ["race_week"]
        return phase, ev, codes
    goal_types = {g.type for g in ctx.goals if g.meta.status == "active"}
    if GoalType.FTP in goal_types:
        return Phase.BUILD, None, ["goal_ftp"]
    if GoalType.ENDURANCE in goal_types or GoalType.BODY_COMP in goal_types:
        return Phase.BASE, None, ["goal_endurance"]
    return Phase.TRANSITION, None, ["no_event_general"]


def weeks_since(d: date | None, week_start: date) -> int:
    if not d:
        return 99
    return (week_start - d).days // 7


def recent_keys(ctx: PlanningContext, week_start: date) -> list:
    """Analysed key sessions of the 14 days before the week that allow judging execution."""
    return [a for a in ctx.analyses if week_start - timedelta(days=14) <= a.date < week_start
            and a.planned_is_key and not {"execution_unknown", "structure_not_followed"}.intersection(a.flags)
            and not overshoot_only(a)]


_OUTCOME_RU = {"failed": "not done", "partial": "partially done"}


def need_deload(ctx: PlanningContext, week_start: date, phase: Phase) -> tuple[bool, list[str]]:
    if phase in (Phase.TAPER, Phase.RECOVERY, Phase.MAINTENANCE):
        return False, []
    last = ctx.state.last_deload_week
    if last and last == week_start:  # the week was already planned as a deload
        return True, ["deload_kept"]
    since = weeks_since(last, week_start)
    if last is None:
        # no history: count from the start of the block
        since = weeks_since(ctx.state.block_start, week_start) if ctx.state.block_start else 0
    codes: list[str] = []
    form = ctx.form()
    recent = recent_keys(ctx, week_start)
    fail_rate = (sum(1 for a in recent if a.outcome.value in ("failed", "partial")) / len(recent)) if recent else 0
    if ctx.prefs.training_plan_type == TrainingPlanType.ENDURANCE_ULTRA and (
        since >= 4 or (since >= 2 and form is not None and form < -20)
    ):
        return True, ["ultra_deload"]
    if since >= methodology.thresholds("season").get("deload_every_weeks", 4):
        return True, ["deload_max_interval"]
    if since >= 3:
        if form is not None and form < -20:
            codes.append("deload_form_low")
        if fail_rate >= 0.5 and len(recent) >= 2:
            codes.append("deload_key_failures")
        if codes:
            return True, codes
    if form is not None and form < VERY_LOW_FORM:  # deep fatigue: cut volume regardless of the last deload date
        return True, ["deload_form_very_low"]
    return False, []


def strength_sessions_for(month: int, phase: Phase, days_to_a: int | None = None) -> int:
    return strength_rules.sessions_per_week(month, phase, days_to_a)


# General goal (TRANSITION): the key session alternates by calendar week so the type of work does not repeat.
# Sweet Spot (previously the only key) every other week, VO2max and threshold in between; tempo stays inside Z2
# (tempo_blocks) and the Sweet Spot "ladder".
TRANSITION_KEY_CYCLE = (WorkoutType.VO2MAX, WorkoutType.SWEET_SPOT, WorkoutType.THRESHOLD, WorkoutType.SWEET_SPOT)
ROTATION_EPOCH = date(2024, 1, 1)  # Monday: a continuous week count without a jump at the year boundary
FTP_KEY_CYCLE = (
    (WorkoutType.SWEET_SPOT, WorkoutType.THRESHOLD),
    (WorkoutType.THRESHOLD, WorkoutType.VO2MAX),
    (WorkoutType.SWEET_SPOT, WorkoutType.VO2MAX),
)
MIN_RIDES_FOR_SPECIALIZED_INTENSITY = 6  # over 28 days: an incomplete training routine is no reason to add hard work
PLAN_RAMP_CAP = {
    TrainingPlanType.FTP_BUILDER: 2.0,
    TrainingPlanType.ENDURANCE_ULTRA: 1.0,
    TrainingPlanType.GRAVEL: 1.5,
}


def transition_key(week_start: date) -> WorkoutType:
    return TRANSITION_KEY_CYCLE[((week_start - ROTATION_EPOCH).days // 7) % len(TRANSITION_KEY_CYCLE)]


def key_types_for(phase: Phase, deload: bool, event: Event | None, week_idx_in_block: int,
                  week_start: date | None = None) -> list[WorkoutType]:
    if phase == Phase.RECOVERY:
        return []
    if deload:
        return [WorkoutType.TEMPO] if phase == Phase.BASE else [WorkoutType.THRESHOLD]
    if phase == Phase.BASE:
        return [WorkoutType.SWEET_SPOT] if week_idx_in_block % 2 else [WorkoutType.TEMPO, WorkoutType.SPRINT]
    if phase == Phase.BUILD:
        return [WorkoutType.THRESHOLD, WorkoutType.VO2MAX]
    if phase == Phase.SPECIFIC:
        return [WorkoutType.RACE_SPECIFIC, WorkoutType.VO2MAX]
    if phase == Phase.TAPER:
        return [WorkoutType.VO2MAX]
    return [transition_key(week_start) if week_start else WorkoutType.SWEET_SPOT]  # TRANSITION


from cycling_coach_engine.engine.return_protocol import _GENTLE_KEYS, _RETURN_RU, gap_text, return_context  # noqa: E402,F401


def key_quota(ctx: PlanningContext, week_start: date, plan: WeeklyPlan | None = None) -> list[WorkoutType]:
    """The weekly key quota is the one the plan was built with. Recomputing it from today's form or a sync failure
    would lower it after the fact and drop the second key as "already done". Without a stored one: week start."""
    if plan is not None and plan.key_types is not None:
        return list(plan.key_types)
    start = replace(ctx, today=min(ctx.today, week_start), intervals_stale=False)
    capacity = sum(resolve_day(start, week_start + timedelta(days=i)).capacity_min for i in range(7))
    return week_target(start, week_start, capacity, force_deload=plan.deload if plan else None).key_types


def week_target(ctx: PlanningContext, week_start: date, capacity_min: int,
                 force_deload: bool | None = None) -> WeekTarget:
    phase, ev, codes = phase_for(ctx, week_start)
    mode = ctx.prefs.training_plan_type
    expl: list[str] = []
    # the week target uses form at its start (end of Sunday): CTL drift during the week does not move it
    # or rebuild the remaining days for +/-10 TSS
    ctl = ctx.ctl(week_start - timedelta(days=1))
    if ctl is None:
        ctl = ctx.ctl()
    if ctl is None:
        # estimate from actual load over the last 28 days
        load28 = ctx.load_between(week_start - timedelta(days=28), week_start - timedelta(days=1))
        ctl = load28 / 28 if load28 else DEFAULT_CTL
        codes.append("ctl_estimated")
    if force_deload is not None and phase not in (Phase.TAPER, Phase.RECOVERY):
        deload, dcodes = force_deload, (["deload_kept_on_replan"] if force_deload else [])
        if not deload and (now := ctx.form()) is not None and now < VERY_LOW_FORM and phase != Phase.MAINTENANCE:
            deload, dcodes = True, ["deload_form_very_low"]  # fatigue dropped after the plan was built
    else:
        deload, dcodes = need_deload(ctx, week_start, phase)
    codes += dcodes
    if "deload_key_failures" in dcodes:  # put the real reason for the deload into the explanation, not only the code
        bad = [a for a in recent_keys(ctx, week_start) if a.outcome.value in _OUTCOME_RU]
        expl.append("deload: key sessions of the last 14 days: " + ", ".join(
            f"{a.planned_type.value if a.planned_type else 'workout'} {a.date:%d.%m} {_OUTCOME_RU[a.outcome.value]}"
            for a in bad))
    quality = planning_policy.history_quality(ctx, week_start)
    ramp = min(RAMP_CTL[phase], PLAN_RAMP_CAP.get(mode, RAMP_CTL[phase]))
    slow = planning_policy.slow_recovery(ctx)
    if not quality["complete"]:
        ramp = 0.0
        codes.append("history_incomplete_hold_growth")
        expl.append("no load data for " + ", ".join(f"{d:%d.%m}" for d in quality["no_load"]) +
                    ": unknown whether that was rest, load growth paused" if quality["no_load"] else
                    "not enough confirmed history or data is stale; load growth paused")
    if slow:
        ramp = 0.0
        codes.append("slow_recovery_hold_growth")
        expl.append("your history shows slow recovery: weekly load is not increased")
    if phase == Phase.TRANSITION and ramp > 0 and mode == TrainingPlanType.CLASSIC:
        # general fitness: smooth RAMP_CTL[TRANSITION] growth without constant threshold work;
        # same limits of +25 % over 4 weeks, deload and freezes from data/recovery
        codes.append("general_goal_gradual_growth")
    maintain = 7 * ctl
    calculation = {"ctl": ctl, "maintain": maintain, "ramp": ramp,
                   "capacity_min": capacity_min, "deload": deload, "phase": phase.value,
                   "review_scale": ctx.state.review_load_scale}
    if deload:
        target = 0.6 * maintain
        calculation["initial_target"] = target
        expl.append("deload week")
    elif phase == Phase.TAPER:
        race_week = ev is not None and (ev.date - week_start).days < 7
        factor = 0.45 if race_week else 0.65
        if ev is not None:  # taper corridor from the meta-analysis; incomplete history: previous factors
            factor, kb = kb_rules.taper_factor(week_start, ev.date, factor, bool(quality["complete"]))
            codes += kb.codes
            expl += kb.lines
        target = factor * maintain
        calculation["initial_target"] = target
        expl.append("taper to the event" + (" (race week: the event itself is not counted in the load limit)" if race_week else ""))
    elif phase == Phase.RECOVERY:
        target = 0.5 * maintain
        calculation["initial_target"] = target
        expl.append("recovery after the main event")
    else:
        target = maintain + 7 * ramp / CTL_WEEKLY_RESPONSE
        calculation["initial_target"] = target
        if target > maintain * 1.4:  # at low CTL an absolute ramp is too steep
            target = maintain * 1.4
            codes.append("target_capped_relative")
        # at most +25 % over actual load of the last 4 weeks
        load28 = ctx.load_between(week_start - timedelta(days=28), week_start - timedelta(days=1))
        if load28 > 0:
            cap = load28 / 4 * 1.25
            calculation["recent_load_cap"] = cap
            if target > cap:
                target = cap
                codes.append("target_capped_by_recent_load")
        if ctx.state.review_load_scale != 1.0:
            target *= ctx.state.review_load_scale
            codes.append("review_load_scale")
            # a raising scale must not lift the target over the relative or recent-load caps
            target = min(target, maintain * 1.4, calculation.get("recent_load_cap", target))
    sth = methodology.thresholds("season")
    week_end = week_start + timedelta(days=6)
    b_ev = next((b for b in season._active(ctx.events, Priority.B) if week_start <= b.date <= week_end), None)
    if b_ev and phase not in (Phase.TAPER, Phase.RECOVERY) and not deload:
        target *= sth.get("b_taper_load_ratio", 0.8)
        codes.append("b_event_taper")
        expl.append(f"short taper for B event \"{b_ev.name}\"")
    rec_ev = season.in_recovery(ctx.events, week_start)
    if rec_ev and rec_ev.priority != Priority.A and phase not in (Phase.TAPER, Phase.RECOVERY) and not deload:
        target = min(target, sth.get("recovery_load_ratio_b", 0.6) * maintain)
        codes.append(f"post_{rec_ev.priority.value.lower()}_race_recovery")
        expl.append(f"recovery after event \"{rec_ev.name}\"")
    # race week and recovery are already lighter than a return; the week before race week is not, so limits apply
    lightest = phase == Phase.RECOVERY or (phase == Phase.TAPER and ev is not None and (ev.date - week_start).days < 7)
    rs = ctx.state.return_protocol
    week_end_d = week_start + timedelta(days=6)
    rs_on = bool(rs and rs.confirmed and not rs.dismissed and rs.anchor <= week_end_d and return_protocol.end(rs) >= week_start)
    modes = [return_protocol.mode_on(rs, week_start + timedelta(days=i)) for i in range(7)] if rs_on else []
    rth = methodology.thresholds("return")
    if rs_on and not lightest:
        ratio = rth.get("long_easy_load_ratio", 0.55) if rs.tier == "long" else rth.get("easy_load_ratio", 0.6)
        if "easy" in modes:
            target = min(target, ratio * maintain)
        codes += [f"return_protocol_{rs.tier}", f"return_after_{rs.why}"]
        calculation["return_protocol"] = {"why": rs.why, "tier": rs.tier, "gap_days": rs.gap_days,
                                          "easy_days": modes.count("easy")}
        expl.append(f"Return {_RETURN_RU[rs.why]} ({gap_text(rs.gap_days)}): "
                    + ("easy Z1-Z2 days" if "easy" in modes else "") + (", then one moderate session" if "moderate" in modes else ""))
    ret = None if rs_on or (rs and rs.dismissed) else return_context(ctx, max(week_start, ctx.today))
    th = methodology.thresholds("recovery")
    if ret and not lightest and not deload:
        why, gap = ret
        target = min(target, th.get("return_load_ratio", 0.7) * maintain)
        codes.append(f"return_after_{why}")
        expl.append(f"Return {_RETURN_RU[why]} ({gap_text(gap)}): load at most "
                    f"{th.get('return_load_ratio', 0.7):.0%} of maintenance, shorter long ride")
        calculation["return"] = {"why": why, "gap_days": gap}
    # schedule capacity: IF about 0.7 on average gives about 49 TSS/hour
    cap_sched = capacity_min / 60 * 49
    calculation["schedule_cap"] = cap_sched
    if target > cap_sched:
        target = cap_sched
        codes.append("target_capped_by_schedule")
    block_week = weeks_since(ctx.state.block_start, week_start) + 1 if ctx.state.block_start else 1
    long_ride = phase not in (Phase.TAPER,) or (ev is not None and (ev.date - week_start).days >= 7)
    long_min = {Phase.BASE: 210, Phase.BUILD: 240, Phase.SPECIFIC: 270, Phase.TRANSITION: 180,
                Phase.RECOVERY: 120, Phase.TAPER: 150, Phase.MAINTENANCE: 180}[phase]
    key_types = key_types_for(phase, deload, ev, block_week, week_start=week_start)
    if mode != TrainingPlanType.CLASSIC and phase not in (Phase.TAPER, Phase.RECOVERY):
        codes.append(f"training_plan_{mode.value}")
        form = ctx.form()
        ready_for_hard = (quality["complete"] and quality["rides"] >= MIN_RIDES_FOR_SPECIALIZED_INTENSITY
                          and not slow and form is not None and form >= -20)
        if mode == TrainingPlanType.FTP_BUILDER:
            if not ev:
                long_min = 180
            key_types = list(FTP_KEY_CYCLE[(block_week - 1) % len(FTP_KEY_CYCLE)]) if ready_for_hard else [WorkoutType.SWEET_SPOT]
            # coaching heuristic: keys at most half of the weekly target (about 75 TSS each), otherwise the weekly limit cuts Z2
            # and leaves two hard days and rest; with a low target: one key and aerobic volume
            kth = methodology.thresholds("season")
            fit = int(target * kth.get("key_share_max", 0.5) / kth.get("key_load_est", 75))
            if len(key_types) > max(1, fit):
                key_types = key_types[:max(1, fit)]
                codes.append("key_quota_by_target")
        elif mode == TrainingPlanType.ENDURANCE_ULTRA:
            long_min = max(long_min, 300)
            key_types = []
        else:  # gravel: aerobic long ride plus a separate, recoverable dose of short climb efforts
            long_min = max(long_min, 240)
            key_types = [WorkoutType.ANAEROBIC if ready_for_hard else WorkoutType.TEMPO]
        if deload:
            # same policy as classic: one gentle key stays in a deload if the data allows
            key_types = [WorkoutType.TEMPO] if ready_for_hard and mode != TrainingPlanType.ENDURANCE_ULTRA else []
        elif not ready_for_hard and mode != TrainingPlanType.ENDURANCE_ULTRA:
            codes.append("training_plan_conservative")
            expl.append("Reducing intensity because of data or recovery")
    if deload:
        long_min = int(long_min * 0.7)
    if ev and ev.distance_km and phase == Phase.SPECIFIC:
        # long ride about 70-90 % of expected event duration at about 28 km/h (gravel about 22)
        speed = 22 if ev.discipline.value == "gravel" else 28
        long_min = max(long_min, min(420, int(ev.distance_km / speed * 60 * 0.8)))
    event_week = bool(ev and week_start <= ev.date < week_start + timedelta(days=7))
    if phase == Phase.TRANSITION and not deload and mode == TrainingPlanType.CLASSIC:
        codes.append("key_type_rotation")
    if "return_protocol" in calculation:
        long_min = min(long_min, th.get("return_long_ride_max_min", 120))
        if rs.tier == "long" or modes.count("easy") >= 5:
            long_ride = False
        if "moderate" in modes:
            key_types = [WorkoutType.TEMPO if mode == TrainingPlanType.GRAVEL else WorkoutType.SWEET_SPOT]
        elif "easy" in modes and modes.count(None) == 0:
            key_types = []  # whole week in easy days: no keys
    if "return" in calculation:
        long_min = min(long_min, th.get("return_long_ride_max_min", 120))
        if calculation["return"]["why"] == "illness" or calculation["return"]["gap_days"] >= th.get(
                "return_long_gap_days", 14):
            key_types = []
            long_ride = False
            expl.append("first week without key or long sessions: checking how normal riding is tolerated")
        elif key_types:
            gentle = WorkoutType.TEMPO if mode == TrainingPlanType.GRAVEL else WorkoutType.SWEET_SPOT  # from the plan type set
            key_types = [k for k in key_types if k in _GENTLE_KEYS][:1] or [gentle]
    return WeekTarget(
        phase=phase,
        block_week=block_week,
        target_load=round(target),
        calculation={**calculation, "limits": [x for x in codes if "capped" in x or "hold_growth" in x]},
        deload=deload,
        key_types=key_types,
        long_ride=long_ride and phase != Phase.RECOVERY,
        long_ride_min=long_min,
        strength_sessions=planning_policy.strength_count(ctx, week_start, strength_sessions_for(
            week_start.month, phase, (ev.date - week_start).days if ev else None)),
        event=ev,
        event_week=event_week,
        reason_codes=codes,
        explanation=expl,
    )
