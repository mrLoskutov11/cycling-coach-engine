# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.1.0] - 2027-01-01

### Fixed

- `adapt_day` no longer schedules a ride into a time window shorter than 30 minutes (the private original did).

### Added

- Initial extraction of the planning engine from a private application, with English messages and neutral defaults:
  weekly planning, daily adaptation, missed-workout and load replanning, execution analysis, recovery assessment,
  return protocol, critical power, durability and event forecast.
- Apache-2.0 license and NOTICE.
- Synthetic examples, behaviour and golden regression tests, CI workflow.
