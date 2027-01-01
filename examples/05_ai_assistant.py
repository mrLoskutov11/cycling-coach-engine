"""Scenario 5: hand a finished decision to any language model.

The model receives facts and may only phrase them. No API is called here: `payload` is what you would send to the
provider (or local model) of your choice.
"""

import json

from synthetic import MONDAY, context

import cycling_coach_engine as cce

RULES = ("You explain a training decision that was already made. Do not change workouts, durations, power targets, "
         "load or dates, and do not add numbers that are not in the facts.")


def main() -> dict[str, str]:
    plan = cce.build_week(context(), MONDAY).plan
    key = next(d for d in plan.days if any(s.is_key for s in d.sessions))
    decision = cce.adapt_day(context(key.date, hrv_today=35, resting_hr_today=62, fatigue=100),
                             key.model_copy(deep=True), plan=plan)
    facts = {
        "date": decision.date.isoformat(),
        "changed": decision.changed,
        "sessions": [{"name": s.workout.name, "minutes": s.workout.duration_min, "load_tss": round(s.load)}
                     for s in decision.sessions if s.status == "planned"],
        "reason_codes": decision.reason_codes,
        "explanation": decision.explanation,
    }
    payload = {"system": RULES, "user": json.dumps(facts, indent=2)}
    print(payload["system"])
    print(payload["user"])
    return payload


if __name__ == "__main__":
    main()
