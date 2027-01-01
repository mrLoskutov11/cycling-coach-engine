"""Scenario 2: the same planned session on a good morning and after a bad one."""

from synthetic import MONDAY, context, describe

import cycling_coach_engine as cce


def main() -> tuple[cce.DailyDecision, cce.DailyDecision]:
    plan = cce.build_week(context(), MONDAY).plan
    key = next(d for d in plan.days if any(s.is_key for s in d.sessions))
    fresh = cce.adapt_day(context(key.date), key.model_copy(deep=True), plan=plan)
    tired = cce.adapt_day(context(key.date, hrv_today=35, resting_hr_today=62, fatigue=100),
                          key.model_copy(deep=True), plan=plan)
    for label, decision in (("normal morning", fresh), ("low HRV, high resting HR", tired)):
        print(f"{label}: changed={decision.changed}")
        print("  " + describe(cce.DayPlan(date=decision.date, sessions=decision.sessions)))
        print("  reason codes:", ", ".join(decision.reason_codes) or "-")
    return fresh, tired


if __name__ == "__main__":
    main()
