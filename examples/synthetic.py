"""A fictional athlete used by all examples. None of these numbers describe a real person."""

import sys
from datetime import date, time, timedelta

import cycling_coach_engine as cce

# Workout names contain "′": print "?" rather than crash on a legacy Windows code page (redirected output).
sys.stdout.reconfigure(errors="replace")

MONDAY = date(2031, 3, 3)
FTP = 250.0


def context(today: date = MONDAY, *, hrv_today: float = 65, resting_hr_today: float = 50,
            fatigue: float = 55) -> cce.PlanningContext:
    wellness = []
    for back in range(28, -1, -1):
        day = today - timedelta(days=back)
        wellness.append(cce.Wellness(id=day.isoformat(), date=day, ctl=55, atl=fatigue if back == 0 else 55,
                                     hrv=hrv_today if back == 0 else 65,
                                     resting_hr=resting_hr_today if back == 0 else 50, sleep_secs=7 * 3600))
    activities = [cce.Activity(id=f"ride-{n}", date=today - timedelta(days=n), moving_time_s=3600, load=70,
                               intensity=0.68, np=170, has_power=True, has_hr=True, avg_hr=132)
                  for n in range(1, 43) if n % 7 not in (0, 3)]
    availability = []
    for weekday in range(7):
        weekend = weekday >= 5
        window = cce.TimeWindow(slot=cce.Slot.DAY if weekend else cce.Slot.EVENING, start=time(9 if weekend else 18),
                                max_min=240 if weekend else 90)
        availability.append(cce.Availability(id=f"w{weekday}", kind="template", weekday=weekday, windows=[window]))
    return cce.PlanningContext(today=today, profile=cce.AthleteProfile(), prefs=cce.Preferences(),
                               state=cce.TrainingState(), ftp=FTP, wellness=wellness, activities=activities,
                               availability=availability)


def describe(day: cce.DayPlan) -> str:
    planned = [s for s in day.sessions if s.status == "planned"]
    body = ", ".join(f"{s.workout.name} ({s.workout.duration_min} min, {s.load:.0f} TSS)" for s in planned)
    return f"{day.date:%a %d.%m}  {body or 'rest'}"
