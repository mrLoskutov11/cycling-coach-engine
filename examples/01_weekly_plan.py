"""Scenario 1: build a training week from fitness, goals and availability."""

from synthetic import MONDAY, context, describe

import cycling_coach_engine as cce


def main() -> cce.WeekBuildResult:
    result = cce.build_week(context(), MONDAY)
    print(f"phase={result.plan.phase.value} target={result.plan.target_load:.0f} TSS "
          f"planned={result.plan.planned_load:.0f} TSS")
    for day in result.plan.days:
        print(describe(day))
    print("reason codes:", ", ".join(result.reason_codes))
    return result


if __name__ == "__main__":
    main()
