"""Domain entities."""

from __future__ import annotations

import uuid
from datetime import date as Date
from datetime import datetime, time
from typing import Any, Literal

from pydantic import BaseModel, Field

from cycling_coach_engine.domain.enums import (
    Discipline,
    FactStatus,
    GoalType,
    Outcome,
    Phase,
    Priority,
    Slot,
    Source,
    TrainingPlanType,
    Venue,
    WorkoutType,
)
from cycling_coach_engine.domain.workout import Workout


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Doc(BaseModel):
    """Base document."""

    model_config = {"validate_assignment": False}
    schema_version: int = 1


class FactMeta(BaseModel):
    source: Source = Source.SYSTEM
    created_at: datetime | None = None
    effective_from: Date | None = None
    effective_to: Date | None = None
    last_updated: datetime | None = None
    confidence: float | None = None
    status: FactStatus = FactStatus.ACTIVE
    temporary: bool = False  # the user said "this is temporary"; end is effective_to, if given
    ended_reported_on: Date | None = None  # "already over" without a date: day of the message, not the end date
    derived_from: str | None = None  # "<collection>:<id>": fact derived from another record

    def active_on(self, d: Date) -> bool:
        if self.status != FactStatus.ACTIVE:
            return False
        if self.effective_from and d < self.effective_from:
            return False
        return not (self.effective_to and d > self.effective_to)


# ---------- profile and preferences ----------


class AthleteProfile(Doc):
    id: str = "me"
    name: str = "Athlete"
    height_cm: int | None = None
    typical_weight_kg: float | None = None
    timezone: str = "UTC"
    base_location_label: str = ""
    disciplines: list[Discipline] = Field(default_factory=lambda: [Discipline.ROAD])
    experience_notes: list[str] = Field(default_factory=list)


class Preferences(Doc):
    id: str = "me"
    training_plan_type: TrainingPlanType = TrainingPlanType.CLASSIC
    workout_feedback_enabled: bool = True  # post-workout questions
    subjective_check: bool = True  # short question about how the athlete feels before a key session when recovery is ambiguous
    weekend_long_min: tuple[int, int] = (120, 240)
    indoor_long_pref_max_min: int = 150
    indoor_long_hard_max_min: int = 180
    min_rest_days_per_week: int = 1
    allow_double_days: bool = True
    strength_sessions_per_week: int | None = Field(default=None, ge=0, le=3)
    home_strength: bool | None = None  # home block instead of the gym; None means not chosen yet (same as off)
    # weather
    outdoor_min_temp_c: float = 2.0
    outdoor_max_precip_mm_h: float = 0.5
    outdoor_max_precip_prob: int = 60
    outdoor_max_wind_ms: float = 12.0


# ---------- goals, events, availability ----------


class Goal(Doc):
    id: str = Field(default_factory=new_id)
    type: GoalType
    description: str = ""
    target_value: float | None = None
    meta: FactMeta = Field(default_factory=FactMeta)


class Event(Doc):
    id: str = Field(default_factory=new_id)
    name: str
    date: Date
    priority: Priority = Priority.B
    discipline: Discipline = Discipline.ANY
    distance_km: float | None = None
    elevation_m: float | None = None
    duration_min: int | None = None  # expected event duration
    status: Literal["planned", "done", "cancelled"] = "planned"
    activity_id: str | None = None
    meta: FactMeta = Field(default_factory=FactMeta)


class TimeWindow(BaseModel):
    slot: Slot
    start: time | None = None
    max_min: int
    typical_min: int | None = None
    venue: Venue = Venue.ANY


class Availability(Doc):
    """kind=template: weekly template (weekday); kind=override: a specific date."""

    id: str = Field(default_factory=new_id)
    kind: Literal["template", "override"]
    weekday: int | None = None
    date: Date | None = None
    windows: list[TimeWindow] = Field(default_factory=list)
    working_day: bool = False
    tentative: bool = False  # Saturday may be a working day: flexible sessions only
    unavailable: bool = False
    note: str | None = None
    meta: FactMeta = Field(default_factory=FactMeta)


