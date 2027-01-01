"""Conservative coaching policies, not universal physiological thresholds."""
from __future__ import annotations

from datetime import date, timedelta

from cycling_coach_engine.domain.enums import GoalType, Phase, TrainingPlanType, WorkoutType
from cycling_coach_engine.engine import memory
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.context import PlanningContext

STRENGTH_MISS_LIMIT = 4  # strength missed in a row: stop planning it (no point piling up "missed")
AVOID_KEY_DAYS = 28  # key-session ban on a weekday after three misses: for one four-week block, not forever
HISTORY_DAYS = 28  # same history completeness window as the 4-week load limit (periodization)


def history_quality(ctx: PlanningContext, on: date) -> dict:
    """History completeness over 28 days. Unknown load (no day load either): weekly load growth is not computed;
    unknown duration (ride without details): only the long ride does not grow, since its load is already in CTL/ATL."""
    window = ctx.activities_between(on - timedelta(days=HISTORY_DAYS), on - timedelta(days=1))
    rides = [a for a in window if is_ride(a)]
    no_load = sorted({a.date for a in window if a.load is None and ctx.known_day_total(a.date) is None})
    no_time = sorted({a.date for a in window if a.moving_time_s <= 0})
    coverage = any(a.date <= on - timedelta(days=HISTORY_DAYS) for a in ctx.activities)
    return {"rides": len(rides), "incomplete": len(set(no_load) | set(no_time)), "no_load": no_load, "no_time": no_time,
            "stale": ctx.intervals_stale, "complete": bool(rides) and coverage and not no_load and not ctx.intervals_stale,
            "durations_known": not no_time, "known_minutes": round(sum(a.moving_time_s for a in rides) / 60)}


def _lifts(dates: list[date]) -> str:
    return f"{max(dates) + timedelta(days=HISTORY_DAYS + 1):%d.%m}: the day leaves the {HISTORY_DAYS}-day window"


def slow_recovery(ctx: PlanningContext) -> bool:
    ins = memory.signal(ctx.insights, "load_recovery")
    return bool(ins and ins.value == "slow")


def active_limits(ctx: PlanningContext) -> list[dict]:
    """Active load restrictions: what they limit, what they are based on, when and on what data they are reviewed."""
    from cycling_coach_engine.engine import response
    pol = response.ResponsePolicy.load()
    out: list[dict] = []
    if slow_recovery(ctx):
        ins = memory.signal(ctx.insights, "load_recovery")
        last = max((e.date for e in ins.evidence), default=None)
        out.append({"code": "slow_recovery", "basis": ins.statement,
                    "limits": "no growth of volume or long ride; no tempo in Z2; shorter hard blocks "
                              "(VO2 <=5', threshold <=10', SS <=15'); key sessions at least 3 days apart",
                    "review": f"every night after heavy days over {pol.recovery_window_days} days; last observation "
                              f"{last:%d.%m}" if last else "every night",
                    "lifts_when": f"average recovery > {pol.slow_max + pol.recovery_margin:.0%} or "
                                  f"{pol.recovery_recent_n} latest heavy days in a row with normal morning HRV/heart rate",
                    "helps": "morning HRV and resting heart rate after each heavy day"})
    hq = history_quality(ctx, ctx.today)
    if hq["stale"]:
        out.append({"code": "data_stale", "basis": "training data is stale; recent workouts may be missing",
                    "limits": "weekly load and long ride do not grow", "review": "on every sync",
                    "lifts_when": "after a successful data sync", "helps": "check access to the data source"})
    if hq["no_load"]:
        days = ", ".join(f"{d:%d.%m}" for d in hq["no_load"])
        out.append({"code": "history_incomplete", "basis": f"no load for {days}: unknown whether that was rest",
                    "limits": "weekly load and long ride do not grow", "review": "on every sync",
                    "lifts_when": f"{_lifts(hq['no_load'])}, or earlier if a record with load appears",
                    "helps": "connect the head unit directly: rides synced via Strava arrive without data"})
    elif hq["no_time"]:
        days = ", ".join(f"{d:%d.%m}" for d in hq["no_time"])
        out.append({"code": "durations_unknown", "basis": f"rides on {days} have no duration; "
                                                          "their load is counted",
                    "limits": "the long ride is not extended; weekly load grows by the usual rules",
                    "review": "on every sync", "lifts_when": _lifts(hq["no_time"]),
                    "helps": "connect the head unit directly"})
    if ctx.state.phase == Phase.TRANSITION and ctx.prefs.training_plan_type == TrainingPlanType.CLASSIC:
        out.append({"code": "general_goal", "basis": "no event or FTP goal: general fitness phase",
                    "limits": "weekly load grows gradually: CTL +1.5 a week, at most +25 % over 4 weeks; scheduled deloads", "review": "at every weekly plan",
                    "lifts_when": "the general goal stays; the dose is reviewed from actual completion and recovery",
                    "helps": "regular manageable sessions; no hours just for TSS"})
    if ctx.state.review_load_scale < 1.0:
        from cycling_coach_engine.engine.review import KEY_OK, OK_COMPLIANCE, REVIEW_WEEKS
        out.append({"code": "low_completion", "basis": f"{REVIEW_WEEKS}-week review: the plan was not fully completed",
                    "limits": f"weekly target x{ctx.state.review_load_scale:.2f}",
                    "review": f"review every {REVIEW_WEEKS} weeks",
                    "lifts_when": f"{OK_COMPLIANCE:.0%} or more of planned load and {KEY_OK:.0%} or more of key sessions completed",
                    "helps": "follow the plan or say when there is less time, so it adapts right away"})
    return out


