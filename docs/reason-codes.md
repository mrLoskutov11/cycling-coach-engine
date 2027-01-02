# Weekly planning reason codes

`build_week` in `cycling_coach_engine.engine.weekly` records decision codes in `WeekBuildResult.reason_codes`. Each code names a constraint, fallback, or adaptation applied while building or replanning a week.

## Emitted directly in `engine/weekly.py`

### Replanning and frozen days

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `training_plan_frozen_key_downgrade` | Replanning after a `training_plan_type` change when a frozen planned intensity session is outside the new plan type's key quotas. | Downgrades the frozen session to `endurance`, clears `is_key`, marks it `flexible`, and records the adaptation reason. |
| `actual_key_recovery` | Replanning when a frozen planned intensity session is blocked by recovery (`recovery_blocked`) or the week's key quota is already filled by completed key work. | Downgrades the frozen session to `endurance`, clears `is_key`, and marks it `flexible`. |
| `rest_day_kept` | Replanning with `keep_rest_days` where at least one kept rest day falls in the frozen set. | Preserves those existing rest days instead of scheduling training on them. |

### Events

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `event_<priority>` | For each active planned `Event` scheduled in `future` (`event_A`, `event_B`, or `event_C` from `Priority`). | Places a `race` workout on the event date, removes any rest marker, and blocks adjacent days for key/long placement. |

### Long ride

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `long_already_in_week` | `tgt.long_ride` is enabled, and a frozen planned/done/unverified `long_ride` or a completed ride meeting `long_need` already exists in the week. | Skips scheduling another `long_ride`. |
| `long_skipped_red_flags` | The chosen `long_day` is `ctx.today` and today's recovery level is `"red"`. | Leaves `long_day` unset and does not add a `long_ride`. |
| `no_long_ride_window` | `tgt.long_ride` is enabled and not already completed, but no non-working/weekend day in `free` has at least `MIN_LONG_MIN` (150 min) capacity. | Skips the `long_ride` and adds an explanation note. |

### Rest days

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `deload_rest_days` | During a deload or `recovery` phase, after satisfying `min_rest_days_per_week`, when extra rest days are added to reach at least 2 rest days. | Marks additional free days as rest and prepends an explanation line. |

### Key sessions

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `weekly_intensity_budget_used` | `tgt.key_types` is non-empty, but `remaining_keys` returns no remaining key sessions for the week. | Skips adding new key sessions. |
| `key_spaced_after_long_actual` | Candidate key-session day is 1 or 2 days after a completed long ride of at least 240 min and 200 TSS. | Skips that day when searching for a key-session slot. |
| `no_slot_for_<type>` | No candidate day and time window satisfy spacing, availability, and recovery rules for a required key `WorkoutType` (`threshold`, `vo2max`, `sweet_spot`, `tempo`, `anaerobic`, `sprint`, `race_specific`). | Skips placing that key workout (later triggers `min_week_short_key` fallback if no key sessions were placed at all). |
| `key_day_by_habit` | First key session placed on a day other than `KEY_DAY_ORDER[0]` (Tuesday) because historical ride-rate ordering (`habits.key_day_order`) changed the day order. | Uses the athlete's historical weekday ride frequencies to order key-day candidates. |
| `min_week_short_key` | No key sessions were placed and none were already completed, so a single short key session (or `MIN_WEEK_FALLBACK` substitute in `classic` mode) fits in the best remaining window. | Places one capped short key session (up to 75 min, or `RACE_WEEK_KEY_MIN` in an A-race week). |

### Strength

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `strength_individualized` | Always emitted once per `build_week` call in the strength section. | Sets weekly strength target up to `tgt.strength_sessions` and logs why if 0. |
| `heavy_legs_48h_before_key` | A planned `"heavy_legs"` strength session falls within 48 hours before a key session or event. | Replaces `strength_kind` with `"upper_core"`. |
| `strength_kind_<kind>` | Emitted for each placed strength session (`strength_kind_heavy_legs`, `strength_kind_upper_core`, `strength_kind_full_body`, or other block-specific values from `strength.week_kinds`). | Records the selected `strength_kind` on the strength workout. |

### Volume, venue, safety, and load budget

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `post_key_duration_cap` | Inside `_fit_volume`, when scaling an `endurance` session on the day after a key session or actual intensity ride. | Caps that session's duration at 75 min. |
| `duration_bounded_by_history` | Always emitted once per `build_week` call during `_fit_volume`. | Bounds `endurance` and `long_ride` durations by day windows, `planning_policy.duration_cap`, and protocol caps. |
| `long_duration_from_objective` | Always emitted once per `build_week` call during `_fit_volume`. | Anchors `long_ride` resizing to the phase objective duration and `weekend_long_min` / `indoor_long_pref_max_min`. |
| `volume_at_limits` | After `_fit_volume` iterations, total future planned load remains at least 15% below `remaining_target`. | Leaves sessions at their capped durations and appends limiting reasons to the explanation. |
| `volume_above_limits` | After `_fit_volume` iterations, total future planned load remains at least 15% above `remaining_target`. | Leaves sessions at their minimum floor durations. |
| `indoor_by_habit` | An `any`-venue ride falls on a weekday/weekend group where historical `indoor_share` meets `habits.INDOOR_HABIT`. | Switches those planned rides to `Venue.INDOOR`. |
| `today_rest_red_flag` | `ctx.today` is in `future` and today's recovery assessment requires `rest`. | Removes planned sessions on `ctx.today` and marks today as rest. |
| `assignment_health_restricted` | `safety.enforce_plan` modifies or removes one or more sessions due to active health or injury restrictions. | Applies health/injury restrictions per date and appends a note. |
| `weekly_load_capped` | One or more non-frozen, non-race adjustable sessions are dropped because adding them exceeds `tgt.target_load * LOAD_HEADROOM`. | Removes lowest-priority adjustable sessions; if a day becomes empty, marks it `load_limited_rest`. |
| `protected_load_above_limit` | Even after dropping adjustable sessions, `committed` load from actuals, pinned days, and events exceeds `tgt.target_load * LOAD_HEADROOM`. | Adds no extra sessions and reports the committed load against the limit. |

### Memory insights

| Code | When it is emitted | Effect on the plan |
| --- | --- | --- |
| `memory_<key>` | An active insight matches `key_after_long`, `key_after_strength`, or `busy_weekday.<0-6>` (`avoid_key`). | Separates key sessions from long/strength days or avoids key work on that weekday, and adds the insight to `factors["memory"]`. |

## Forwarded from helpers

`build_week` also seeds `reason_codes` with codes returned by `week_target` (`engine/periodization.py`) and `eftp_scale` (`engine/intensity.py`), including:

- `periodization.py`: `race_week`, `deload_form_low`, `deload_form_very_low`, `deload_key_failures`, `deload_kept_on_replan`, `ctl_estimated`, `history_incomplete_hold_growth`, `slow_recovery_hold_growth`, `general_goal_gradual_growth`, `target_capped_relative`, `target_capped_by_recent_load`, `review_load_scale`, `b_event_taper`, `post_<priority>_race_recovery`, `return_protocol_<tier>`, `return_after_<why>`, `target_capped_by_schedule`, `training_plan_<mode>`, `key_quota_by_target`, `training_plan_conservative`, `key_type_rotation`.
- `intensity.py`: `eftp_above_ftp`, `eftp_below_ftp`, `eftp_consistent`, `ftp_update_suggested`, `eftp_advisory_only`.
