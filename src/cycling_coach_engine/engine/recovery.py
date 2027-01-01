"""Recovery assessment and red flags.

Levels: green keeps the plan; amber may soften a key session; red overrides the plan.
Thresholds are conservative and deliberately simple (explainability over precision).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean

from cycling_coach_engine import methodology
from cycling_coach_engine.domain import models as m
from cycling_coach_engine.engine import hrv as hrv_series
from cycling_coach_engine.engine.context import PlanningContext

GREEN, AMBER, RED = "green", "amber", "red"


@dataclass
class RecoveryStatus:
    level: str = GREEN
    flags: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    no_intensity: bool = False
    rest: bool = False
    max_duration_min: int | None = None
    avoid_provoking: list[str] = field(default_factory=list)  # activity kinds to avoid (e.g. "run", "long_ride")
    medical_advice: bool = False
    confidence: str = "high"  # completeness of objective markers: high/medium/low

    def raise_to(self, level: str) -> None:
        order = {GREEN: 0, AMBER: 1, RED: 2}
        if order[level] > order[self.level]:
            self.level = level


def active_health(ctx: PlanningContext, d: date) -> list[m.HealthEntry]:
    return [
        h for h in ctx.health
        if h.meta.active_on(d) and h.date <= d and (h.resolved_on is None or h.resolved_on >= d)
        and (h.meta.effective_to is None or h.meta.effective_to >= d)
        and (h.kind == "illness" or (d - h.date).days <= 14)
    ]


def active_injuries(ctx: PlanningContext, d: date) -> list[m.InjuryEntry]:
    return [i for i in ctx.injuries if i.status != "resolved" and i.start_date <= d and i.meta.active_on(d)
            and (i.meta.effective_to is None or i.meta.effective_to >= d)]


def injury_trend(inj: m.InjuryEntry) -> str:
    obs = sorted((o for o in inj.observations if o.severity is not None), key=lambda o: o.date)
    if len(obs) < 2:
        return "single"
    sev = [o.severity for o in obs]
    if sev[-1] > sev[0]:
        return "worsening"
    if sev[-1] < sev[0]:
        return "improving"
    return "stable"


def _apply_pain_policy(st: RecoveryStatus, body_area: str, severity: int | None, *,
                       trend: str = "single", repeated: bool = False, provoking_activity: str | None = None,
                       days_since: int = 0) -> None:
    """The same deterministic restrictions for real observations and read-only scenarios.
    Unknown pain severity: rest on the day of the report, then no intensity until clarified."""
    if severity is None:
        st.flags.append("injury_severity_unknown")
        st.raise_to(AMBER)
        st.no_intensity = True
        st.rest = st.rest or days_since == 0
        if provoking_activity:
            st.avoid_provoking.append(provoking_activity)
        st.reasons.append(f"pain in {body_area}: severity not given; "
                          + ("clarify it first" if days_since == 0 else "no intensity until you clarify (0-10)"))
    elif severity >= 7:
        st.raise_to(RED)
        st.rest = True
        st.medical_advice = True
        st.flags.append("injury_severe")
        st.reasons.append(f"severe pain: {body_area}")
    elif severity >= 4 or trend == "worsening" or repeated:
        st.raise_to(RED if trend == "worsening" else AMBER)
        st.no_intensity = st.no_intensity or trend == "worsening" or severity >= 5
        if provoking_activity:
            st.avoid_provoking.append(provoking_activity)
        st.flags.append("injury_persistent" if repeated or trend == "worsening" else "injury_moderate")
        st.reasons.append(f"pain in {body_area} ({'worsening' if trend == 'worsening' else 'recurring' if repeated else 'moderate'})")
        if repeated or trend == "worsening":
            st.medical_advice = True
            st.max_duration_min = min(st.max_duration_min or 999, 90)
    else:
        st.flags.append("injury_minor")
        st.reasons.append(f"mild discomfort: {body_area}")
        if provoking_activity:
            st.avoid_provoking.append(provoking_activity)


def pain_scenario(body_area: str, severity: int | None = None) -> RecoveryStatus:
    """Compute a conditional restriction without constructing/storing a symptom or touching a plan."""
    st = RecoveryStatus()
    _apply_pain_policy(st, body_area, severity)
    return st


def assess(ctx: PlanningContext, d: date | None = None) -> RecoveryStatus:
    d = d or ctx.today
    st = RecoveryStatus()
    from cycling_coach_engine.engine.stimulus import recovery_blocked

    if recovery_blocked(ctx, d):
        st.no_intensity = True
        st.flags.append("actual_key_recovery")
        st.reasons.append("recovery after actual intense work")

    # --- illness ---
    for h in active_health(ctx, d):
        if h.kind == "illness":
            if h.fever or h.above_neck_only is False or h.severity >= 6:
                st.raise_to(RED)
                st.rest = True
                st.flags.append("illness_systemic")
                st.reasons.append("illness (fever / symptoms below the neck): rest")
            elif h.above_neck_only is True and h.fever is False:
                st.raise_to(RED)
                st.no_intensity = True
                st.max_duration_min = 60
                st.flags.append("illness_mild")
                st.reasons.append("mild cold: easy Z2 up to 60 min only")
            else:
                st.raise_to(RED)
                st.rest = True
                st.no_intensity = True
                st.flags.append("illness_uncertain")
                st.reasons.append("illness symptoms not specified: state temperature and symptoms before training")
        elif h.kind in ("alcohol", "poor_sleep", "jet_lag", "life_stress", "fatigue") and (d - h.date).days <= 1:
            st.raise_to(AMBER)
            st.flags.append(h.kind)
            st.reasons.append({"alcohol": "alcohol the day before", "poor_sleep": "poor sleep",
                               "jet_lag": "time-zone change", "life_stress": "high stress",
                               "fatigue": "general fatigue"}[h.kind])
            if h.severity >= 7:
                st.raise_to(RED)
                st.no_intensity = True

    # Existing return policy also applies to daily adaptation across week boundaries.
    for h in ctx.health:
        if (h.kind == "illness" and h.meta.active_on(d) and h.resolved_on
                and 0 <= (d - h.resolved_on).days <= 2):
            st.raise_to(AMBER)
            st.no_intensity = True
            # same limit as with a mild cold: right after illness no more than during it
            st.max_duration_min = min(st.max_duration_min or 999, 60)
            st.flags.append("return_after_illness")
            st.reasons.append("first days after illness: no high intensity, up to 60 min")

    # return protocol: easy Z1-Z2 days without intensity
    from cycling_coach_engine.engine import return_protocol

    rs = ctx.state.return_protocol
    if rs and rs.confirmed and not rs.dismissed and return_protocol.mode_on(rs, d) == "easy":
        st.no_intensity = True
        st.max_duration_min = min(st.max_duration_min or 10**6,
                                  int(methodology.thresholds("return").get("easy_max_duration_min", 90)))
        st.flags.append("return_protocol_easy")
        st.reasons.append("return after a break: easy Z1-Z2 days")

    # --- pain / injury ---
    for inj in active_injuries(ctx, d):
        trend = injury_trend(inj)
        recent = [o for o in inj.observations if (d - o.date).days <= 14]
        repeated = len(recent) >= 3
        last = max((o.date for o in inj.observations if o.date <= d), default=inj.start_date)
        _apply_pain_policy(st, inj.body_area, inj.severity, trend=trend, repeated=repeated,
                           provoking_activity=inj.provoking_activity, days_since=(d - last).days)

    # --- objective metrics (thresholds.recovery) ---
    th = methodology.thresholds("recovery")
    today_w = next((w for w in ctx.wellness if w.date == d), None)
    base = [w for w in ctx.wellness if d - timedelta(days=th["baseline_days"]) <= w.date < d]
    shift = hrv_series.source_shift(ctx.wellness, d)  # device/app change: the old baseline no longer applies
    hrv_base = [w.hrv for w in base if w.hrv is not None and 5 <= w.hrv <= 250
                and (shift is None or w.date >= shift)]
    rhr_base = [w.resting_hr for w in base if w.resting_hr is not None and 25 <= w.resting_hr <= 120]
    hrv_ok = bool(today_w and today_w.hrv is not None and 5 <= today_w.hrv <= 250
                  and len(hrv_base) >= th["min_baseline_days"])
    if shift is not None and not hrv_ok:
        st.flags.append("hrv_source_change")
    rhr_ok = bool(today_w and today_w.resting_hr is not None and 25 <= today_w.resting_hr <= 120
                  and len(rhr_base) >= th["min_baseline_days"])
    sleep_secs = today_w.sleep_secs if today_w and today_w.sleep_secs is not None and 0 < today_w.sleep_secs <= 86400 else None
    sleep_score = today_w.sleep_score if today_w and today_w.sleep_score is not None and 0 <= today_w.sleep_score <= 100 else None
    sleep_quality = today_w.sleep_quality if today_w and today_w.sleep_quality in (1, 2, 3, 4) else None
    sleep_ok = sleep_secs is not None or sleep_score is not None or sleep_quality is not None
    hrv_drop = rhr_rise = False
    if hrv_ok:
        ratio = today_w.hrv / mean(hrv_base)
        if ratio < th["hrv_low_ratio"]:
            hrv_drop = True
            st.flags.append("hrv_low")
            st.reasons.append(f"HRV {today_w.hrv:.0f} below baseline ({mean(hrv_base):.0f})")
    if rhr_ok:
        delta = today_w.resting_hr - mean(rhr_base)
        if delta >= th["rhr_rise_bpm"]:
            rhr_rise = True
            st.flags.append("rhr_high")
            st.reasons.append(f"resting heart rate +{delta:.0f} bpm above baseline")
    if hrv_drop and rhr_rise:
        st.raise_to(RED)
        st.no_intensity = True
        st.reasons.append("HRV and resting heart rate both out of range")
    elif hrv_drop or rhr_rise:
        st.raise_to(AMBER)
    if (hrv_drop or rhr_rise) and any(h.kind == "illness" and h.resolved_on and 0 <= (d - h.resolved_on).days <= 14
                                      for h in ctx.health):
        st.raise_to(AMBER)
        st.no_intensity = True  # after illness HRV or resting HR worse than baseline: intensity paused
        st.flags.append("return_illness_hold")
        st.reasons.append("after illness HRV or resting heart rate is worse than baseline: intensity paused")
    g_sleep = ctx.garmin[d].sleep if d in ctx.garmin else None  # the watch only judges record completeness; duration comes from the platform
    if (sleep_secs is not None and sleep_secs < th["short_sleep_h"] * 3600
            and g_sleep is not None and g_sleep.complete is False):
        st.flags.append("sleep_record_incomplete")  # not a "short night": the watch did not measure a noticeable part of sleep
        st.reasons.append(f"sleep record incomplete ({g_sleep.incomplete_reason}): short sleep not counted")
    elif sleep_secs is not None and sleep_secs < th["short_sleep_h"] * 3600:
        st.raise_to(AMBER)
        st.flags.append("short_sleep")
        st.reasons.append(f"sleep {sleep_secs / 3600:.1f} h (night of {d:%d.%m})")
    elif today_w and ((sleep_score is not None and sleep_score < th["sleep_score_low"])
                      or (sleep_quality is not None and sleep_quality >= th["sleep_quality_poor"])):
        st.raise_to(AMBER)
        st.flags.append("poor_sleep_score")
        st.reasons.append("low sleep quality according to the watch")
    # marker completeness: HRV + resting HR with a personal baseline is high; empty wellness is low
    st.confidence = "high" if hrv_ok and rhr_ok else "medium" if hrv_ok or rhr_ok or sleep_ok else "low"
    if st.confidence == "low":
        st.flags.append("wellness_missing")

    # --- acute load from actual activities (not waiting for ATL to be recalculated) ---
    ctl = ctx.ctl() or 40.0
    yday = ctx.load_between(d - timedelta(days=1), d - timedelta(days=1))
    two_days = ctx.load_between(d - timedelta(days=2), d - timedelta(days=2))
    if yday >= max(3 * ctl, 200):
        st.raise_to(AMBER)
        st.no_intensity = True
        st.flags.append("very_high_load_yesterday")
        st.reasons.append(f"very high load yesterday ({yday:.0f} TSS)")
    elif two_days >= max(4 * ctl, 280):
        st.raise_to(AMBER)
        st.no_intensity = True
        st.flags.append("very_high_load_2d")
        st.reasons.append(f"very high load two days ago ({two_days:.0f} TSS)")

    form = ctx.morning_form() if d == ctx.today else ctx.form()  # morning decision goes by the end of yesterday
    if form is not None:
        if form < -35:
            st.raise_to(RED)
            st.no_intensity = True
            st.flags.append("form_very_low")
            st.reasons.append(f"form (TSB) {form:.0f}: heavy accumulated fatigue")
        elif form < -25:
            st.raise_to(AMBER)
            st.flags.append("form_low")
            st.reasons.append(f"form (TSB) {form:.0f}")

    objective_bad = [f for f in st.flags if f in _OBJECTIVE_BAD]
    feeling = subjective_today(ctx, d)
    _apply_subjective(st, feeling)
    _resolve_conflicts(st, ctx, d, objective_bad, feeling.feeling if feeling else None, th)
    return st


_OBJECTIVE_BAD = {"hrv_low", "rhr_high", "short_sleep", "poor_sleep_score", "form_low", "form_very_low"}
_EXTERNAL_CAUSES = {"time", "equipment", "weather"}  # a failure not caused by the body is not a recovery signal


def failed_key_recently(ctx: PlanningContext, d: date, days: int) -> m.ActivityAnalysis | None:
    """Latest key session within `days` days before d that failed for no external reason."""
    hits = [a for a in ctx.analyses if a.planned_is_key and a.outcome == "failed" and d - timedelta(days=days) <= a.date < d
            and not {"structure_not_followed", "execution_unknown"}.intersection(a.flags)
            and a.feedback.get("reason") not in _EXTERNAL_CAUSES]
    return max(hits, key=lambda a: a.date, default=None)


def _resolve_conflicts(st: RecoveryStatus, ctx: PlanningContext, d: date, objective_bad: list[str],
                       feeling: str | None, th: dict) -> None:
    """Conflicting signals: decide by the more cautious one and say so."""
    failed = failed_key_recently(ctx, d, th.get("failed_key_window_days", 3))
    objective_good = st.confidence == "high" and not objective_bad
    notes = []
    if objective_bad and feeling == "good":
        notes.append("the watch shows under-recovery while you feel great: "
                     + ("intensity is still reduced" if st.no_intensity else "keeping the key session based on how you feel"))
    if objective_good and feeling in ("tired", "bad"):
        notes.append("the watch is fine but you feel bad: going by how you feel")
    if failed:
        st.flags.append("recent_key_failed")
        st.raise_to(AMBER)
        if feeling == "good" or objective_good:
            notes.append(f"key session of {failed.date:%d.%m} failed although "
                         + ("you felt good" if feeling == "good" else "the watch was fine")
                         + ": softening intensity")
        else:
            st.reasons.append(f"key session of {failed.date:%d.%m} failed")
    if notes:
        st.flags.append("signals_conflict")
        st.reasons.append("signals disagree: " + "; ".join(notes))


def subjective_today(ctx: PlanningContext, d: date) -> m.HealthEntry | None:
    """Latest subjective-check answer for day d (a repeated answer replaces the previous)."""
    answers = [h for h in ctx.health if h.kind == "subjective" and h.date == d and h.meta.status == "active"]
    return max(answers, key=lambda h: (h.meta.created_at is not None, h.meta.created_at or 0)) if answers else None


def _apply_subjective(st: RecoveryStatus, h: m.HealthEntry | None) -> None:
    """How the athlete feels resolves ambiguity (amber) but never overrides objective bans."""
    if h is None or h.feeling is None:
        return
    st.flags.append(f"subjective_{h.feeling}")
    if h.feeling == "good":
        if st.level == AMBER and not st.no_intensity:
            st.level = GREEN
            st.reasons.append("you feel great: amber signals are not confirmed")
    elif h.feeling == "tired":
        st.raise_to(AMBER)
        st.no_intensity = True
        st.reasons.append("you feel tired")
    elif h.feeling == "bad":
        st.raise_to(RED)
        st.no_intensity = True
        st.max_duration_min = min(st.max_duration_min or 999, 60)
        st.reasons.append("you feel bad")


def needs_subjective_check(ctx: PlanningContext, rec: RecoveryStatus, sessions: list, d: date) -> bool:
    """Ask how the athlete feels only in an ambiguous situation before a key session."""
    return (ctx.prefs.subjective_check and rec.level == AMBER and not rec.no_intensity and not rec.rest
            and subjective_today(ctx, d) is None
            and any(s.is_key and s.status == "planned" for s in sessions))


_EASY = ("rest", "recovery")


def harder_verdict(st: RecoveryStatus, session_type: str | None, day_eased: bool) -> tuple[str, str]:
    """"Can I go harder/longer today?" -> (no|limited|yes, reason). Deterministic, does not change the plan."""
    if st.rest or st.level == RED or st.no_intensity:
        return "no", "recovery does not allow adding intensity"
    if session_type in _EASY and day_eased:
        return "no", "the day was lightened after heavy load; its job is to remove fatigue"
    if session_type in _EASY:
        return "no", "today is a recovery day; adding work eats its benefit"
    if st.level == AMBER:
        return "limited", "signs of fatigue: stay at the lower bound of the plan"
    return "yes", "within the plan: up to the top of the target range, not more"

