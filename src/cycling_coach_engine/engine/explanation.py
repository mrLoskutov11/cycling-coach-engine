"""Plain explanation of an engine decision, with evidence limits and a concrete next step."""

from cycling_coach_engine.engine.daily import DailyDecision


def next_step(dec: DailyDecision) -> str:
    if dec.medical_advice:
        return "No training today; follow the medical advice above."
    if dec.ask_subjective:
        return "Before the key session, say how you feel today."
    if dec.alternative:
        return dec.alternative
    if dec.sessions and not any(s.status == "planned" for s in dec.sessions):
        if not any(s.status in ("done", "unverified") for s in dec.sessions):  # session cancelled, there was no ride
            return "No training today: the session was cancelled. Volume is not made up."
        return "The ride is already recorded; check its analysis. Do not make up volume."
    if not dec.sessions:
        return "Recover today; the next load will be checked against available data."
    return "Do today's session; the actual load will be checked after sync."


def lines(dec: DailyDecision) -> list[str]:
    confidence = dec.recovery.confidence if dec.recovery else "low"
    certainty = {
        "high": "Recovery data is complete",
        "medium": "Some recovery data is missing",
        "low": "Little recovery data; this does not confirm readiness",
    }[confidence]
    return [certainty + ".", "Next: " + next_step(dec).rstrip(".") + "."]


_TRIGGER = {
    "availability_change": "Available days or time changed",
    "pause": "A training break was accounted for",
    "travel_no_bike": "No bike during the trip",
    "new_event": "An event was added",
    "illness": "An illness report was accounted for",
    "illness_resolved": "A recovery-from-illness report was accounted for",
    "feedback_time": "You reported not having enough time",
    "memory_changed": "Memory of your preferences was updated",
    "user_request": "You asked to rebuild the plan",
    "plan_check": "Plan checked against fresh data",
}


_BOILERPLATE = ("block of", "this is a working guide value", "eftp differs", "strength:", "load is below the computed guide value")


def week_lines(reason: str, explanation: list[str], factors: dict, changed: bool) -> list[str]:
    signals = [_TRIGGER[x] for x in reason.split(",") if x in _TRIGGER]
    # block-wide notes repeat on every rebuild and are noise in a short answer; available on request
    signals += [x for x in explanation if not x.lower().startswith(_BOILERPLATE)][:2]
    why = "; ".join(dict.fromkeys(signals)) or "Based on available time and current load"
    evidence = []
    for item in factors.get("memory", []):
        evidence.append(f"{item['n']} observations, memory confidence estimate {item['confidence']:.0%}")
    confidence = factors.get("recovery_confidence", "low")
    certainty = {
        "high": "recovery data complete",
        "medium": "some recovery data missing",
        "low": "little recovery data; readiness not confirmed",
    }.get(confidence, "little recovery data; readiness not confirmed")
    reliability = "; ".join([certainty] + evidence)
    next_action = ("Follow the updated days and duration; if a constraint was misread, correct it"
                   if changed else "Continue the current plan; if a constraint was misread, correct it")
    return ["Why: " + why.rstrip(".") + ".", "Reliability: " + reliability + ".",
            "Next: " + next_action + "."]

