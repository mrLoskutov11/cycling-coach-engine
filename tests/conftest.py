from datetime import date, time, timedelta

import pytest

import cycling_coach_engine as cce

MONDAY = date(2031, 3, 3)


def availability(minutes: int = 90, weekend: int = 240) -> list[cce.Availability]:
    out = []
    for wd in range(7):
        long = wd >= 5
        out.append(cce.Availability(
            id=f"t{wd}", kind="template", weekday=wd,
            windows=[cce.TimeWindow(slot=cce.Slot.DAY if long else cce.Slot.EVENING, start=time(9 if long else 18),
                                    max_min=weekend if long else minutes)]))
    return out


def history(today: date, days: int = 42) -> list[cce.Activity]:
    return [cce.Activity(id=f"h{n}", date=today - timedelta(days=n), moving_time_s=3600, load=50, intensity=0.68,
                         np=170, has_power=True, has_hr=True, avg_hr=132)
            for n in range(1, days + 1) if n % 2 == 0]


def wellness(today: date, *, ctl: float = 45, atl: float = 45, hrv: float = 65, rhr: float = 50,
             days: int = 28) -> list[cce.Wellness]:
    rows = []
    for back in range(days, -1, -1):
        d = today - timedelta(days=back)
        rows.append(cce.Wellness(id=d.isoformat(), date=d, ctl=ctl, atl=atl, hrv=hrv if back == 0 else 65,
                                 resting_hr=rhr if back == 0 else 50, sleep_secs=7 * 3600))
    return rows


def make_context(today: date = MONDAY, **kwargs) -> cce.PlanningContext:
    values = dict(today=today, profile=cce.AthleteProfile(), prefs=cce.Preferences(),
                  state=cce.TrainingState(), ftp=250.0, wellness=wellness(today), activities=history(today),
                  availability=availability())
    values.update(kwargs)
    return cce.PlanningContext(**values)


@pytest.fixture
def ctx() -> cce.PlanningContext:
    return make_context()


@pytest.fixture
def plan(ctx):
    return cce.build_week(ctx, MONDAY).plan
