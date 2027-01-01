"""HRV as a time series with source control.

The series is ln(rMSSD). Trend: 7-day mean against the personal baseline (mean +/- SD), with a normal band of
+/-0.5 SD (smallest worthwhile change). Source control: the recording device is unknown; a change of watch or
app shows as a sustained upward level shift (at least 5 of the last 7 days above the previous segment by 3 SD
and at least 1.4x). A drop is never explained by the source: persistently low HRV may be overreaching or
illness and stays a signal (cautious side). After a shift the baseline uses only the new segment; while it is
shorter than MIN_SEGMENT_DAYS, HRV is not used for decisions, and the explanation says so.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, pstdev

from cycling_coach_engine.domain.models import Wellness

BASELINE_DAYS = 28
RECENT_DAYS = 7
MIN_SEGMENT_DAYS = 7
SHIFT_SD = 3.0
SHIFT_MIN_RATIO = 1.4  # smaller is within physiology
SD_FLOOR = 0.1  # daily scatter of ln rMSSD is really 0.1-0.2: narrow synthetic data must not create a "shift"
SHIFT_MIN_DAYS = 5
SWC_SD = 0.5
VALID = (5.0, 250.0)  # ms rMSSD; outside is a recording error


@dataclass
class HrvState:
    points: int  # values in the baseline window (after a source shift only the new segment)
    segment_start: date | None  # start of the current segment after a shift; None: no shift
    baseline: float | None  # ln baseline
    sd: float | None
    recent7: float | None  # mean ln over 7 days
    trend: str | None  # low | normal | high | None (little data)

    @property
    def usable(self) -> bool:
        return self.baseline is not None and self.points >= MIN_SEGMENT_DAYS

    def baseline_ms(self) -> float | None:
        return math.exp(self.baseline) if self.baseline is not None else None


def _series(wellness: list[Wellness], since: date, until: date) -> list[tuple[date, float]]:
    return [(w.date, math.log(w.hrv)) for w in wellness
            if since <= w.date < until and w.hrv and VALID[0] <= w.hrv <= VALID[1]]


def source_shift(wellness: list[Wellness], d: date) -> date | None:
    """First day of a sustained upward level shift within 7 days up to d, else None."""
    prev = [v for _, v in _series(wellness, d - timedelta(days=RECENT_DAYS + BASELINE_DAYS),
                                  d - timedelta(days=RECENT_DAYS - 1))]
    last = _series(wellness, d - timedelta(days=RECENT_DAYS - 1), d + timedelta(days=1))
    if len(prev) < MIN_SEGMENT_DAYS or len(last) < SHIFT_MIN_DAYS:
        return None
    mu, sd = mean(prev), max(pstdev(prev), SD_FLOOR)
    gap = max(SHIFT_SD * sd, math.log(SHIFT_MIN_RATIO))
    out = [(day, v) for day, v in last if v - mu > gap]  # upward only: a drop is a signal, not a device change
    return out[0][0] if len(out) >= SHIFT_MIN_DAYS else None


def state(wellness: list[Wellness], d: date) -> HrvState:
    """Baseline over BASELINE_DAYS before d, only after a source shift if there was one; 7-day trend against it."""
    shift = source_shift(wellness, d)
    start = max(d - timedelta(days=BASELINE_DAYS), shift) if shift else d - timedelta(days=BASELINE_DAYS)
    base = [v for _, v in _series(wellness, start, d)]
    recent = [v for _, v in _series(wellness, d - timedelta(days=RECENT_DAYS - 1), d + timedelta(days=1))]
    st = HrvState(len(base), shift, mean(base) if base else None, pstdev(base) if len(base) > 1 else None,
                  mean(recent) if recent else None, None)
    if st.usable and st.recent7 is not None and st.sd is not None:
        swc = SWC_SD * max(st.sd, 0.02)
        st.trend = "low" if st.recent7 < st.baseline - swc else "high" if st.recent7 > st.baseline + swc else "normal"
    return st


def text(st: HrvState) -> str:
    if st.segment_start and not st.usable:
        return (f"HRV: the level changed sharply on {st.segment_start:%d.%m} (likely another device or app); a new baseline "
                f"is being collected ({st.points} of {MIN_SEGMENT_DAYS} days), HRV is not used until then.")
    if not st.usable:
        return f"HRV: too little data for a personal baseline ({st.points} of {MIN_SEGMENT_DAYS} days)."
    word = {"low": "below baseline", "high": "above baseline", "normal": "within baseline", None: "trend not computed"}[st.trend]
    src = f" (baseline since {st.segment_start:%d.%m}, after a source change)" if st.segment_start else ""
    return (f"HRV: 7-day average {math.exp(st.recent7):.0f} ms, {word}; personal baseline "
            f"{st.baseline_ms():.0f} ms over {st.points} days{src}.")
