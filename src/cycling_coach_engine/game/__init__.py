"""Game layer over the engine: you win by doing what your own plan needs, not by riding more.

Pure functions over stored facts. They never change a plan, and the same facts always give the same result.
"""

from cycling_coach_engine.game.collection import (
    ACHIEVEMENTS,
    Achievement,
    Exhibit,
    Trophy,
    achievements,
    exhibits,
    museum,
    trophies,
)
from cycling_coach_engine.game.compare import Comparison, compare_ride
from cycling_coach_engine.game.crowns import Crown, CrownAttempt, CrownKind, RideEfforts, award_crowns, crown_attempts
from cycling_coach_engine.game.league import LeagueRow, league_points, league_table
from cycling_coach_engine.game.plan import DayTarget, WeekBaseline, day_target, rebase, take_baseline
from cycling_coach_engine.game.rides import DayActual, day_actual
from cycling_coach_engine.game.score import DayScore, score_day
from cycling_coach_engine.game.twin import PRO_EFFORTS, ProEffort, ProTwin, held_line, held_seconds, pro_twin
from cycling_coach_engine.game.week import Boss, DayResult, Hit, WeekResult, play_week

__all__ = [
    "ACHIEVEMENTS",
    "PRO_EFFORTS",
    "Achievement",
    "Boss",
    "Comparison",
    "Crown",
    "CrownAttempt",
    "CrownKind",
    "DayActual",
    "DayResult",
    "DayScore",
    "DayTarget",
    "Exhibit",
    "Hit",
    "LeagueRow",
    "ProEffort",
    "ProTwin",
    "RideEfforts",
    "Trophy",
    "WeekBaseline",
    "WeekResult",
    "achievements",
    "award_crowns",
    "compare_ride",
    "crown_attempts",
    "day_actual",
    "day_target",
    "exhibits",
    "held_line",
    "held_seconds",
    "league_points",
    "league_table",
    "museum",
    "play_week",
    "pro_twin",
    "rebase",
    "score_day",
    "take_baseline",
    "trophies",
]
