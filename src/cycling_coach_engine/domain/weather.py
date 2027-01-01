from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class HourlyWeather(BaseModel):
    time: datetime  # local time of the point
    temp_c: float
    precip_mm: float = 0.0
    precip_prob: int | None = None
    wind_ms: float = 0.0
    wind_gust_ms: float | None = None
    wind_dir_deg: float | None = None


class Forecast(BaseModel):
    location_label: str
    lat: float
    lon: float
    provider: str
    fetched_at: datetime
    hours: list[HourlyWeather]
    stale: bool = False

    def window(self, start: datetime, end: datetime) -> list[HourlyWeather]:
        return [h for h in self.hours if start <= h.time < end] or [
            h for h in self.hours if abs((h.time - start).total_seconds()) < 3600
        ]
