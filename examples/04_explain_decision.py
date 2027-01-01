"""Scenario 4: every decision comes with reason codes, plain-text explanation and the factors used."""

import json

from synthetic import MONDAY, context

import cycling_coach_engine as cce


def main() -> dict:
    result = cce.build_week(context(), MONDAY)
    report = {
        "reason_codes": result.reason_codes,
        "explanation": result.explanation,
        "factors": {k: result.factors[k] for k in ("phase", "target_load", "weekly_load_limit", "ctl", "recovery")},
    }
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    main()
