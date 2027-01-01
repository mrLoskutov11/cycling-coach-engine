# cycling-coach-engine

A typed Python library for adaptive endurance training planning: deterministic rules make every decision, each
decision carries machine-readable reason codes, and no account, network or language model is required.

> Status: early release (0.2.0). The API may change before 1.0. Licensed under [Apache-2.0](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/LICENSE).

## The problem

A static plan stops being right the first time you miss a workout, sleep badly or lose a training day. Tools that
adapt are usually closed services, desktop applications, or prompts that let a language model invent the numbers.
Developers who want adaptation inside their own product need a library: data in, an explained decision out.

## Who it is for

Developers of training apps, chat bots, self-hosted coaching tools and AI assistants, and people who want to study
or test training-adaptation rules in code.

## Features

- Weekly plan generation from fitness (CTL/ATL), goals, events, availability and recent training
- Periodization phases, load targets and an upper weekly load limit
- Daily adaptation to recovery signals (HRV, resting heart rate, sleep, form, illness, injury)
- Replanning after missed workouts, unplanned load or a manual move
- Planned-versus-actual analysis from activity summaries or second-by-second power
- Return-to-training protocol after a break (proposed, applied only once confirmed)
- Critical power fit, durability assessment and event-day fitness forecast
- Reason codes and factors on every planning decision
- Optional game layer: points, a weekly boss, a friends league and crowns for following your own plan, not for riding
  more ([docs/game.md](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/docs/game.md))

## What is different here

"Deterministic engine plus an LLM" is not unique; several projects do that. This one is a library rather than an
application or a prompt protocol: pydantic models in and out, one runtime dependency, no I/O, and the same inputs
always give the same outputs, checked by golden tests.

## Architecture

```mermaid
flowchart LR
    A[Your app: data import, storage, UI] --> B[domain models]
    B --> C[PlanningContext]
    C --> D[engine: pure functions]
    D --> E[plan, decision, reason codes]
    E --> A
    E -. facts only, optional .-> F[LLM phrases an explanation]
```

Details: [ARCHITECTURE.md](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/ARCHITECTURE.md).

## Install

Requires Python 3.11 or newer. The package is not on PyPI yet; install the tagged release from GitHub:

```bash
pip install "git+https://github.com/mrLoskutov11/cycling-coach-engine@v0.2.0"
```

Or from a source checkout: `pip install .`

## Quick start

```python
from datetime import date, time

import cycling_coach_engine as cce

monday = date(2031, 3, 3)
availability = [
    cce.Availability(id=f"w{d}", kind="template", weekday=d,
                     windows=[cce.TimeWindow(slot=cce.Slot.EVENING, start=time(18), max_min=90)])
    for d in range(7)
]
context = cce.PlanningContext(
    today=monday, profile=cce.AthleteProfile(), prefs=cce.Preferences(), state=cce.TrainingState(),
    ftp=250.0,
    wellness=[cce.Wellness(id="2031-03-03", date=monday, ctl=55, atl=55)],
    availability=availability,
)
result = cce.build_week(context, monday)
for day in result.plan.days:
    print(day.date, [session.workout.name for session in day.sessions])
print(result.reason_codes)
```

## Example input and output

The [weekly plan example](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/01_weekly_plan.py) uses a fictional athlete (CTL 55, FTP 250 W, about five rides
a week) and prints:

```text
phase=transition target=438 TSS planned=415 TSS
Mon 03.03  rest
Tue 04.03  Threshold 3×8′ (90 min, 92 TSS)
Wed 05.03  Strength (60 min, 35 TSS)
Thu 06.03  Z2 endurance (60 min, 44 TSS)
Fri 07.03  Z2 endurance (60 min, 44 TSS)
Sat 08.03  Z2 endurance (120 min, 91 TSS)
Sun 09.03  Long ride (165 min, 110 TSS)
```

![Example week](https://raw.githubusercontent.com/mrLoskutov11/cycling-coach-engine/main/docs/week.svg)

| Example | Shows | Expected result |
|---|---|---|
| [01_weekly_plan.py](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/01_weekly_plan.py) | Week generation | The week above |
| [02_adaptive_recovery.py](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/02_adaptive_recovery.py) | Low HRV before a key session | Normal day unchanged; poor recovery replaces intensity with endurance |
| [03_execution_analysis.py](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/03_execution_analysis.py) | Intervals versus power stream | On target: 3/3, completed. 10 % under: 0/3, failed |
| [04_explain_decision.py](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/04_explain_decision.py) | Why the week looks like this | Reason codes, sentences and factors as JSON |
| [05_ai_assistant.py](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/05_ai_assistant.py) | LLM integration without an API call | The prompt payload you would send |
| [06_game.py](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/06_game.py) | Game layer and a simulated league | The steady riders lead the league; the rider with the most TSS is near the bottom |

Run one after installing: `python examples/01_weekly_plan.py`.

## How decisions are made

1. Only code in `engine` changes workouts, dates, durations, targets or load.
2. Functions take data and return data. No network or storage, and decisions do not read the clock: `today` is an
   input. Only the `WeeklyPlan.created_at` stamp uses the current time.
3. Decisions return reason codes and factors, so they can be logged, translated and tested.
4. Thresholds live in [thresholds.json](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/src/cycling_coach_engine/thresholds.json). Many are project assumptions,
   not validated physiological constants.
5. A language model may phrase a decision. It must not alter it.

## Testing

```bash
pip install -e . pytest pytest-cov
pytest
```

The suite has behaviour tests for edge cases (missing data, invalid power, missed workouts, illness), golden
regression tests over synthetic scenarios, and tests that run every example.

## Limitations

- **Not medical advice.** The rules have not been clinically or scientifically validated.
- Without any fitness history the engine assumes CTL 40. Supply real `Wellness` data before trusting a target.
- After a break, `propose_return` only proposes; easy weeks apply after you set `confirmed=True`.
- FTP is an input. The engine never changes it.
- Fitness metrics (CTL, ATL) are inputs; the library does not compute them from files.
- No file import (FIT, GPX, TCX), no service connectors, no storage.
- Explanations and workout names are English strings; there is no localization layer yet.
- Designed around one athlete and cycling with power. Other uses are untested.
- Type checking of `engine` has several mypy error classes disabled; see [ROADMAP.md](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/ROADMAP.md).

## Using it with an AI assistant

Call the engine as a tool: build a `PlanningContext` from your data, run a function, pass the resulting facts and
reason codes to the model for wording. See [example 05](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/examples/05_ai_assistant.py).

## Contributing

Issues and pull requests are welcome: see [CONTRIBUTING.md](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/CONTRIBUTING.md). API overview: [docs/api.md](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/docs/api.md).

## Roadmap

See [ROADMAP.md](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/ROADMAP.md).

## License

[Apache-2.0](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/LICENSE). Third-party attribution is in [NOTICE](https://github.com/mrLoskutov11/cycling-coach-engine/blob/main/NOTICE).
