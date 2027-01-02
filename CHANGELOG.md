# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed

- Coach memory now applies `coach_memory.lookback_days` (180): observations older than that or dated after `now` no
  longer support an insight. An active insight without enough recent evidence becomes a candidate, so it stops
  influencing plans until new data. Reported by @GudavalliAchyuth in #3.

## [0.2.0] - 2027-01-02

### Added

- Game layer, `cycling_coach_engine.game`: daily points for matching the own plan, a weekly boss, a friends league,
  crowns by percent of the own record, achievements, a museum of unridden workouts, a pro twin of the day and sourced
  ride comparisons. Pure functions; they never change a plan. See `docs/game.md` and `examples/06_game.py`.

The engine and its golden outputs are unchanged.

## [0.1.0] - 2027-01-01

### Fixed

- `adapt_day` no longer schedules a ride into a time window shorter than 30 minutes (the private original did).

### Added

- Initial extraction of the planning engine from a private application, with English messages and neutral defaults:
  weekly planning, daily adaptation, missed-workout and load replanning, execution analysis, recovery assessment,
  return protocol, critical power, durability and event forecast.
- Apache-2.0 license and NOTICE.
- Synthetic examples, behaviour and golden regression tests, CI workflow.
