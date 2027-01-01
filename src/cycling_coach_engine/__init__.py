"""Deterministic adaptive training engine for cycling and endurance applications.

Every training decision is made by pure, deterministic rules. Inputs and outputs are pydantic models and
dataclasses; nothing here performs I/O, calls a network service or a language model.
"""

from cycling_coach_engine.domain.enums import (
    Discipline,
    GoalType,
    Outcome,
    Phase,
    Priority,
    Slot,
    TrainingPlanType,
    Venue,
    WorkoutType,
)
from cycling_coach_engine.domain.models import (
    Activity,
    ActivityAnalysis,
    ActivityInterval,
    AthleteProfile,
    Availability,
    DayPlan,
    Event,
    Goal,
    HealthEntry,
    InjuryEntry,
    PlannedWorkout,
    Preferences,
    ReturnState,
    TimeWindow,
    TrainingState,
    WeeklyPlan,
    Wellness,
)
from cycling_coach_engine.domain.workout import Repeat, Step, Workout
from cycling_coach_engine.engine import execution, explanation
from cycling_coach_engine.engine.adjust import AdjustResult, after_activity, handle_missed, move_session
from cycling_coach_engine.engine.analysis import analyze, match_planned
from cycling_coach_engine.engine.context import PlanningContext, resolve_day
from cycling_coach_engine.engine.cpw import fit as fit_critical_power
from cycling_coach_engine.engine.daily import DailyDecision, adapt_day
from cycling_coach_engine.engine.durability import assess as assess_durability
from cycling_coach_engine.engine.execution import StreamExecution, evaluate, recorded_series
from cycling_coach_engine.engine.forecast import EventForecast, forecast_event
from cycling_coach_engine.engine.recovery import RecoveryStatus, assess
from cycling_coach_engine.engine.return_protocol import trigger as propose_return
from cycling_coach_engine.engine.weekly import WeekBuildResult, build_week, week_start_of

__version__ = "0.1.0"

__all__ = [
    "Activity",
    "ActivityAnalysis",
    "ActivityInterval",
    "AdjustResult",
    "AthleteProfile",
    "Availability",
    "DailyDecision",
    "DayPlan",
    "Discipline",
    "Event",
    "EventForecast",
    "Goal",
    "GoalType",
    "HealthEntry",
    "InjuryEntry",
    "Outcome",
    "Phase",
    "PlannedWorkout",
    "PlanningContext",
    "Preferences",
    "Priority",
    "RecoveryStatus",
    "Repeat",
    "ReturnState",
    "Slot",
    "Step",
    "StreamExecution",
    "TimeWindow",
    "TrainingPlanType",
    "TrainingState",
    "Venue",
    "WeekBuildResult",
    "WeeklyPlan",
    "Wellness",
    "Workout",
    "WorkoutType",
    "adapt_day",
    "after_activity",
    "analyze",
    "assess",
    "assess_durability",
    "build_week",
    "evaluate",
    "execution",
    "explanation",
    "fit_critical_power",
    "forecast_event",
    "handle_missed",
    "match_planned",
    "move_session",
    "propose_return",
    "recorded_series",
    "resolve_day",
    "week_start_of",
]