def limits_text(limits: list[dict]) -> str:
    if not limits:
        return "No load restrictions now: the plan follows the usual rules."
    names = {"slow_recovery": "Slow recovery", "history_incomplete": "Incomplete history",
             "durations_unknown": "Rides without duration", "data_stale": "Stale data",
             "general_goal": "Goal: general fitness", "low_completion": "Plan completion"}
    parts = []
    for x in limits:
        parts.append(f"{names.get(x['code'], x['code'])}\n- Basis: {x['basis']}\n- Limits: {x['limits']}"
                     f"\n- Review: {x['review']}\n- Lifted when: {x['lifts_when']}\n- What helps: {x['helps']}")
    return "Active restrictions:\n\n" + "\n\n".join(parts) + \
        "\n\nFalling short of the TSS target is not a problem by itself: the weekly target already accounts for these."


def avoided_weekdays(state, on: date) -> list[int]:
    """Weekdays without key sessions after three misses in a row; the ban lifts itself after AVOID_KEY_DAYS."""
    since = state.avoid_key_since
    return [] if since and on >= since + timedelta(days=AVOID_KEY_DAYS) else list(state.avoid_key_weekdays)


def duration_cap(ctx: PlanningContext, on: date, kind: WorkoutType, *, allow_growth: bool = True) -> int:
    """Bounds on automated filling of TSS; explicit race durations are not constrained here."""
    if kind != WorkoutType.LONG_RIDE:
        return 75 if slow_recovery(ctx) else 120
    complete = [a.moving_time_s // 60 for a in ctx.activities_between(on - timedelta(days=42), on - timedelta(days=1))
                if is_ride(a) and a.moving_time_s >= 90 * 60 and a.data_quality != "empty"]
    recent = max(complete, default=150)
    # No duration progression from incomplete history or when recovery calls for holding the dose.
    hq = history_quality(ctx, on)
    mode = ctx.prefs.training_plan_type
    if mode == TrainingPlanType.ENDURANCE_ULTRA and (form := ctx.form()) is not None and form < -20:
        allow_growth = False
    growth = 0
    if allow_growth and not slow_recovery(ctx) and hq["complete"] and hq["durations_known"]:
        growth = 10 if mode == TrainingPlanType.GRAVEL else 15
    return min(ctx.prefs.weekend_long_min[1], recent + growth)


def block_objective(ctx: PlanningContext) -> dict:
    mode = ctx.prefs.training_plan_type
    goals = [g for g in ctx.goals if g.meta.active_on(ctx.today)]
    goal = next((g for g in goals if g.type == GoalType.FTP), None)
    if mode == TrainingPlanType.FTP_BUILDER or (mode == TrainingPlanType.CLASSIC and goal):
        objective = "Sustained work near threshold"
        metric = "Work-interval time at comparable power and feel; at least 3 comparable sessions"
    elif mode == TrainingPlanType.ENDURANCE_ULTRA or (mode == TrainingPlanType.CLASSIC
                                                     and any(g.type == GoalType.ENDURANCE for g in goals)):
        objective = "Endurance late in long rides"
        metric = "Heart-rate drift and feel on comparable long rides; at least 3 rides"
    elif mode == TrainingPlanType.GRAVEL:
        objective = "Long endurance and repeated short climbing efforts"
        metric = "Repeatability of short-interval power and recovery after long rides"
    else:
        objective = "Consistent completion and recovery"
        metric = ("Completion of comparable main work and recovery without decline; feel stays unknown"
                  if not ctx.prefs.workout_feedback_enabled else
                  "At least 3 comparable key sessions with effort 8/10 or less and no decline in recovery")
    return {"weeks": 4, "objective": objective, "metric": metric,
            "provisional": mode == TrainingPlanType.CLASSIC
            and not any(g.type in (GoalType.FTP, GoalType.ENDURANCE) for g in goals),
            "start": (ctx.state.focus_block_start or ctx.today).isoformat()}


def strength_count(ctx: PlanningContext, on: date, seasonal: int) -> int:
    if ctx.prefs.home_strength or seasonal == 0 or ctx.state.consecutive_missed_strength >= STRENGTH_MISS_LIMIT:
        return 0
    recent = [s for s in ctx.strength_history if on - timedelta(days=28) <= s.date < on]
    experienced = len(recent) >= 4 and bool(ctx.strength)
    desired = ctx.prefs.strength_sessions_per_week
    count = desired if desired is not None else (2 if experienced else 1)
    if slow_recovery(ctx) or (ins := memory.signal(ctx.insights, memory.KEY_AFTER_STRENGTH)) and ins.value == memory.POOR:
        count = min(count, 1)
    return min(seasonal, count)
