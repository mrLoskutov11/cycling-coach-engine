from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from cycling_coach_engine.domain.models import Preferences
from cycling_coach_engine.domain.weather import Forecast, HourlyWeather


@dataclass
class OutdoorVerdict:
    ok: bool | None  # None: no forecast
    reasons: list[str] = field(default_factory=list)
    summary: str = ""
    temp_range: tuple[float, float] | None = None
    max_wind: float | None = None
    total_precip: float | None = None


def summarize(hours: list[HourlyWeather]) -> str:
    if not hours:
        return "no forecast"
    t = [h.temp_c for h in hours]
    wind = max(h.wind_ms for h in hours)
    pr = sum(h.precip_mm for h in hours)
    prob = max((h.precip_prob or 0) for h in hours)
    dirs = [h.wind_dir_deg for h in hours if h.wind_dir_deg is not None]
    d = f" {wind_name(dirs[len(dirs) // 2])}" if dirs else ""
    rain = f", precipitation {pr:.1f} mm ({prob}%)" if pr >= 0.2 or prob >= 40 else ", no precipitation"
    temp = f"{min(t):.0f}°C" if round(min(t)) == round(max(t)) else f"{min(t):.0f}…{max(t):.0f}°C"
    return f"{temp}{rain}, wind{d} up to {wind:.0f} m/s"


def wind_name(deg: float) -> str:
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int(((deg % 360) + 22.5) // 45) % 8]


def outdoor_verdict(fc: Forecast | None, d: date, start: time | None, duration_min: int,
                    prefs: Preferences) -> OutdoorVerdict:
    if fc is None:
        return OutdoorVerdict(ok=None, summary="no forecast")
    st = datetime.combine(d, start or time(10, 0))
    hours = [h for h in fc.hours if st <= h.time.replace(tzinfo=None) < st + timedelta(minutes=duration_min)]
    if not hours:
        return OutdoorVerdict(ok=None, summary="no forecast for that time")
    reasons = []
    tmin = min(h.temp_c for h in hours)
    wind = max(max(h.wind_ms for h in hours), max((h.wind_gust_ms or 0) * 0.7 for h in hours))
    total = sum(h.precip_mm for h in hours)
    wet_hours = sum(1 for h in hours if h.precip_mm > prefs.outdoor_max_precip_mm_h
                    or (h.precip_prob or 0) > prefs.outdoor_max_precip_prob and h.precip_mm > 0.1)
    if tmin < prefs.outdoor_min_temp_c:
        reasons.append(f"cold ({tmin:.0f} C)")
    if wind > prefs.outdoor_max_wind_ms:
        reasons.append(f"strong wind ({wind:.0f} m/s)")
    if wet_hours >= max(1, len(hours) // 3):
        reasons.append(f"rain ({total:.1f} mm)")
    return OutdoorVerdict(
        ok=not reasons,
        reasons=reasons,
        summary=summarize(hours) + (" (stale data)" if fc.stale else ""),
        temp_range=(tmin, max(h.temp_c for h in hours)),
        max_wind=wind,
        total_precip=total,
    )


DEFAULT_START = time(10, 0)


def best_start(fc: Forecast | None, d: date, start: time | None, window_min: int, duration_min: int,
               prefs: Preferences) -> tuple[time, OutdoorVerdict] | None:
    """Best start hour inside the availability window: only starts where the whole session fits and passes
    outdoor_verdict; of those the least precipitation, then wind, then earliest. None if no hour fits."""
    if fc is None or window_min < duration_min:
        return None
    first = datetime.combine(d, start or DEFAULT_START)
    best = None
    for k in range(0, (window_min - duration_min) // 60 + 1):
        st = (first + timedelta(hours=k)).time()
        v = outdoor_verdict(fc, d, st, duration_min, prefs)
        if v.ok:
            key = (round(v.total_precip or 0, 1), round(v.max_wind or 0), k)
            if best is None or key < best[0]:
                best = (key, st, v)
    return (best[1], best[2]) if best else None


def hourly_lines(fc: Forecast | None, d: date, start: time, end: time) -> list[str]:
    """Hourly summary of the day window: "14:00 12 C, wind 4 m/s, precipitation 0.0 mm (10%)"."""
    if fc is None:
        return []
    return [f"{h.time:%H:%M} {h.temp_c:.0f} C, wind {h.wind_ms:.0f} m/s, precipitation {h.precip_mm:.1f} mm"
            + (f" ({h.precip_prob}%)" if h.precip_prob is not None else "")
            for h in fc.hours if h.time.date() == d and start <= h.time.replace(tzinfo=None).time() < end]