class TravelContext(Doc):
    id: str = Field(default_factory=new_id)
    place_label: str
    lat: float | None = None
    lon: float | None = None
    timezone: str | None = None
    bike_available: bool = True
    trainer_available: bool = False
    meta: FactMeta = Field(default_factory=FactMeta)


# ---------- histories ----------


class Wellness(Doc):
    id: str  # date
    date: Date
    ctl: float | None = None
    atl: float | None = None
    ramp_rate: float | None = None
    eftp: float | None = None
    weight: float | None = None
    resting_hr: float | None = None
    hrv: float | None = None
    sleep_secs: int | None = None
    sleep_score: float | None = None
    sleep_quality: int | None = None  # Intervals sleepQuality: 1 excellent … 4 poor
    readiness: float | None = None
    soreness: int | None = None
    fatigue: int | None = None
    stress: int | None = None
    w_prime: float | None = None  # J, sportInfo Ride (Intervals)
    p_max: float | None = None  # W, sportInfo Ride
    day_load: float | None = None  # ctlLoad: total day load as computed by Intervals
    source: Source = Source.INTERVALS

    @property
    def form(self) -> float | None:
        if self.ctl is None or self.atl is None:
            return None
        return round(self.ctl - self.atl, 1)


class HealthEntry(Doc):
    """Illness / general malaise."""

    id: str = Field(default_factory=new_id)
    date: Date
    kind: Literal["illness", "fatigue", "alcohol", "life_stress", "poor_sleep", "jet_lag", "subjective",
                  "other"] = "illness"
    feeling: Literal["good", "ok", "tired", "bad"] | None = None  # kind="subjective": answer to a subjective check
    severity: int = Field(default=5, ge=0, le=10)
    above_neck_only: bool | None = None
    fever: bool | None = None
    notes: str = ""
    resolved_on: Date | None = None
    meta: FactMeta = Field(default_factory=FactMeta)


class InjuryObservation(BaseModel):
    date: Date
    severity: int | None = Field(default=None, ge=0, le=10)
    note: str = ""


class InjuryEntry(Doc):
    id: str = Field(default_factory=new_id)
    body_area: str
    side: Literal["left", "right", "both", "none"] = "none"
    severity: int | None = Field(default=None, ge=0, le=10)
    start_date: Date
    duration_note: str | None = None
    provoking_activity: str | None = None
    affected_bike: str | None = None
    status: Literal["active", "improving", "resolved"] = "active"
    resolved_on: Date | None = None  # day it resolved (only if the user named it)
    notes: str = ""
    observations: list[InjuryObservation] = Field(default_factory=list)
    meta: FactMeta = Field(default_factory=FactMeta)


class StrengthSet(BaseModel):
    exercise: str
    sets: int
    reps: int
    weight_kg: float | None = None
    rir: int | None = None


class StrengthSession(Doc):
    id: str = Field(default_factory=new_id)
    date: Date
    sets: list[StrengthSet] = Field(default_factory=list)
    rpe: int | None = None  # numbers only
    effort: str | None = None  # verbal rating: easy|ok|hard|max
    notes: str = ""
    kind: str | None = None  # heavy_legs | upper_core | full_body
    minutes: int | None = None
    load_srpe: float | None = None  # sRPE x minutes; separate from cycling TSS, not added to CTL


class ReturnState(BaseModel):
    """Return-after-break protocol. Active after the athlete confirms it."""
    why: str  # break | illness | injury | travel
    gap_days: int
    tier: str  # short | medium | long
    anchor: Date  # first day of the protocol
    easy_days: int
    moderate: bool = False  # after the easy days, one moderate session
    ftp_check: bool = False  # suggest re-testing FTP (the athlete decides)
    confirmed: bool = False
    dismissed: bool = False


class StrengthState(Doc):
    id: str  # exercise key
    exercise: str
    working_weight_kg: float
    reps: int
    sets: int
    increment_kg: float = 2.5
    last_date: Date | None = None
    stalls: int = 0
    # state before the first rating of the day: sets arrive one by one, the day's rating is idempotent
    day_base_weight_kg: float | None = None
    day_base_stalls: int | None = None


# ---------- plans ----------


