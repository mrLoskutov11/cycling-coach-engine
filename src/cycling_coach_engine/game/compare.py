"""Absurd but honest comparisons of a ride, each with its formula and source. Food and water are left out on purpose."""

from __future__ import annotations

from cycling_coach_engine.domain.models import Activity
from cycling_coach_engine.game.plan import GameModel

EVEREST_M = 8848.86
WHALE_DIVE_BPM = 8  # upper end of the usual 4-8 bpm, so the hours are not inflated
ELEPHANT_KG = 6000
GRAVITY = 9.81


class Comparison(GameModel):
    code: str
    value: float | None  # None: no data
    text: str
    formula: str
    source: str
    estimate: bool = False


def compare_ride(a: Activity) -> tuple[Comparison, ...]:
    climb = a.elevation_m if a.elevation_m and a.elevation_m > 0 else None
    everests = round(climb / EVEREST_M, 3) if climb else None
    beats = a.avg_hr * a.moving_time_s / 60 if a.avg_hr and a.moving_time_s else None
    hours = round(beats / WHALE_DIVE_BPM / 60, 1) if beats else None
    measured = a.work_kj if a.work_kj and a.work_kj > 0 else None
    work = measured or (a.avg_power * a.moving_time_s / 1000 if a.has_power and a.avg_power and a.moving_time_s else None)
    lift = round(work * 1000 / (ELEPHANT_KG * GRAVITY), 1) if work else None
    return (
        Comparison(code="everest", value=everests,
                   text=f"{everests:.0%} of Everest climbed" if everests is not None else "Everest: no data",
                   formula="elevation gain / 8,848.86 m",
                   source="Nepal and China, joint announcement of 8 December 2020, "
                          "https://kathmandupost.com/national/2020/12/08/it-s-official-mount-everest-is-8-848-86-metres-tall"),
        Comparison(code="blue_whale", value=hours, estimate=True,
                   text=f"about {beats:,.0f} heartbeats: a diving blue whale needs {hours:g} h for that"
                        if beats is not None else "Blue whale: no data",
                   formula="average heart rate x moving time / 8 bpm",
                   source="Goldbogen et al. 2019, PNAS, doi:10.1073/pnas.1914273116 (4-8 bpm typical in dives, one whale)"),
        Comparison(code="elephant", value=lift, estimate=True,
                   text=f"{work:,.0f} kJ would lift an elephant {lift:g} m" if work is not None else "Elephant: no data",
                   formula="work / (6,000 kg x 9.81 m/s2), without losses"
                           + ("" if measured or not work else "; work = average power x moving time"),
                   source="Larramendi 2016, Acta Palaeontologica Polonica 61(3), doi:10.4202/app.00136.2014 "
                          "(average adult male African bush elephant)"),
    )
