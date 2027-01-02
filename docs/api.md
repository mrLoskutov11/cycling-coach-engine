# API overview

Everything here is importable from `cycling_coach_engine`. The game layer, `cycling_coach_engine.game`, is described in
[game.md](game.md). Anything else is internal.

## Functions

### `adapt_day(ctx: PlanningContext, day: DayPlan, *, plan_type: TrainingPlanType | None = None, plan: WeeklyPlan | None = None) -> DailyDecision`

### `after_activity(ctx: PlanningContext, plan: WeeklyPlan, a: Activity, an: ActivityAnalysis, planned: PlannedWorkout | None, pol: LoadPolicy | None = None) -> AdjustResult`

Key stimulus outside a key day, unplanned/excess load: adjust the coming days.

### `analyze(a: Activity, planned: PlannedWorkout | None, ftp: float | None, stream: StreamExecution | None = None) -> ActivityAnalysis`

stream is execution from the power stream (engine.execution); without it, from detected intervals.

### `assess(ctx: PlanningContext, d: date | None = None) -> RecoveryStatus`

### `assess_durability(activities: list[Activity], today: date) -> Durability`

### `build_week(ctx: PlanningContext, week_start: date, *, existing: WeeklyPlan | None = None, from_date: date | None = None, reason: str = "weekly", keep_rest_days: frozenset[date] = frozenset()) -> WeekBuildResult`

Reason codes emitted in `WeekBuildResult.reason_codes` are documented in [reason-codes.md](reason-codes.md).

### `evaluate(w: Workout, s: Series, ftp: float) -> StreamExecution | None`

### `fit_critical_power(points: list[tuple[int, float]]) -> CPW | None`

### `forecast_event(ctx: PlanningContext, e: Event, planned: dict[date, float]) -> EventForecast`

### `handle_missed(ctx: PlanningContext, plan: WeeklyPlan, d: date, activities: list[Activity], matched_ids: set[str], opaque_dates: set[date] | frozenset[date] = frozenset()) -> AdjustResult`

Called in the evening: planned sessions of the day without a completed activity become missed.

### `match_planned(a: Activity, sessions: list[PlannedWorkout]) -> PlannedWorkout | None`

### `move_session(ctx: PlanningContext, plan: WeeklyPlan, src: PlannedWorkout, to: date) -> AdjustResult`

Move on request: content of `src` goes to day `to` of the same week, the easy workout of `to` (if any) goes to the freed day. Slots, ids and dates stay in place. Refusal is a `message` with the reason and a `move_refused_*` code, and the plan is not changed. Weekly load does not grow: it is a swap.

### `propose_return(ctx: PlanningContext, today: date) -> ReturnState | None`

Whether the protocol is needed today: a break/illness in the data or a manual input with no activity after.

### `recorded_series(time: list, watts: list) -> Series`

Recording stops (time jumps) are cut from the timeline and remembered; missing power is None.

### `resolve_day(ctx: PlanningContext, d: date) -> DayAvailability`

Weekly template + date overrides + travel + pause + illness.

### `week_start_of(d: date) -> date`

## `execution` module

Power-stream helpers: `recorded_series`, `evaluate`, `align`, `step_results`, `cadence_feedback`, `shortened`.

## `explanation` module

`lines(decision)` and `next_step(decision)` describe a `DailyDecision`; `week_lines(reason, explanation, factors,
changed)` summarizes a replanned week.

## Result types

| Type | Fields (`*` = required) |
|---|---|
| `AdjustResult` | changes, reason_codes, touched_dates, message, restructure, factors |
| `DailyDecision` | date, sessions, changed, reason_codes, explanation, alternative, weather, recovery, displaced_key, medical_advice, ask_subjective, factors |
| `EventForecast` | event, points, corridor, tsb, status, codes |
| `PlanningContext` | today, profile, prefs, state, ftp, wellness, garmin, variant_choices, workout_overrides, activities, analyses, events, availability, travel, injuries, health, goals, insights, strength, strength_history, forecasts, intervals_stale |
| `RecoveryStatus` | level, flags, reasons, no_intensity, rest, max_duration_min, avoid_provoking, medical_advice, confidence |
| `StreamExecution` | status, reason, hits, total, means, rmse, offset_s, interrupted, unreached, parts, flexible_intervals, steps |
| `WeekBuildResult` | plan, target, reason_codes, factors, explanation, ftp_note |

## Models

