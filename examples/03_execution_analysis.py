"""Scenario 3: compare planned intervals with a recorded power stream and adjust the week."""

from synthetic import FTP, MONDAY, context

import cycling_coach_engine as cce


def recording(workout: cce.Workout, work_factor: float) -> cce.execution.Series:
    watts = [step.mean_power * FTP * (work_factor if step.work else 1.0)
             for step in workout.flat_steps() for _ in range(step.duration_s)]
    return cce.recorded_series(list(range(len(watts))), watts)


def main() -> dict[str, cce.StreamExecution]:
    plan = cce.build_week(context(), MONDAY).plan
    session = next(s for d in plan.days for s in d.sessions if s.is_key and s.workout.items)
    results = {}
    for label, factor in (("on target", 1.0), ("10 % under target", 0.9)):
        execution = cce.evaluate(session.workout, recording(session.workout, factor), FTP)
        ride = cce.Activity(id=label, date=session.date, moving_time_s=session.workout.duration_min * 60,
                            load=session.load, has_power=True, intensity=0.8, np=200)
        analysis = cce.analyze(ride, session, FTP, execution)
        print(f"{session.workout.name}, ridden {label}: status={execution.status} "
              f"intervals={execution.hits}/{execution.total} outcome={analysis.outcome.value}")
        results[label] = execution
    return results


if __name__ == "__main__":
    main()
