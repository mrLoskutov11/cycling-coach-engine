"""Comparable workout outcomes, not CTL growth as a proxy for performance."""
from __future__ import annotations

from collections import defaultdict
from statistics import mean

from cycling_coach_engine.domain.models import Activity, ActivityAnalysis
from cycling_coach_engine.engine.library import TITLES


def _comparable(sample: list[Activity]) -> bool:
    """Comparable rides: same venue (trainer/outdoor), average power +/-5 %, duration +/-20 %, FTP +/-3 %."""
    return (len({a.trainer for a in sample}) == 1
            and max(a.avg_power for a in sample) / min(a.avg_power for a in sample) <= 1.05
            and max(a.moving_time_s for a in sample) / min(a.moving_time_s for a in sample) <= 1.2
            and max(a.ftp_at_time for a in sample) / min(a.ftp_at_time for a in sample) <= 1.03)


def performance_lines(activities: list[Activity], analyses: list[ActivityAnalysis],
                      z2_ids: frozenset[str] = frozenset()) -> list[str]:
    acts = {a.id: a for a in activities if a.source != "STRAVA" and a.moving_time_s > 0 and a.data_quality != "empty"}
    groups = defaultdict(list)
    for a in sorted(analyses, key=lambda x: (x.date, x.id)):
        x = acts.get(a.id)
        rpe = a.feedback.get("rpe")
        if x and a.planned_type and x.avg_power and isinstance(rpe, (int, float)):
            groups[a.planned_type].append((x, rpe))
    lines = []
    for kind, rows in groups.items():
        if len(rows) < 6:
            continue
        # Two independent groups of three. Avoid comparing different doses or FTP settings.
        old, new = rows[-6:-3], rows[-3:]
        all_rows = old + new
        powers = [x.avg_power for x, _ in all_rows]
        durations = [x.moving_time_s for x, _ in all_rows]
        ftps = [x.ftp_at_time for x, _ in all_rows]
        if max(powers) / min(powers) > 1.05 or max(durations) / min(durations) > 1.2:
            continue
        if any(v is None for v in ftps) or max(ftps) / min(ftps) > 1.03:
            continue
        delta = mean(r for _, r in new) - mean(r for _, r in old)
        work = [sum(i.duration_s for i in x.intervals if i.is_work and i.avg_power is not None) / 60
                for x, _ in all_rows]
        if all(work):
            lines.append(f"{TITLES.get(kind, 'Intervals')}: work-interval time "
                         f"{mean(work[:3]):.0f} -> {mean(work[3:]):.0f} min on a comparable session "
                         "(3 + 3 sessions; judge together with how it felt).")
        lines.append(f"{TITLES.get(kind, 'Workouts')}: at comparable average power and duration, perceived effort "
                     f"{mean(r for _, r in old):.1f} -> {mean(r for _, r in new):.1f} "
                     f"(3 + 3 sessions; {'easier' if delta <= -1 else 'harder' if delta >= 1 else 'no clear change'}). "
                     "An observation; terrain, weather and fuelling can affect the comparison.")
    # Aerobic durability: similar duration, power, FTP and indoor/outdoor setting.
    rides = sorted((a for a in acts.values() if a.decoupling is not None and a.avg_power
                    and a.ftp_at_time and a.moving_time_s >= 150 * 60), key=lambda a: (a.date, a.id))
    if len(rides) >= 6:
        sample = rides[-6:]
        if _comparable(sample):
            lines.append(f"On comparable long rides power/heart-rate drift "
                         f"{mean(a.decoupling for a in sample[:3]):.1f}% -> "
                         f"{mean(a.decoupling for a in sample[3:]):.1f}% (3 + 3 rides). "
                         "Heat, stops and fuelling can change this.")
    # Aerobic efficiency (normalised power to heart rate) on comparable steady Z2, same rules
    z2 = sorted((a for a in acts.values() if a.id in z2_ids and a.efficiency_factor and a.has_hr and a.avg_power
                 and a.ftp_at_time), key=lambda a: (a.date, a.id))
    if len(z2) >= 6 and _comparable(z2[-6:]):
        ef = [a.efficiency_factor for a in z2[-6:]]
        lines.append(f"Aerobic efficiency (power to heart rate) on comparable Z2: {mean(ef[:3]):.2f} -> "
                     f"{mean(ef[3:]):.2f} (3 + 3 rides). Heat, fatigue and short sleep lower it; an observation.")
    return lines or ["Judging progress needs comparable sessions: 3 + 3 similar workouts (same task, power and duration) with "
                     "power, heart rate and feel; there are too few so far. Rising CTL or TSS alone does not "
                     "prove a better result."]
