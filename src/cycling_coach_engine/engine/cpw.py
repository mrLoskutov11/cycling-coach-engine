"""Experimental CP/W': two-parameter model over the athlete's own best 3-20 min efforts.

Work = CP*t + W' (linear regression over the envelope: best power per duration bucket over 6 weeks).
Needs at least 3 buckets and a 3x duration spread, otherwise there is no model. The result is stored in
separate TrainingState fields, never affects engine decisions and is shown only as an experiment.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from cycling_coach_engine.domain.models import Activity

WINDOW_DAYS = 42
BUCKETS = ((180, 300), (300, 480), (480, 720), (720, 1200))  # s; the envelope is the maximum power per bucket
MIN_POINTS = 3
MIN_SPAN = 3.0  # longest point >= 3x the shortest
MIN_R2 = 0.95


@dataclass(frozen=True)
class CPW:
    cp: float  # W
    w_prime: float  # J
    r2: float
    points: tuple[tuple[int, float], ...]  # (s, W)


def envelope(acts: list[Activity], today: date) -> list[tuple[int, float]]:
    since = today - timedelta(days=WINDOW_DAYS)
    out = []
    for lo, hi in BUCKETS:
        best = max(((i.duration_s, i.avg_power) for a in acts if a.has_power and since <= a.date <= today
                    for i in a.intervals if i.avg_power and lo <= i.duration_s < hi), key=lambda x: x[1], default=None)
        if best:
            out.append((best[0], float(best[1])))
    return out


def fit(points: list[tuple[int, float]]) -> CPW | None:
    if len(points) < MIN_POINTS or max(t for t, _ in points) < MIN_SPAN * min(t for t, _ in points):
        return None
    xs = [float(t) for t, _ in points]
    ys = [t * p for t, p in points]  # work, J
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    cp = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    wp = my - cp * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (cp * x + wp)) ** 2 for x, y in zip(xs, ys, strict=True))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    if cp <= 0 or wp <= 0 or r2 < MIN_R2:
        return None
    return CPW(round(cp), round(wp), round(r2, 3), tuple(points))


def estimate(acts: list[Activity], today: date) -> CPW | None:
    return fit(envelope(acts, today))


def text(m: CPW | None, intervals_w_prime: float | None, ftp: float | None) -> str:
    if m is None:
        return ("CP/W' (experimental): too few efforts; best efforts of at least 3 different durations from 3 to 20 min "
                "over 6 weeks are needed.")
    line = (f"CP/W' (experimental, does not affect decisions): CP {m.cp:.0f} W, W' {m.w_prime / 1000:.1f} kJ "
            f"from {len(m.points)} efforts, R2 {m.r2:.2f}.")
    if intervals_w_prime:
        line += f" Platform W': {intervals_w_prime / 1000:.1f} kJ."
    if ftp:
        line += f" CP/FTP = {m.cp / ftp:.2f} (on short efforts the model is usually above FTP)."
    return line
