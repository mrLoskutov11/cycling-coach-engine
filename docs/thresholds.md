# Thresholds

Sources and assumptions behind values in [`src/cycling_coach_engine/thresholds.json`](../src/cycling_coach_engine/thresholds.json).

Entries marked **project assumption** are chosen heuristics, not values validated against published studies. Changing values is outside the scope of this reference.

## `recovery`

Used by `engine/recovery.py`, `engine/return_protocol.py` and `engine/periodization.py`.

| Key | Meaning | Unit | Value | Source |
|---|---|---|---|---|
| `baseline_days` | Rolling lookback window before day `d` for computing mean HRV and resting heart rate baselines | days | `28` | project assumption |
| `min_baseline_days` | Minimum valid HRV or resting heart rate readings in the baseline window required to compare today's value | days | `7` | project assumption |
| `hrv_low_ratio` | Ratio of today's HRV to the baseline mean strictly below which `hrv_low` is flagged | ratio | `0.8` | project assumption |
| `rhr_rise_bpm` | Resting heart rate increase above the baseline mean at or above which `rhr_high` is flagged | bpm | `6` | project assumption |
| `short_sleep_h` | Sleep duration strictly below which `short_sleep` is flagged (unless the sleep record is marked incomplete) | hours | `5` | project assumption |
| `sleep_score_low` | Watch sleep score strictly below which `poor_sleep_score` is flagged when `short_sleep` did not trigger | score (0–100) | `50` | project assumption |
| `sleep_quality_poor` | Intervals `sleep_quality` value (`1` excellent to `4` poor) at or above which `poor_sleep_score` is flagged | rating (1–4) | `4` | project assumption |
| `failed_key_window_days` | Lookback window before day `d` for a failed key session (excluding external causes) that flags `recent_key_failed` | days | `3` | project assumption |
| `return_gap_days` | Minimum consecutive days without a ride treated as a training break in `return_context` | days | `5` | project assumption |
| `return_long_gap_days` | Break length at or above which the fallback return week removes key sessions and the long ride | days | `14` | project assumption |
| `return_recent_days` | Lookback window in which a resolved illness or injury is treated as recent in `return_context` | days | `14` | project assumption |
| `return_load_ratio` | Maximum fraction of maintenance weekly load during the fallback return week | ratio | `0.7` | project assumption |
| `return_long_ride_max_min` | Upper cap on long-ride duration during a return-protocol or fallback return week | minutes | `150` | project assumption |
| `return_min_prior_rides` | Minimum rides in the 28 days before a break required to treat prior training as regular | rides | `3` | project assumption |
