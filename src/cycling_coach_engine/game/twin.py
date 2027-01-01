"""Pro twin of the day: the published professional effort closest to a ride's best efforts.

For after the ride and for fun only; nothing here feeds planning. Equal W/kg is not equal ability: most of these
efforts came late in long races. Riders are named as the subjects of published figures and do not endorse this project.
"""

from __future__ import annotations

import math
from typing import Literal

from cycling_coach_engine.game.crowns import RideEfforts
from cycling_coach_engine.game.plan import GameModel

MAX_DURATION_RATIO = 1.25  # assumption: efforts further apart in duration are not compared


class ProEffort(GameModel):
    rider: str
    event: str
    seconds: int
    watts_per_kg: float
    evidence: Literal["ride data", "estimate", "rider's words"]
    source: str
    note: str = ""


_AMSTEL = ("https://www.cyclist.co.uk/in-depth/"
           "classics-power-play-mathieu-van-der-poels-incredible-amstel-gold-winning-power-data")
_STRADE = "https://velo.outsideonline.com/training/power-analysis-strade-bianche/"

# Every source page was opened and read on 2027-01-02.
PRO_EFFORTS: tuple[ProEffort, ...] = (
    ProEffort(rider="Mathieu van der Poel", event="Amstel Gold Race 2019, last 10 s", seconds=10, watts_per_kg=16.48,
              evidence="ride data", source=_AMSTEL, note="1,236 W at a claimed 75 kg"),
    ProEffort(rider="Mathieu van der Poel", event="Amstel Gold Race 2019, sprint", seconds=40, watts_per_kg=11.66,
              evidence="ride data", source=_AMSTEL, note="875 W at a claimed 75 kg"),
    ProEffort(rider="Wout van Aert", event="Strade Bianche 2020, sector 7 climb", seconds=85, watts_per_kg=7.7,
              evidence="ride data", source=_STRADE, note="595 W"),
    ProEffort(rider="Mathieu van der Poel", event="Tour of Flanders 2021, Oude Kwaremont", seconds=313, watts_per_kg=6.44,
              evidence="ride data",
              source="https://www.quibicisport.it/2021/04/06/"
                     "watt-e-battiti-al-giro-delle-fiandre-ecco-tutti-i-dati-impressionanti-di-mathieu-van-der-poel/",
              note="483 W"),
    ProEffort(rider="Jonas Vingegaard", event="Tour de France 2023, Combloux time trial, final climb", seconds=811,
              watts_per_kg=7.38, evidence="estimate",
              source="https://lanternerouge.com/2023/07/19/"
                     "vingegaard-destroys-tadej-pogacar-in-week-3-tour-de-france-2023-stages-16-17/",
              note="the source also gives a cautious 7.25"),
    ProEffort(rider="Wout van Aert", event="Strade Bianche 2020, final 12 km", seconds=1112, watts_per_kg=5.1,
              evidence="ride data", source=_STRADE, note="390 W"),
    ProEffort(rider="Mathieu van der Poel", event="Amstel Gold Race 2019, best 20 min", seconds=1200, watts_per_kg=5.17,
              evidence="ride data",
              source="https://www.cyclingweekly.com/news/racing/"
                     "mathieu-van-der-poel-shares-incredible-data-amstel-gold-race-strava-421180",
              note="378 W"),
    ProEffort(rider="Remco Evenepoel", event="Volta ao Algarve 2022, time trial", seconds=2269, watts_per_kg=6.4,
              evidence="ride data", source="https://road.cc/content/news/evenepoel-stuns-strava-then-hides-power-profile-290457",
              note="392 W from a screenshot of his upload, at an approximate 61 kg"),
    ProEffort(rider="Tadej Pogacar", event="Tour de France 2024, Plateau de Beille", seconds=2390, watts_per_kg=6.85,
              evidence="estimate", source="https://veloracycling.com/news/pogacar-vo2max-watts-plateau-de-beille-science",
              note="442 +/- 15 W at 64.5 kg, modelled from the climb time"),
    ProEffort(rider="Kasia Niewiadoma-Phinney", event="Tour de France Femmes 2026, Mont Ventoux", seconds=3320,
              watts_per_kg=5.3, evidence="estimate",
              source="https://road.cc/news/"
                     "how-kasia-niewiadoma-pulled-off-the-greatest-ride-in-tour-de-france-femmes-history-on-mont-ventoux",
              note="road.cc credits her ride data, other coverage calls it an estimate"),
)


class ProTwin(GameModel):
    effort: ProEffort | None = None
    seconds: int | None = None  # the rider's effort that was compared
    watts_per_kg: float | None = None
    percent: float | None = None  # of the pro's W/kg
    held_s: int = 0  # longest recorded effort at the pro's W/kg or above
    reason_code: str


def held_seconds(ride: RideEfforts, weight_kg: float, pro: ProEffort) -> int:
    """"You were Pogacar for N seconds": a lower bound, as only the given durations are known."""
    return max((s for s, w in ride.efforts.items() if w / weight_kg >= pro.watts_per_kg), default=0) if weight_kg > 0 else 0


def held_line(ride: RideEfforts, weight_kg: float, pro: ProEffort) -> str:
    return f"You were {pro.rider} for {held_seconds(ride, weight_kg, pro)} seconds"


def pro_twin(ride: RideEfforts, weight_kg: float | None, pros: tuple[ProEffort, ...] = PRO_EFFORTS) -> ProTwin:
    if not ride.efforts:
        return ProTwin(reason_code="no_data")
    if weight_kg is None or not math.isfinite(weight_kg) or weight_kg <= 0:
        return ProTwin(reason_code="no_weight")
    pairs = [(abs(math.log(watts / weight_kg / pro.watts_per_kg)), abs(math.log(seconds / pro.seconds)), pro.event, pro, seconds)
             for pro in pros for seconds, watts in ride.efforts.items()
             if 1 / MAX_DURATION_RATIO <= seconds / pro.seconds <= MAX_DURATION_RATIO]
    if not pairs:
        return ProTwin(reason_code="no_comparable_duration")
    *_, pro, seconds = min(pairs, key=lambda p: p[:3])
    own = ride.efforts[seconds] / weight_kg
    return ProTwin(effort=pro, seconds=seconds, watts_per_kg=round(own, 2), percent=round(100 * own / pro.watts_per_kg, 1),
                   held_s=held_seconds(ride, weight_kg, pro), reason_code="twin_found")