class WorkoutSource(BaseModel):
    """Basis of a workout: rule is a source finding behind an engine rule, assumption is a project
    assumption (ref is the rule code). principle/library come from older plan records."""

    kind: Literal["rule", "assumption", "principle", "library"]
    ref: str
    label: str  # "Author et al., journal year, title", as displayed


class WorkoutBasis(BaseModel):
    """Support for a workout chosen at planning time; valid only for the type it was picked for."""

    kind: str  # WorkoutType.value
    variant: str = ""
    sources: list[WorkoutSource] = Field(default_factory=list)


class WorkoutReplacement(BaseModel):
    at: datetime
    workout: Workout
    variant: str
    reason: str
    mode: str


class PlannedWorkout(Doc):
    id: str = Field(default_factory=new_id)
    date: Date
    slot: Slot
    workout: Workout
    venue: Venue = Venue.ANY
    is_key: bool = False
    flexible: bool = True
    external_id: str | None = None
    intervals_event_id: int | None = None
    delivery: Literal["pending", "synced", "failed", "dry_run", "deleted"] = "pending"
    reason: str = ""
    variant: str = ""  # structure variant within a type; empty means the base one
    moved_from: Date | None = None  # moved copy: the day the workout was first moved from
    status: Literal["planned", "done", "unverified", "missed", "replaced", "cancelled"] = "planned"
    base_workout: Workout | None = None  # original version from the weekly plan (daily adaptation starts from it)
    basis: WorkoutBasis | None = None  # empty means the default support
    replacement_history: list[WorkoutReplacement] = Field(default_factory=list)
    alternative: Workout | None = Field(default=None, exclude=True)  # bike instead of strength (engine), not persisted

    @property
    def type(self) -> WorkoutType:
        return self.workout.kind

    def sources(self) -> list[WorkoutSource]:
        """Sources, unless the workout changed type after selection (then it has none of its own)."""
        return list(self.basis.sources) if self.basis and self.basis.kind == self.type.value else []

    @property
    def load(self) -> float:
        return self.workout.planned_load()


class DayPlan(BaseModel):
    date: Date
    sessions: list[PlannedWorkout] = Field(default_factory=list)
    rest: bool = False
    load_limited_rest: bool = False
    note: str | None = None
    training_plan_type: TrainingPlanType | None = None  # override for a day kept when the weekly focus changes

    @property
    def load(self) -> float:
        return round(sum(s.load for s in self.sessions), 1)


class WeeklyPlan(Doc):
    id: str  # {week_start}:v{n}
    week_start: Date
    version: int = 1
    status: Literal["active", "superseded"] = "active"
    phase: Phase
    training_plan_type: TrainingPlanType = TrainingPlanType.CLASSIC
    block_week: int = 1
    deload: bool = False
    target_load: float
    key_types: list[WorkoutType] | None = None  # weekly key-session quota at build time; None for older plans
    days: list[DayPlan]
    reason: str = ""
    created_at: datetime | None = None

    def day(self, d: Date) -> DayPlan | None:
        return next((x for x in self.days if x.date == d), None)

    @property
    def planned_load(self) -> float:
        return round(sum(d.load for d in self.days), 1)


# ---------- activities and analysis ----------


class ActivityInterval(BaseModel):
    start_s: int | None = None
    duration_s: int
    avg_power: float | None = None
    avg_hr: float | None = None
    avg_cadence: float | None = None
    is_work: bool = False
    np: float | None = None
    max_hr: float | None = None
    zone: int | None = None  # power zone of the interval (Intervals)
    decoupling: float | None = None
    grade_pct: float | None = None  # average gradient of the interval, %


