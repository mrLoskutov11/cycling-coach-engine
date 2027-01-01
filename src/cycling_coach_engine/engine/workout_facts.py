"""Data-quality grade of a recorded activity."""

from __future__ import annotations

from cycling_coach_engine.domain import models as m


def data_confidence(a: m.Activity) -> str:
    """high: intensity (IF/NP) available; medium: heart rate only; low: volume/load only."""
    if a.data_quality == "empty":
        return "none"
    if a.has_power and (a.intensity or a.np):  # without power, intensity comes from heart rate, not IF of FTP
        return "high"
    return "medium" if a.has_hr and a.avg_hr else "low"
