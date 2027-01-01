# Game layer

`cycling_coach_engine.game` turns plans and rides into points, a weekly boss, a friends league, crowns and a few
jokes. The rider enters nothing: everything comes from the plan, the morning decision and synced rides.

**The rule: you win by doing what your own plan needs, not by riding more.** A planned rest day is a win. Training
through illness, adding load to the plan and ignoring an easier day are never rewarded.

The functions are pure: no network, files, clock or randomness. Results are recomputed from stored facts, so a second run
or a late ride credits nothing twice. The game never changes a plan. All limits are game rules chosen by the project,
not physiology, and following them is not a promise of better health or fitness.

Run [`examples/06_game.py`](../examples/06_game.py) to see every part on invented riders.

## What to store

| When | Call | Why |
|---|---|---|
| Right after `build_week` | `take_baseline(plan)` | The engine changes plans in place; the boss needs the original week |
| Every morning after `adapt_day` | `day_target(day, decision, baseline=...)` | This is what the day is judged by. Store it once; do not rebuild it in the evening |
| After `after_activity` lightened later days | pass its `reason_codes` as `replanned` on those mornings | The easing is measured from the original day |
| After rebuilding a week mid-way | `rebase(baseline, plan, from_date)` | Past days keep their history |
| Any time | `play_week(baseline, targets, activities, today=..., analyses=..., no_data=...)` | Points and boss of the week |

If no morning decision was stored, the original plan of that day is used. Today stays open and is scored tomorrow.

```python
from cycling_coach_engine import game

baseline = game.take_baseline(plan)                         # once a week
target = game.day_target(day, decision, baseline=baseline)  # once a day
week = game.play_week(baseline, targets, activities, today=today, analyses=analyses)
week.boss.status, game.league_points(week)
```

## Points of a day

0 to 100 for the day's total load against its target.

| Situation | Points | Reason code |
|---|---|---|
| 85 % of the target or more, rest kept | 100 | `day_on_target`, `rest_kept`, `eased_day_kept` |
| Less | proportional | `under_target` |
| More than 15 % (at least 10 TSS) above | fades to 0 | `over_target` |
| Eased day, ridden above the easier target | fades to 0 at the original load | `easing_ignored` |
| Told to rest by a red flag, rode more than 10 TSS | 0 | `easing_ignored` |
| Hard ride when the engine ruled out intensity | 0 | `intensity_ban_ignored` |
| Illness, injury or a red morning, any smaller load | 100 | `health_day_kept` |
| Right load, key work not completed (needs `analyses`) | 80 at most | `key_not_completed` |
| A ride without a known load, or no sync | none | `no_data` |

Easings smaller than 10 TSS are within the noise of a ride's load and are not policed, unless intensity was removed.
Rides of one day are added up. Two recordings of one workout count once. Strength training gets the nominal 35 TSS per
hour used by the plan, because gym recordings have no power.

## Boss of the week

- Health is the planned load of the week. When the engine lightens the week, the boss weakens by the same amount.
- A ride deals the load it covers, never more than the day's target. A completed key session adds a quarter.
- A kept rest day gives a shield. Shields cover one missed easy day a week, never a key session.
- Riding over an eased day takes damage away together with the points, down to none.
- Less load than planned during illness or injury is taken off the boss. If nothing is left, it stands down: no defeat.
- A week with nothing planned has no boss.

## Friends league

`league_points(week)` gives the week's points, `league_table(entries)` the table. Equal points share a place.

- A planned rest day counts as much as the average training day of that week, so skipping everything is worth nothing.
  Rest because of illness, injury or a red morning always counts in full.
- Points lost by defying an eased day are taken off twice.
- Up to two missing days in seven are filled with the rider's own average. With more, the rider is listed without a place.

Eight simulated weeks from the example, average per week. The riders and their habits are invented, so this shows that
the rules do what was intended, not how people behave.

| Rider | TSS | Points |
|---|---|---|
| Steady | 379 | 700 |
| Steady, half as fit | 206 | 700 |
| Ignores easing | 403 | 619 |
| Skips half | 88 | 360 |
| Overdoes | 688 | 219 |
| Weekends only | 124 | 200 |

## Crowns

10 seconds, 5 and 20 minutes, by percent of the rider's own earlier best, so a weaker rider can take one from a stronger.
No earlier record, no crown. Days on which the engine ruled out intensity do not count. There are no maps or segments.

`RideEfforts` needs real best efforts, `{seconds: watts}`. `Activity` does not carry them; do not fill them from average
power. Known limit: a first record from an easy ride is easy to beat.

## Collection

`trophies` lists beaten bosses and `achievements` a few awards, from finished weeks only. None of them counts consecutive
days. `exhibits` and `museum` show workouts the engine took off the plan, with the date and reason codes.

## Pro twin and comparisons

`pro_twin(ride, weight_kg)` finds the published professional effort closest to the ride's best efforts in W/kg, and
`held_line` says "You were Tadej Pogacar for 10 seconds": the longest given duration at that W/kg or above.

Every figure in `PRO_EFFORTS` has a source that was opened and read, and a label: `ride data` or `estimate`
(`rider's words` exists for figures you add). Weights behind W/kg are often claimed, not measured. Equal W/kg is not equal
ability: most of these efforts came late in long races. The riders are only named as the subject of published figures;
they have no connection with this project and do not endorse it.

`compare_ride(activity)` puts the climb in Everests, heartbeats against a diving blue whale and work in lifted elephants,
each with a formula and source. Heartbeats are an estimate: average heart rate times moving time. Missing data gives
"no data".

## Who may see what

| Public to friends | Private to the rider |
|---|---|
| `LeagueRow` (place, name, points), `Crown` (kind, holders, percent) | Everything else: targets, scores and their reason codes, boss, achievements, museum, crown attempts |

Reason codes can reveal an illness, so never publish them. A closed crown day looks the same as no ride.

Strava data: rides marked as coming from Strava never count for the league. The library cannot know where `RideEfforts` come
from, so set `shareable=False` for them. Check the terms of every data source yourself before showing one person's data to
another.