class Activity(Doc):
    id: str
    date: Date
    start_time: datetime | None = None
    type: str = "Ride"
    name: str = ""
    moving_time_s: int = 0
    elapsed_time_s: int = 0
    distance_km: float | None = None
    elevation_m: float | None = None
    load: float | None = None
    intensity: float | None = None  # IF (0..1+)
    np: float | None = None
    avg_power: float | None = None
    avg_hr: float | None = None
    max_hr: float | None = None
    avg_cadence: float | None = None
    decoupling: float | None = None  # % Pw:HR
    commute: bool = False
    trainer: bool = False
    has_hr: bool = False
    has_power: bool = False
    rpe: int | None = None
    feel: int | None = None
    intervals: list[ActivityInterval] = Field(default_factory=list)
    fit_coverage: dict[str, int] = Field(default_factory=dict)
    local_fit_sha256: str | None = None
    metrics_ready: bool = False
    analyzed: bool = False
    reconcile_pending: bool = False  # already reviewed under an earlier ID or with aggregate load only
    is_race: bool = False
    source: str | None = None  # e.g. STRAVA: data origin marker
    paired_event_id: int | None = None  # planned event the ride was paired with
    device_name: str | None = None  # recording device
    first_seen: datetime | None = None
    # extended metrics (all optional; absence does not block analysis)
    power_zone_secs: list[int] = Field(default_factory=list)  # Z1..Z7, seconds
    sweet_spot_secs: int | None = None
    hr_zone_secs: list[int] = Field(default_factory=list)  # heart-rate Z1..Z7, seconds
    variability_index: float | None = None
    work_kj: float | None = None
    work_above_ftp_kj: float | None = None
    efficiency_factor: float | None = None
    polarization_index: float | None = None
    carbs_used_g: float | None = None
    calories: float | None = None
    ftp_at_time: float | None = None  # FTP at the time of the activity
    eftp_at_time: float | None = None  # icu_rolling_ftp
    avg_temp: float | None = None
    max_wbal_depletion_kj: float | None = None
    # quality and origin of data: full | partial | minimal | empty
    data_quality: Literal["full", "partial", "minimal", "empty"] = "full"
    provenance: Literal["direct", "strava"] = "direct"
    derived_from: str | None = None  # "wellness_day_load": day load taken from wellness records
    hydrated_at: datetime | None = None  # interval detail loaded (cache)
    api_restricted: bool = False  # interval detail not available from the API
    streams_checked: bool = False  # lazy streams were already requested
    power_halves: list[float] | None = None  # average power of the 1st and 2nd half of the stream, W
    halves_checked: bool = False  # halves already computed
    decoupling_source: str | None = None  # "intervals" | "streams"


class IntervalStepResult(BaseModel):
    target_w: int
    planned_s: int
    actual_w: int | None = None
    pct: float  # 0..1: power/target x coverage, capped at 1


class IntervalExecution(BaseModel):
    """Planned vs actual over the work intervals of one workout."""
    kind: WorkoutType
    pct: float
    steps: list[IntervalStepResult] = Field(default_factory=list)
    step_s: int = 0  # planned duration of one work interval


class ActivityAnalysis(Doc):
    id: str  # activity id
    date: Date
    planned_id: str | None = None
    planned_type: WorkoutType | None = None
    planned_is_key: bool = False
    planned_date: Date | None = None  # original assignment date; date is actual execution date
    match_basis: str | None = None
    planned_snapshot: PlannedWorkout | None = None  # executed version, survives week/version changes
    input_fingerprint: str | None = None
    stimulus_type: WorkoutType | None = None  # physical work, independent of assignment credit
    stimulus_minutes: int | None = None
    verdict: dict[str, str] | None = None  # verdict: mark good/mixed/bad + phrase
    power_retry_pending: bool = False
    power_checked_at: datetime | None = None
    outcome: Outcome
    scores: dict[str, float] = Field(default_factory=dict)
    flags: list[str] = Field(default_factory=list)
    summary_lines: list[str] = Field(default_factory=list)
    load_delta: float | None = None
    feedback: dict[str, Any] = Field(default_factory=dict)
    transcript: str | None = None
    pending_report: dict[str, Any] | None = None  # decision stored, report not yet queued
    interval_execution: IntervalExecution | None = None


# ---------- coach memory and decisions ----------


class Evidence(BaseModel):
    date: Date
    ref: str
    value: float
    note: str = ""


class CoachInsight(Doc):
    id: str = Field(default_factory=new_id)
    key: str  # e.g. "vo2max.slot"
    value: str | None = None  # e.g. "morning"
    statement: str
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float = 0.0
    status: Literal["candidate", "active", "retracted"] = "candidate"
    created_at: datetime | None = None
    revised_at: datetime | None = None
    user_note: str | None = None


