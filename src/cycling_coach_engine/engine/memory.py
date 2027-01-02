"""Coach memory: the shared adaptive loop (pure functions).

fact (activities/analyses + data confidence) -> MemoryObservation -> CoachInsight (evidence, confidence,
status) -> `signal()` as input of engine decisions (only active, confidence above threshold) -> reason code and
factors in the decision log. No conclusions from a single observation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import INTENSITY_TYPES, Outcome, WorkoutType
from cycling_coach_engine.domain.models import Activity, ActivityAnalysis, CoachInsight, Evidence, MemoryObservation
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.workout_facts import data_confidence

KEY_AFTER_LOAD = "key_after_load"  # observation kind and insight key: key session the day after a heavy one
POOR, TOLERANT, NEUTRAL = "poor", "tolerant", "neutral"

DATA_CONFIDENCE = {"high": 1.0, "medium": 0.7, "low": 0.4, "none": 0.0}


@dataclass(frozen=True)
class MemoryPolicy:
    min_each: int = 3
    min_diff: float = 0.15
    tolerant_max_diff: float = 0.05
    active_confidence: float = 0.6
    min_observation_confidence: float = 0.5
    heavy_prev_tss: float = 80
    light_prev_tss: float = 40
    lookback_days: int = 180

    @classmethod
    def load(cls) -> MemoryPolicy:
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in methodology.thresholds("coach_memory").items() if k in known})


# ---------- shared loop: evidence / confidence ----------
def outcome_score(a: ActivityAnalysis) -> float:
    """Execution score 0..1 from analysis outcome and RPE."""
    base = {Outcome.COMPLETED: 1.0, Outcome.PARTIAL: 0.6, Outcome.FAILED: 0.2}.get(a.outcome, 0.5)
    from cycling_coach_engine.engine.feedback import effort

    if effort(None, a) == "max":  # "all-out" verbally or RPE 9-10
        base -= 0.1
    return round(base, 2)


def evidence_confidence(n: int, effect: float) -> float:
    """Confidence grows with the number of observations and effect size, capped at 0.9."""
    return round(min(0.9, 0.4 + 0.05 * n + effect), 2)


def signal(insights: list[CoachInsight], key: str, pol: MemoryPolicy | None = None) -> CoachInsight | None:
    """An observation the engine may use: active and confident enough."""
    pol = pol or MemoryPolicy.load()
    found = [i for i in insights if i.key == key and i.status == "active" and i.confidence >= pol.active_confidence]
    return max(found, key=lambda i: (i.revised_at or i.created_at or datetime.min, i.confidence), default=None)


def signal_factors(ins: CoachInsight) -> dict:
    """Compact reference to an observation for decision factors."""
    return {"key": ins.key, "value": ins.value, "confidence": ins.confidence, "n": len(ins.evidence), "id": ins.id}


def _recent(rows: list, now: datetime, pol: MemoryPolicy) -> list:
    """Observations or analyses of the last `lookback_days` up to today, both ends included."""
    return [x for x in rows if now.date() - timedelta(days=pol.lookback_days) <= x.date <= now.date()]


def _suspend(existing: list[CoachInsight], key: str, now: datetime, pol: MemoryPolicy) -> CoachInsight | None:
    """Too little recent evidence: an active conclusion drawn from activities becomes a candidate again.
    One without such evidence was set by the user and does not expire."""
    prev = next((i for i in existing if i.key == key and i.status == "active"), None)
    if prev is None or all(e.ref == "user" for e in prev.evidence):
        return None
    return prev.model_copy(update={
        "status": "candidate", "revised_at": now,
        "statement": f"too few recent observations in {pol.lookback_days} days: the conclusion is not applied until new data"})


# ---------- observation: key session after a heavy day ----------
KEY_TYPES = frozenset(INTENSITY_TYPES) | {WorkoutType.LONG_RIDE}


def observe_key_after_load(analyses: list[ActivityAnalysis], activities: list[Activity]) -> list[MemoryObservation]:
    """For each analysed key session: load of the previous day and execution score."""
    by_day: dict = {}
    for x in activities:
        by_day.setdefault(x.date, []).append(x)
    out: list[MemoryObservation] = []
    for a in analyses:
        if not a.planned_is_key or a.planned_type not in KEY_TYPES:
            continue
        if {"execution_unknown", "structure_not_followed"}.intersection(a.flags):
            continue
        if a.outcome not in (Outcome.COMPLETED, Outcome.PARTIAL, Outcome.FAILED):
            continue
        if a.feedback.get("reason") in ("time", "equipment", "weather"):
            continue
        prev = by_day.get(a.date - timedelta(days=1), [])
        conf = min((DATA_CONFIDENCE[data_confidence(x)] for x in prev), default=1.0)
        out.append(MemoryObservation(
            id=f"{KEY_AFTER_LOAD}:{a.id}", date=a.date, kind=KEY_AFTER_LOAD, ref=a.id, value=outcome_score(a),
            context={"prev_day_tss": round(sum(x.load or 0 for x in prev), 1), "type": a.planned_type.value},
            confidence=conf))
    return out


def key_after_load_insight(observations: list[MemoryObservation], existing: list[CoachInsight], now: datetime,
                           pol: MemoryPolicy | None = None) -> CoachInsight | None:
    """Key sessions after a heavy day (>= heavy_prev_tss) versus after a light one (<= light_prev_tss).

    poor: clearly worse after heavy days; tolerant: no difference; neutral: in between (no effect).
    An observation deleted/withdrawn by the user is not revived. Returns the insight to store, None: nothing to update.
    """
    pol = pol or MemoryPolicy.load()
    if any(i.key == KEY_AFTER_LOAD and i.status == "retracted" for i in existing):
        return None
    obs = [o for o in _recent(observations, now, pol) if o.kind == KEY_AFTER_LOAD and o.confidence >= pol.min_observation_confidence]
    heavy = [o for o in obs if o.context.get("prev_day_tss", 0) >= pol.heavy_prev_tss]
    light = [o for o in obs if o.context.get("prev_day_tss", 0) <= pol.light_prev_tss]
    if len(heavy) < pol.min_each or len(light) < pol.min_each:
        return _suspend(existing, KEY_AFTER_LOAD, now, pol)
    hs, ls = mean(o.value for o in heavy), mean(o.value for o in light)
    diff = ls - hs
    if diff >= pol.min_diff:
        value, text = POOR, "key sessions the day after a heavy day are executed worse"
    elif diff <= pol.tolerant_max_diff:
        value, text = TOLERANT, "key sessions after a heavy day are executed no worse than usual"
    else:
        value, text = NEUTRAL, "key sessions after a heavy day are slightly worse; no conclusion yet"
    n = len(heavy) + len(light)
    conf = evidence_confidence(n, max(diff, 0.0))
    prev = next((i for i in existing if i.key == KEY_AFTER_LOAD), None)
    ins = prev.model_copy() if prev else CoachInsight(key=KEY_AFTER_LOAD, statement="", created_at=now)
    ins.value = value
    ins.statement = f"{text} (execution {hs:.0%} against {ls:.0%}, {n} sessions)"
    ins.evidence = [Evidence(date=o.date, ref=o.ref, value=o.value, note="heavy" if o in heavy else "light")
                    for o in sorted(heavy + light, key=lambda o: o.date)][-12:]
    ins.confidence = conf
    ins.revised_at = now
    ins.status = "active" if conf >= pol.active_confidence and value != NEUTRAL else "candidate"
    return ins

# Additional personal patterns use the same evidence/confidence/retraction policy.
KEY_AFTER_LONG = "key_after_long"
KEY_AFTER_STRENGTH = "key_after_strength"
BUSY_WEEKDAY = "busy_weekday"


def combination_observations(analyses: list[ActivityAnalysis], activities: list[Activity],
                             strength_days: set) -> list[MemoryObservation]:
    by_day: dict = {}
    for a in activities:
        by_day.setdefault(a.date, []).append(a)
    out = []
    for an in analyses:
        if not an.planned_is_key or an.planned_type not in KEY_TYPES:
            continue
        if {"execution_unknown", "structure_not_followed"}.intersection(an.flags):
            continue
        if an.outcome not in (Outcome.COMPLETED, Outcome.PARTIAL, Outcome.FAILED):
            continue
        # Time/mechanical issues do not constitute poor physiological response.
        if an.feedback.get("reason") in ("time", "equipment", "weather"):
            continue
        previous = by_day.get(an.date - timedelta(days=1), [])
        long = [a for a in previous if a.moving_time_s >= 150 * 60 and is_ride(a)]
        for key, exposed in ((KEY_AFTER_LONG, bool(long)),
                             (KEY_AFTER_STRENGTH, an.date - timedelta(days=1) in strength_days)):
            out.append(MemoryObservation(id=f"{key}:{an.id}", date=an.date, kind=key, ref=an.id,
                                         value=outcome_score(an), context={"exposed": exposed},
                                         confidence=min((DATA_CONFIDENCE[data_confidence(a)] for a in long),
                                                        default=0.7)))
    return out


def combination_insights(observations: list[MemoryObservation], existing: list[CoachInsight],
                         now: datetime, pol: MemoryPolicy | None = None) -> list[CoachInsight]:
    pol = pol or MemoryPolicy.load()
    out = []
    labels = {KEY_AFTER_LONG: "the day after a long ride", KEY_AFTER_STRENGTH: "the day after strength"}
    for key, label in labels.items():
        if any(i.key == key and i.status == "retracted" for i in existing):
            continue
        obs = [o for o in _recent(observations, now, pol) if o.kind == key and o.confidence >= pol.min_observation_confidence]
        exposed = [o for o in obs if o.context.get("exposed")]
        control = [o for o in obs if not o.context.get("exposed")]
        if min(len(exposed), len(control)) < pol.min_each:
            if suspended := _suspend(existing, key, now, pol):
                out.append(suspended)
            continue
        diff = mean(o.value for o in control) - mean(o.value for o in exposed)
        conf = evidence_confidence(len(obs), max(diff, 0))
        value = POOR if diff >= pol.min_diff else NEUTRAL
        prev = next((i for i in existing if i.key == key), None)
        ins = prev.model_copy(deep=True) if prev else CoachInsight(key=key, statement="", created_at=now)
        ins.value, ins.confidence = value, conf
        ins.statement = f"Key sessions {label} {'go worse' if value == POOR else 'show no consistent decline'} ({len(obs)} observations)."
        ins.evidence = [Evidence(date=o.date, ref=o.ref, value=o.value,
                                 note="exposed" if o.context.get("exposed") else "control")
                        for o in sorted(obs, key=lambda o: o.date)][-12:]
        ins.status = "active" if value == POOR and conf >= pol.active_confidence else "candidate"
        ins.revised_at = now
        out.append(ins)
    return out


def schedule_insights(analyses: list[ActivityAnalysis], existing: list[CoachInsight], now: datetime,
                      pol: MemoryPolicy | None = None) -> list[CoachInsight]:
    """Repeated explicit time constraints, never guessed from a missed activity alone."""
    pol = pol or MemoryPolicy.load()
    analyses = _recent(analyses, now, pol)
    out = []
    for wd in range(7):
        key = f"{BUSY_WEEKDAY}.{wd}"
        if any(i.key == key and i.status == "retracted" for i in existing):
            continue
        samples = [a for a in analyses if a.date.weekday() == wd and a.planned_is_key
                   and a.outcome in (Outcome.COMPLETED, Outcome.PARTIAL, Outcome.FAILED)]
        limited = [a for a in samples if a.feedback.get("reason") == "time"]
        prev = next((i for i in existing if i.key == key), None)
        supported = len({a.date for a in limited}) >= pol.min_each and len(limited) / max(len(samples), 1) >= 0.6
        if not supported and not prev:
            continue
        ins = prev.model_copy(deep=True) if prev else CoachInsight(key=key, statement="", created_at=now)
        ins.value, ins.confidence, ins.status = ("avoid_key", 0.8, "active") if supported else (NEUTRAL, 0.4, "candidate")
        ins.statement = f"On this weekday ({wd + 1}) there is regularly not enough time for a key session: {len(limited)} confirmations."
        ins.evidence = [Evidence(date=a.date, ref=a.id, value=1, note="user:time") for a in limited][-12:]
        ins.revised_at = now
        out.append(ins)
    return out
