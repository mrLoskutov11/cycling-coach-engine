"""Post-workout feedback: one short question, matched against the facts.

Project rule: an answer alone does not change load. The level drops only when a failure due to load repeats
(2 of 3 comparable sessions) or an "all-out" answer is backed by the facts (power drop / under-completion).
Cutting a session because of time, equipment, weather or pain is not "could not do it"."""


from cycling_coach_engine.domain import models as m
from cycling_coach_engine.domain.enums import Outcome

# A verbal rating is stored as the `effort` category, not a number: "hard" is not "RPE 8".
# A numeric RPE is reduced to the same categories by CR-10 bands for decisions.
DIFFICULTY = {"easy": "Easy", "ok": "Normal", "hard": "Hard", "max": "All-out"}
RPE_BANDS = ((4, "easy"), (6, "ok"), (8, "hard"), (10, "max"))  # ≤4 / 5–6 / 7–8 / 9–10
REASONS = {"fatigue": "Load", "pain": "Pain", "time": "Time", "equipment": "Equipment", "other": "Other"}
LABELS = REASONS | {"fueling": "Fuelling", "weather": "Weather"}  # legacy values from older records
EXTERNAL = ("time", "equipment", "weather")  # forced shortening, not an inability to complete
FEEL_Q = "How did the session feel?"
REASON_Q = "What got in the way: load, pain, time, equipment or something else?"


def deviation(an: m.ActivityAnalysis) -> bool:
    return an.outcome in (Outcome.PARTIAL, Outcome.FAILED) or bool({"strong_fade", "too_intense"} & set(an.flags))


def rpe_of(a: m.Activity | None, an: m.ActivityAnalysis) -> int | None:
    """Numeric RPE reported by the athlete. A verbal answer is not an RPE."""
    v = an.feedback.get("rpe") or (a.rpe if a and an.feedback.get("effort") not in DIFFICULTY else None)
    return int(v) if isinstance(v, (int, float)) else None


def rate(a: m.Activity | None, an: m.ActivityAnalysis, *, rpe: int | None = None, effort: str | None = None) -> None:
    """The athlete's rating replaces the previous one. The platform RPE already seen is remembered so that the
    same value on the next sync is not a new answer."""
    if rpe is None and effort is None:
        return
    an.feedback = {k: v for k, v in an.feedback.items() if k not in ("rpe", "effort")}
    an.feedback |= {k: v for k, v in (("rpe", rpe), ("effort", effort)) if v is not None}
    an.feedback["rated_over"] = a.rpe if a else None


def take_intervals_rpe(a: m.Activity, an: m.ActivityAnalysis) -> None:
    """Platform RPE: taken if there was no rating, or it was changed there later."""
    if a.rpe is None or "rated_over" in an.feedback and a.rpe == an.feedback["rated_over"]:
        return
    for k in ("effort", "rated_over"):
        an.feedback.pop(k, None)
    an.feedback["rpe"] = a.rpe


def effort_of_rpe(rpe: float) -> str:
    return next(cat for top, cat in RPE_BANDS if rpe <= top)


def effort(a: m.Activity | None, an: m.ActivityAnalysis) -> str | None:
    """Category for engine decisions: verbal answer as is, numeric RPE by bands; else None."""
    if an.feedback.get("effort") in DIFFICULTY:
        return an.feedback["effort"]
    rpe = rpe_of(a, an)
    return effort_of_rpe(rpe) if rpe is not None else None


def effort_text(a: m.Activity | None, an: m.ActivityAnalysis) -> str | None:
    """Display form: a number as a number, a word as a word (no invented RPE)."""
    if (rpe := rpe_of(a, an)) is not None:
        return f"RPE {rpe}/10"
    return f"«{DIFFICULTY[an.feedback['effort']].lower()}»" if an.feedback.get("effort") in DIFFICULTY else None


def known_feel(a: m.Activity | None, an: m.ActivityAnalysis) -> bool:
    return effort(a, an) is not None or bool(a and a.feel) or bool(an.feedback.get("legs"))


def question(a: m.Activity | None, an: m.ActivityAnalysis, *, today, enabled: bool = True) -> str | None:
    """"feel": after a planned ride or strength without a rating; "reason": after a deviation or "all-out"."""
    if not enabled or (today - an.date).days not in (0, 1) or not an.planned_id:
        return None
    if needs_reason(a, an):
        return "reason"
    return None if known_feel(a, an) else "feel"


def needs_reason(a: m.Activity | None, an: m.ActivityAnalysis) -> bool:
    if an.feedback.get("reason"):
        return False
    return deviation(an) or effort(a, an) == "max"


_SHORTFALL_FLAGS = {"execution_unknown", "structure_not_followed", "different_workout", "cut_short", "strong_fade"}


def overshoot_only(an: m.ActivityAnalysis) -> bool:
    """Overshoot, not shortfall: the session was done in full time and the only reason for "partial" is IF above
    the cap (`too_intense`). That is not "could not complete the load". The athlete's own words about fatigue or
    "all-out" bring the failure back."""
    return (an.outcome == Outcome.PARTIAL and "too_intense" in an.flags and an.scores.get("duration", 0) >= 1.0
            and not _SHORTFALL_FLAGS & set(an.flags) and an.feedback.get("reason") != "fatigue"
            and effort(None, an) != "max")


def struggle(an: m.ActivityAnalysis) -> bool:
    """"Could not complete the load" (not "cut it short"): answer and facts agree."""
    if overshoot_only(an):
        return False
    reason = an.feedback.get("reason")
    if "execution_unknown" in an.flags and reason != "fatigue":
        return False
    if reason in EXTERNAL or reason == "pain":
        return False
    if {"structure_not_followed", "main_done", "cut_short"} & set(an.flags) and reason != "fatigue":
        return False  # a different ride, or shortened with intervals done, is not a failure; only the answer decides
    if an.outcome in (Outcome.FAILED, Outcome.PARTIAL):
        return True  # no answer: go by the facts
    return effort(None, an) == "max" and ("strong_fade" in an.flags or an.scores.get("execution", 1.0) < 0.95)