class MemoryObservation(Doc):
    """Atomic coach-memory observation (fact -> Evidence). Aggregated by engine.memory into CoachInsight."""

    id: str  # f"{kind}:{ref}": recomputation is idempotent
    date: Date
    kind: str  # e.g. "key_after_load"
    ref: str  # activity/analysis id or "user"
    value: float  # 0..1, e.g. key-session execution score
    context: dict[str, Any] = Field(default_factory=dict)  # e.g. prev_day_tss
    confidence: float = 1.0  # observation data quality 0..1
    source: Literal["engine", "user"] = "engine"


class DecisionLog(Doc):
    id: str = Field(default_factory=new_id)
    date: Date
    timestamp: datetime
    kind: str  # weekly_plan | daily_adapt | missed | unplanned | replan | ftp | memory ...
    decision: str
    reason_codes: list[str] = Field(default_factory=list)
    factors: dict[str, Any] = Field(default_factory=dict)
    input_snapshot: dict[str, Any] = Field(default_factory=dict)
    explanation: str = ""
    changes: list[str] = Field(default_factory=list)
    methodology_principle_ids: list[str] = Field(default_factory=list)  # supports "why did you decide that?"


class TrainingState(Doc):
    id: str = "me"
    # experimental CP/W' (engine.cpw): separate fields, never affects decisions
    exp_cp: float | None = None
    exp_w_prime: float | None = None
    exp_cpw_on: Date | None = None
    phase: Phase = Phase.BASE
    block_start: Date | None = None
    focus_block_start: Date | None = None  # four-week objective, separate from deload history
    last_deload_week: Date | None = None
    consecutive_missed_key: int = 0
    consecutive_missed_strength: int = 0  # strength sessions missed in a row; >= STRENGTH_MISS_LIMIT means not planned until the athlete returns
    target_scale: float = 1.0
    target_scale_reason: str | None = None
    ftp_suggestion: float | None = None
    review_load_scale: float = 1.0  # periodic training review: multiplier of the weekly target
    type_scale: dict[str, float] = Field(default_factory=dict)  # planned vs actual: target multiplier per workout type
    type_format: dict[str, str] = Field(default_factory=dict)  # type -> 'shorter' (shorter intervals, more repeats)
    type_adjusted_on: dict[str, Date] = Field(default_factory=dict)
    return_protocol: ReturnState | None = None
    manual_return: str | None = None  # "I was ill" / "Break" inputs: illness | break
    manual_return_on: Date | None = None
    paused_until: Date | None = None  # "I will be away this week"
    pause_reason: str | None = None
    levels: dict[str, int] = Field(default_factory=dict)  # progression per workout type
    avoid_key_weekdays: list[int] = Field(default_factory=list)
    avoid_key_since: Date | None = None  # temporary day ban (engine.planning_policy.avoided_weekdays)
    missed_key_weekdays: list[int] = Field(default_factory=list)


class GarminMetric(BaseModel):
    """One Garmin Connect metric: value, unit and an honest class (watch measurement or estimate)."""
    value: float | str
    unit: str = ""
    kind: Literal["measured", "estimate"] = "measured"


class GarminSleep(BaseModel):
    """A night of Garmin data. Times are local; `complete` is our classification of the record."""
    start: datetime | None = None
    end: datetime | None = None
    total_s: int | None = None
    deep_s: int | None = None
    light_s: int | None = None
    rem_s: int | None = None
    awake_s: int | None = None
    unmeasurable_s: int | None = None
    score: float | None = None  # sleep score by the watch is an estimate
    complete: bool | None = None  # None: not enough signals to judge
    incomplete_reason: str | None = None


class GarminDay(Doc):
    """Garmin data for the wake-up date. Single source (the watch): sleep, HRV and resting HR that also
    arrive through Intervals are not a second independent signal and are not double counted."""
    id: str  # ISO date
    date: Date
    source: str = "garmin_connect"
    fetched_at: datetime
    sleep: GarminSleep | None = None
    metrics: dict[str, GarminMetric] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)  # what Garmin did not return: "no data", not 0


