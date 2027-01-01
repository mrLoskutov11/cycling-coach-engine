"""Athlete response model: personal reaction to load (pure functions on top of coach memory).

Two dimensions, both through the shared `engine.memory` loop:
- recovery after a heavy day (`load_recovery`): morning HRV/resting HR against the 28-day personal baseline,
  fast/typical/slow, used by `adjust.load_response` (slow: keep->shorten; fast: shorten->keep);
- absorption of intensity per type (`{type}.response`): key-session execution (outcome + RPE, data quality),
  absorbing/struggling, used by `intensity.progress_level` (struggling postpones a level increase).
Thresholds: `athlete_response` section. Only active, confident insights affect decisions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import INTENSITY_TYPES, Outcome, WorkoutType
from cycling_coach_engine.domain.models import (
    Activity,
    ActivityAnalysis,
    CoachInsight,
    Evidence,
    MemoryObservation,
    Wellness,
)
from cycling_coach_engine.engine.feedback import overshoot_only
from cycling_coach_engine.engine.memory import DATA_CONFIDENCE, evidence_confidence, outcome_score
from cycling_coach_engine.engine.workout_facts import data_confidence

LOAD_RECOVERY = "load_recovery"
FAST, TYPICAL, SLOW = "fast", "typical", "slow"
INTENSITY_RESPONSE = "intensity_response"  # observation kind; insight key — f"{type}.response"
ABSORBING, STEADY, STRUGGLING = "absorbing", "steady", "struggling"


@dataclass(frozen=True)
class ResponsePolicy:
    heavy_ctl_ratio: float = 1.5
    heavy_min_tss: float = 80
    baseline_days: int = 28
    baseline_min: int = 7
    hrv_floor: float = 0.8  # HRV/baseline ratio at which recovery is 0
    rhr_ceiling: float = 6  # bpm above baseline at which recovery is 0
    min_each: int = 3
    fast_min: float = 0.85
    slow_max: float = 0.6
    intensity_window: int = 4
    struggling_max: float = 0.75
    struggling_rpe: float = 8.5
    absorbing_min: float = 0.95
    absorbing_rpe: float = 7
    active_confidence: float = 0.6
    min_observation_confidence: float = 0.5
    # Review of the recovery conclusion (developer heuristic): recent observations only, a margin from the
    # threshold (a mean on the boundary is no conclusion), fresh heavy days with normal recovery trigger review.
    recovery_window_days: int = 90
    recovery_margin: float = 0.05
    recovery_recent_n: int = 4

    @classmethod
    def load(cls) -> ResponsePolicy:
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in methodology.thresholds("athlete_response").items() if k in known})


def response_key(kind: WorkoutType) -> str:
    return f"{kind.value}.response"


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _upsert(existing: list[CoachInsight], key: str, now: datetime) -> CoachInsight | None:
    """Copy of an existing insight (or a new one); one withdrawn by the user is not revived."""
    if any(i.key == key and i.status == "retracted" for i in existing):
        return None
    prev = next((i for i in existing if i.key == key), None)
    return prev.model_copy() if prev else CoachInsight(key=key, statement="", created_at=now)


# ---------- recovery after a heavy day ----------
def recovery_score(w: Wellness | None, baseline: list[Wellness], pol: ResponsePolicy) -> tuple[float, float] | None:
    """(recovery 0..1, marker completeness 0..1) the morning after load; 1 means markers at baseline."""
    if w is None:
        return None
    parts = []
    hrv_base = [x.hrv for x in baseline if x.hrv]
    rhr_base = [x.resting_hr for x in baseline if x.resting_hr]
    if w.hrv and len(hrv_base) >= pol.baseline_min:
        parts.append(_clamp((w.hrv / mean(hrv_base) - pol.hrv_floor) / (1 - pol.hrv_floor)))
    if w.resting_hr and len(rhr_base) >= pol.baseline_min:
        parts.append(_clamp(1 - (w.resting_hr - mean(rhr_base)) / pol.rhr_ceiling))
    if not parts:
        return None
    return round(mean(parts), 2), (1.0 if len(parts) == 2 else 0.7)


def observe_load_recovery(wellness: list[Wellness], activities: list[Activity],
                          pol: ResponsePolicy | None = None) -> list[MemoryObservation]:
    """For each heavy day (load >= max(heavy_ctl_ratio*CTL, heavy_min_tss)): recovery the next morning."""
    pol = pol or ResponsePolicy.load()
    by_date = {w.date: w for w in wellness}
    acts: dict = {}
    for x in activities:
        acts.setdefault(x.date, []).append(x)
    out: list[MemoryObservation] = []
    for d in sorted(set(acts) | {w.date for w in wellness if w.day_load}):
        day = acts.get(d, [])
        w = by_date.get(d)
        load = w.day_load if w and w.day_load else sum(x.load or 0 for x in day)
        prior = [x for x in wellness if d - timedelta(days=pol.baseline_days) <= x.date < d]
        ctl = next((x.ctl for x in reversed(prior) if x.ctl is not None), None) or 40.0
        if load < max(pol.heavy_ctl_ratio * ctl, pol.heavy_min_tss):
            continue
        rs = recovery_score(by_date.get(d + timedelta(days=1)), prior, pol)
        if rs is None:
            continue
        score, markers = rs
        data = min((DATA_CONFIDENCE[data_confidence(x)] for x in day), default=0.7)  # only day_load: medium
        out.append(MemoryObservation(
            id=f"{LOAD_RECOVERY}:{d.isoformat()}", date=d, kind=LOAD_RECOVERY, ref=d.isoformat(), value=score,
            context={"day_tss": round(load, 1), "ctl": round(ctl, 1)},
            confidence=round(markers * max(data, 0.7), 2)))  # morning markers do not depend on activity streams
    return out


def load_recovery_insight(observations: list[MemoryObservation], existing: list[CoachInsight], now: datetime,
                          pol: ResponsePolicy | None = None) -> CoachInsight | None:
    pol = pol or ResponsePolicy.load()
    since = now.date() - timedelta(days=pol.recovery_window_days)
    obs = sorted((o for o in observations if o.kind == LOAD_RECOVERY and o.confidence >= pol.min_observation_confidence
                  and o.date >= since), key=lambda o: o.date)
    if len(obs) < pol.min_each:
        old = next((i for i in existing if i.key == LOAD_RECOVERY and i.status == "active"), None)
        if old is None:
            return None
        old.status, old.revised_at = "candidate", now  # too few recent heavy days: the conclusion is not applied
        old.statement = (f"too few recent heavy days in {pol.recovery_window_days} days ({len(obs)}): the recovery "
                         "conclusion is under review until new data")
        return old
    ins = _upsert(existing, LOAD_RECOVERY, now)
    if ins is None:
        return None
    avg = mean(o.value for o in obs)
    mg = pol.recovery_margin
    was_slow = any(i.key == LOAD_RECOVERY and i.value == SLOW and i.status == "active" for i in existing)
    if avg >= pol.fast_min:
        value, text, effect = FAST, "after heavy days HRV and resting HR are normal next morning: you recover fast", \
            avg - pol.fast_min
    elif avg <= pol.slow_max - mg or (was_slow and avg <= pol.slow_max + mg):  # hysteresis: protection is lifted only on clear data
        value, text, effect = SLOW, "after heavy days HRV/resting HR are clearly worse than baseline next morning: recovery " \
            "is slow", pol.slow_max - avg
    else:
        value, text, effect = TYPICAL, "recovery after heavy days is typical or borderline", 0.0
    # confidence from effect size, not only day count: a mean near the threshold does not give 0.9
    conf = min(evidence_confidence(len(obs), effect), round(0.5 + 2 * max(effect, mg), 2))
    recent = obs[-pol.recovery_recent_n:]
    contra = [o for o in obs if o.value > pol.slow_max + mg] if value == SLOW else []
    review = value == SLOW and len(recent) == pol.recovery_recent_n and mean(o.value for o in recent) > pol.slow_max + mg
    ins.value = value
    ins.statement = (f"{text} (recovery {avg:.0%}, {len(obs)} heavy days in {pol.recovery_window_days} days"
                     + (f"; against: {len(contra)}" if contra else "")
                     + ("; recent heavy days show normal recovery, conclusion under review" if review else "")
                     + ")")
    if review:
        conf = min(conf, pol.active_confidence - 0.01)
    ins.evidence = [Evidence(date=o.date, ref=o.ref, value=o.value, note=f"{o.context.get('day_tss', 0):.0f} TSS")
                    for o in sorted(obs, key=lambda o: o.date)][-12:]
    ins.confidence = conf
    ins.revised_at = now
    ins.status = "active" if conf >= pol.active_confidence and value != TYPICAL else "candidate"
    return ins


# ---------- absorption of intensity per type ----------
def observe_intensity(analyses: list[ActivityAnalysis], activities: list[Activity]) -> list[MemoryObservation]:
    """Key intense workouts: execution (outcome+RPE), RPE and activity data quality."""
    acts = {x.id: x for x in activities}
    out: list[MemoryObservation] = []
    for a in analyses:
        if not a.planned_is_key or a.planned_type not in (*INTENSITY_TYPES, WorkoutType.LONG_RIDE):
            continue
        if {"execution_unknown", "structure_not_followed"}.intersection(a.flags):
            continue
        if a.outcome not in (Outcome.COMPLETED, Outcome.PARTIAL, Outcome.FAILED):
            continue
        if a.feedback.get("reason") in ("time", "equipment", "weather"):
            continue
        if overshoot_only(a):  # intensity overshoot with full duration says nothing about whether it is hard to absorb
            continue
        x = acts.get(a.id)
        rpe = a.feedback.get("rpe")  # numeric RPE only; a verbal rating is handled separately without inventing a number
        out.append(MemoryObservation(
            id=f"{INTENSITY_RESPONSE}:{a.id}", date=a.date, kind=INTENSITY_RESPONSE, ref=a.id, value=outcome_score(a),
            context={"type": a.planned_type.value, "rpe": rpe if isinstance(rpe, (int, float)) else None,
                     "effort": a.feedback.get("effort"),
                     "execution": a.scores.get("execution")},
            confidence=DATA_CONFIDENCE[data_confidence(x)] if x else 0.7))
    return out


def intensity_insights(observations: list[MemoryObservation], existing: list[CoachInsight], now: datetime,
                       pol: ResponsePolicy | None = None) -> list[CoachInsight]:
    """Per type, the last intensity_window key sessions: struggling / absorbing / steady."""
    pol = pol or ResponsePolicy.load()
    by_type: dict[str, list[MemoryObservation]] = {}
    for o in sorted(observations, key=lambda o: o.date):
        if o.kind == INTENSITY_RESPONSE and o.confidence >= pol.min_observation_confidence:
            by_type.setdefault(o.context["type"], []).append(o)
    out = []
    for t, lst in by_type.items():
        recent = lst[-pol.intensity_window:]
        if len(recent) < pol.min_each:
            continue
        ins = _upsert(existing, f"{t}.response", now)
        if ins is None:
            continue
        score = mean(o.value for o in recent)
        rpes = [o.context["rpe"] for o in recent if o.context.get("rpe") is not None]
        rpe = mean(rpes) if len(rpes) >= pol.min_each else None
        if score <= pol.struggling_max or (rpe is not None and rpe >= pol.struggling_rpe):
            value, text = STRUGGLING, "are hard for you: level is not raised yet"
            effect = max(pol.struggling_max - score, 0.1 if rpe is not None and rpe >= pol.struggling_rpe else 0.0)
        elif score >= pol.absorbing_min and (rpe is None or rpe <= pol.absorbing_rpe):
            value, text, effect = ABSORBING, "are absorbed well", score - pol.absorbing_min + 0.05
        else:
            value, text, effect = STEADY, "are executed at working level", 0.0
        conf = evidence_confidence(len(recent), effect)
        rpe_txt = f", RPE {rpe:.1f}" if rpe is not None else ""
        ins.value = value
        ins.statement = f"{t}: {text} (execution {score:.0%}{rpe_txt}, {len(recent)} key sessions)"
        ins.evidence = [Evidence(date=o.date, ref=o.ref, value=o.value) for o in recent]
        ins.confidence = conf
        ins.revised_at = now
        ins.status = "active" if conf >= pol.active_confidence and value != STEADY else "candidate"
        out.append(ins)
    return out
