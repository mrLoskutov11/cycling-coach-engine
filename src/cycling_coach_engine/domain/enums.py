from __future__ import annotations

from enum import StrEnum


class WorkoutType(StrEnum):
    REST = "rest"
    RECOVERY = "recovery"
    ENDURANCE = "endurance"  # Z2
    TEMPO = "tempo"
    SWEET_SPOT = "sweet_spot"
    THRESHOLD = "threshold"
    VO2MAX = "vo2max"
    ANAEROBIC = "anaerobic"
    SPRINT = "sprint"
    LONG_RIDE = "long_ride"
    RACE_SPECIFIC = "race_specific"
    STRENGTH = "strength"
    RACE = "race"

    @property
    def is_key(self) -> bool:
        return self in KEY_TYPES

    @property
    def is_ride(self) -> bool:
        return self not in (WorkoutType.REST, WorkoutType.STRENGTH)


KEY_TYPES = frozenset(
    {
        WorkoutType.THRESHOLD,
        WorkoutType.VO2MAX,
        WorkoutType.ANAEROBIC,
        WorkoutType.SWEET_SPOT,
        WorkoutType.RACE_SPECIFIC,
        WorkoutType.LONG_RIDE,
        WorkoutType.RACE,
    }
)

INTENSITY_TYPES = frozenset(
    {
        WorkoutType.SWEET_SPOT,
        WorkoutType.THRESHOLD,
        WorkoutType.VO2MAX,
        WorkoutType.ANAEROBIC,
        WorkoutType.SPRINT,
        WorkoutType.RACE_SPECIFIC,
        WorkoutType.TEMPO,
    }
)


class TrainingPlanType(StrEnum):
    CLASSIC = "classic"
    FTP_BUILDER = "ftp_builder"
    ENDURANCE_ULTRA = "endurance_ultra"
    GRAVEL = "gravel"

    @property
    def title(self) -> str:
        return {
            self.CLASSIC: "Classic / Base",
            self.FTP_BUILDER: "FTP Builder",
            self.ENDURANCE_ULTRA: "Endurance / Ultra",
            self.GRAVEL: "Gravel",
        }[self]


class Phase(StrEnum):
    BASE = "base"
    BUILD = "build"
    SPECIFIC = "specific"
    TAPER = "taper"
    RECOVERY = "recovery"
    TRANSITION = "transition"  # no target event: maintenance / general fitness
    MAINTENANCE = "maintenance"  # between close A events, when a full cycle does not fit


class Priority(StrEnum):
    A = "A"
    B = "B"
    C = "C"


class Discipline(StrEnum):
    ROAD = "road"
    GRAVEL = "gravel"
    ANY = "any"


class Venue(StrEnum):
    INDOOR = "indoor"
    OUTDOOR = "outdoor"
    ANY = "any"
    GYM = "gym"


class Slot(StrEnum):
    MORNING = "morning"
    EVENING = "evening"
    DAY = "day"  # weekend long ride


class FactStatus(StrEnum):
    ACTIVE = "active"
    RETRACTED = "retracted"
    EXPIRED = "expired"


class Source(StrEnum):
    USER_TEXT = "user_text"
    VOICE = "voice"
    INTERVALS = "intervals"
    SYSTEM = "system"
    CONFIG = "config"
    BUTTON = "button"


class GoalType(StrEnum):
    RACE_PREP = "race_prep"
    FTP = "ftp"
    ENDURANCE = "endurance"
    GENERAL = "general"
    BODY_COMP = "body_comp"


class Outcome(StrEnum):
    UNVERIFIED = "unverified"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    UNPLANNED = "unplanned"
    COMMUTE = "commute"
