"""Engine rules backed by published evidence. Currently one: taper volume.

A limit on intense sessions based on the 28-day low-intensity share was removed after review: the source
reports a spread across a few elite cyclists, not a recommended limit, so nothing can be assigned from it.

Double counting: the acute/chronic load ratio and HRV are already handled by the engine and are not added twice.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

OLD_FACTORS = {"pre_race": 0.65, "race_week": 0.45}  # previous engine factors to "usual" weekly load (7 x CTL)
CORRIDOR = (0.40, 0.59)  # 1 - (0.41...0.60): taper volume reduction of 41-60 % from usual (PMC10171681, Table 2, section 4.3.2)
SRC_TAPER = ("PMC10171681", "Table 2; §4.3.2; §5")


@dataclass
class Decision:
    codes: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    value: float | None = None
    cites: list[tuple[str, str]] = field(default_factory=list)


def taper_window(race: date) -> tuple[date, int, int]:
    """(window start, days before the race in the week before race week, days in race week). The engine taper is
    two calendar weeks: the full previous one and the part of race week before the race."""
    monday = race - timedelta(days=race.weekday())
    return monday - timedelta(days=7), 7, race.weekday()


def mean_factor(race: date) -> float:
    """Mean share of usual volume over the taper window with the previous factors, weighted by days."""
    _, d1, d2 = taper_window(race)
    return (d1 * OLD_FACTORS["pre_race"] + d2 * OLD_FACTORS["race_week"]) / (d1 + d2)


def taper_factor(week_start: date, race: date, old_factor: float, pre_taper_ok: bool) -> tuple[float, Decision]:
    """Taper-week volume factor. The meta-analysis describes a 41-60 % volume reduction over the whole taper
    (21 days or less), not weekly shares, so the MEAN over the window is checked. If the previous factors reduce
    less than 41 % (race early in the week), only the factor of the week before race week is lowered, exactly to
    the 59 % bound; race week stays 0.45. The weekly shape (0.65 -> 0.45) is a project assumption. With
    incomplete history the previous factor is used."""
    d = Decision(cites=[SRC_TAPER])
    if not pre_taper_ok:
        d.codes.append("taper_kb_no_data")
        return old_factor, d
    start, d1, d2 = taper_window(race)
    mean = mean_factor(race)
    if week_start != start or mean <= CORRIDOR[1] + 1e-9:
        d.codes.append("taper_kb_within")
        return old_factor, d
    new = round((CORRIDOR[1] * (d1 + d2) - OLD_FACTORS["race_week"] * d2) / d1, 3)
    d.value = new
    d.codes.append("taper_kb_corridor")
    d.lines.append(
        f"taper of {d1 + d2} days before the event: target TSS load with factors {old_factor:.0%} and "
        f"{OLD_FACTORS['race_week']:.0%} averages {mean:.0%} of usual (7 x CTL), a reduction of {1 - mean:.0%}, below the 41-60 % "
        f"of meta-analysis PMC10171681 (training volume reduced over the whole taper, 21 days or less, with intensity and "
        f"frequency kept; TSS and hours are different quantities); target load of the week before race week: {new:.0%}. "
        "The weekly split is a project assumption")
    return new, d
