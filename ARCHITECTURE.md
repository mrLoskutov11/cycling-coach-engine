# Architecture

## Layers

```text
your application  ->  cycling_coach_engine.domain  <-  cycling_coach_engine.engine
```

- `domain`: pydantic models and enums. No behaviour that depends on the outside world.
- `engine`: functions over those models. No I/O; decisions do not depend on the clock or randomness.
- `game`: an optional layer over stored plans and rides. It reads engine results; the engine never imports it.
- `methodology`: loads `thresholds.json`, the only package data.
- `__init__`: the public API. Anything not exported there or from `game` is internal and may change.

## Data flow

`PlanningContext` is the snapshot of everything known on `today`: profile, preferences, training state, FTP,
wellness history, activities and analyses, events, availability, injuries and health notes.

| Step | Function | Returns |
|---|---|---|
| Plan a week | `build_week` | `WeekBuildResult`: plan, target, reason codes, factors, explanation |
| Check recovery | `assess` | `RecoveryStatus` |
| Adapt a day | `adapt_day` | `DailyDecision` |
| Analyze a ride | `evaluate`, `analyze` | `StreamExecution`, `ActivityAnalysis` |
| React to a ride | `after_activity` | `AdjustResult` |
| React to a miss or move | `handle_missed`, `move_session` | `AdjustResult` |

The application persists plans and state and feeds them back on the next call. Some functions update the plan or
day object you pass in; pass a copy if you need the original.

## Main modules

`weekly` (week builder), `daily` (day adaptation), `adjust` (reaction to events), `periodization`, `season`,
`library` (workout templates), `recovery`, `hrv`, `safety`, `analysis`, `execution`, `plan_actual`, `performance`,
`response`, `cpw`, `durability`, `forecast`, `explanation`.

## Determinism

Identical inputs produce identical decisions. Workout identifiers are the exception: `PlannedWorkout.id` is
randomly generated, and `WeeklyPlan.created_at` is the current time. Golden tests ignore identifiers.

## Optional data

`PlanningContext.garmin` accepts per-night watch data used to judge whether a sleep record is complete, and some
functions skip activities whose data came through Strava. Both are inherited behaviour; neither needs any
connection to those services.

## Extension points

Write adapters in your application that map your source data to `Activity`, `Wellness` and the other models.
There is no plugin system.
