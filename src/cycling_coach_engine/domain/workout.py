"""Workout domain model, independent of delivery formats.

Power targets are fractions of FTP (0.55 = 55 %). Duration is in seconds.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from cycling_coach_engine.domain.enums import WorkoutType

StepKind = Literal["steady", "ramp", "freeride"]


class Step(BaseModel):
    duration_s: int = Field(gt=0)
    power_low: float = Field(default=0.5, ge=0, le=3.0)
    power_high: float = Field(default=0.5, ge=0, le=3.0)
    kind: StepKind = "steady"
    cadence_low: int | None = None
    cadence_high: int | None = None
    text: str | None = None
    work: bool = False  # work interval (used by interval analysis)

    @model_validator(mode="after")
    def _check(self) -> Step:
        if self.kind == "steady" and self.power_high < self.power_low:
            raise ValueError("power_high < power_low")
        return self

    @property
    def mean_power(self) -> float:
        return (self.power_low + self.power_high) / 2

    def scaled(self, factor: float) -> Step:
        return self.model_copy(
            update={"power_low": round(self.power_low * factor, 3), "power_high": round(self.power_high * factor, 3)}
        )


class Repeat(BaseModel):
    count: int = Field(ge=1, le=50)
    steps: list[Step]

    @property
    def duration_s(self) -> int:
        return self.count * sum(s.duration_s for s in self.steps)


class Workout(BaseModel):
    name: str
    kind: WorkoutType
    objective: str = ""
    training_level: int | None = None  # recorded dose, absent for legacy workouts
    items: list[Step | Repeat] = Field(default_factory=list)
    indoor_ok: bool = True
    outdoor_ok: bool = True
    notes: str | None = None
    # strength: free-form plan
    strength_plan: list[dict] | None = None
    strength_kind: str | None = None  # heavy_legs | upper_core | full_body
    planned_duration_s: int | None = None  # strength / free ride without steps

    def flat_steps(self) -> list[Step]:
        out: list[Step] = []
        for it in self.items:
            if isinstance(it, Repeat):
                for _ in range(it.count):
                    out.extend(it.steps)
            else:
                out.append(it)
        return out

    @property
    def duration_s(self) -> int:
        if self.items:
            return sum(it.duration_s for it in self.items)
        return self.planned_duration_s or 0

    @property
    def duration_min(self) -> int:
        return round(self.duration_s / 60)

    def intensity_factor(self) -> float:
        """IF = NP/FTP, with NP approximated by the 4th-power mean over steps."""
        steps = self.flat_steps()
        total = sum(s.duration_s for s in steps)
        if not total:
            return 0.0
        free_if = 0.65
        acc = 0.0
        for s in steps:
            p = free_if if s.kind == "freeride" else s.mean_power
            acc += (p**4) * s.duration_s
        return round((acc / total) ** 0.25, 3)

    def planned_load(self) -> float:
        """TSS = hours x IF^2 x 100."""
        if self.kind == WorkoutType.STRENGTH:
            return round((self.duration_s / 3600) * 35, 1)  # nominal strength load
        if not self.items:
            return round((self.duration_s / 3600) * 0.65**2 * 100, 1)
        return round((self.duration_s / 3600) * self.intensity_factor() ** 2 * 100, 1)

    def scaled(self, factor: float) -> Workout:
        """Scale power (adaptation to eFTP / fatigue)."""
        items: list[Step | Repeat] = []
        for it in self.items:
            if isinstance(it, Repeat):
                items.append(Repeat(count=it.count, steps=[s.scaled(factor) for s in it.steps]))
            else:
                items.append(it.scaled(factor))
        return self.model_copy(update={"items": items})

    def work_steps(self) -> list[Step]:
        return [s for s in self.flat_steps() if s.work]