| Type | Fields (`*` = required) |
|---|---|
| `Activity` | schema_version, id\*, date\*, start_time, type, name, moving_time_s, elapsed_time_s, distance_km, elevation_m, load, intensity, np, avg_power, avg_hr, max_hr, avg_cadence, decoupling, commute, trainer, has_hr, has_power, rpe, feel, intervals, fit_coverage, local_fit_sha256, metrics_ready, analyzed, reconcile_pending, is_race, source, paired_event_id, device_name, first_seen, power_zone_secs, sweet_spot_secs, hr_zone_secs, variability_index, work_kj, work_above_ftp_kj, efficiency_factor, polarization_index, carbs_used_g, calories, ftp_at_time, eftp_at_time, avg_temp, max_wbal_depletion_kj, data_quality, provenance, derived_from, hydrated_at, api_restricted, streams_checked, power_halves, halves_checked, decoupling_source |
| `ActivityAnalysis` | schema_version, id\*, date\*, planned_id, planned_type, planned_is_key, planned_date, match_basis, planned_snapshot, input_fingerprint, stimulus_type, stimulus_minutes, verdict, power_retry_pending, power_checked_at, outcome\*, scores, flags, summary_lines, load_delta, feedback, transcript, pending_report, interval_execution |
| `ActivityInterval` | start_s, duration_s\*, avg_power, avg_hr, avg_cadence, is_work, np, max_hr, zone, decoupling, grade_pct |
| `AthleteProfile` | schema_version, id, name, height_cm, typical_weight_kg, timezone, base_location_label, disciplines, experience_notes |
| `Availability` | schema_version, id, kind\*, weekday, date, windows, working_day, tentative, unavailable, note, meta |
| `DayPlan` | date\*, sessions, rest, load_limited_rest, note, training_plan_type |
| `Event` | schema_version, id, name\*, date\*, priority, discipline, distance_km, elevation_m, duration_min, status, activity_id, meta |
| `Goal` | schema_version, id, type\*, description, target_value, meta |
| `HealthEntry` | schema_version, id, date\*, kind, feeling, severity, above_neck_only, fever, notes, resolved_on, meta |
| `InjuryEntry` | schema_version, id, body_area\*, side, severity, start_date\*, duration_note, provoking_activity, affected_bike, status, resolved_on, notes, observations, meta |
| `PlannedWorkout` | schema_version, id, date\*, slot\*, workout\*, venue, is_key, flexible, external_id, intervals_event_id, delivery, reason, variant, moved_from, status, base_workout, basis, replacement_history, alternative |
| `Preferences` | schema_version, id, training_plan_type, workout_feedback_enabled, subjective_check, weekend_long_min, indoor_long_pref_max_min, indoor_long_hard_max_min, min_rest_days_per_week, allow_double_days, strength_sessions_per_week, home_strength, outdoor_min_temp_c, outdoor_max_precip_mm_h, outdoor_max_precip_prob, outdoor_max_wind_ms |
| `Repeat` | count\*, steps\* |
| `ReturnState` | why\*, gap_days\*, tier\*, anchor\*, easy_days\*, moderate, ftp_check, confirmed, dismissed |
| `Step` | duration_s\*, power_low, power_high, kind, cadence_low, cadence_high, text, work |
| `TimeWindow` | slot\*, start, max_min\*, typical_min, venue |
| `TrainingState` | schema_version, id, exp_cp, exp_w_prime, exp_cpw_on, phase, block_start, focus_block_start, last_deload_week, consecutive_missed_key, consecutive_missed_strength, target_scale, target_scale_reason, ftp_suggestion, review_load_scale, type_scale, type_format, type_adjusted_on, return_protocol, manual_return, manual_return_on, paused_until, pause_reason, levels, avoid_key_weekdays, avoid_key_since, missed_key_weekdays |
| `WeeklyPlan` | schema_version, id\*, week_start\*, version, status, phase\*, training_plan_type, block_week, deload, target_load\*, key_types, days\*, reason, created_at |
| `Wellness` | schema_version, id\*, date\*, ctl, atl, ramp_rate, eftp, weight, resting_hr, hrv, sleep_secs, sleep_score, sleep_quality, readiness, soreness, fatigue, stress, w_prime, p_max, day_load, source |
| `Workout` | name\*, kind\*, objective, training_level, items, indoor_ok, outdoor_ok, notes, strength_plan, strength_kind, planned_duration_s |

## Enums

- `Discipline`: `road`, `gravel`, `any`
- `GoalType`: `race_prep`, `ftp`, `endurance`, `general`, `body_comp`
- `Outcome`: `unverified`, `completed`, `partial`, `failed`, `unplanned`, `commute`
- `Phase`: `base`, `build`, `specific`, `taper`, `recovery`, `transition`, `maintenance`
- `Priority`: `A`, `B`, `C`
- `Slot`: `morning`, `evening`, `day`
- `TrainingPlanType`: `classic`, `ftp_builder`, `endurance_ultra`, `gravel`
- `Venue`: `indoor`, `outdoor`, `any`, `gym`
- `WorkoutType`: `rest`, `recovery`, `endurance`, `tempo`, `sweet_spot`, `threshold`, `vo2max`, `anaerobic`, `sprint`, `long_ride`, `race_specific`, `strength`, `race`
