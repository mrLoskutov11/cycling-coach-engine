"""Post-workout analysis: plan vs actual by the physiological goal of the session."""

from __future__ import annotations

from cycling_coach_engine.domain.enums import INTENSITY_TYPES, Outcome, Slot, WorkoutType
from cycling_coach_engine.domain.models import Activity, ActivityAnalysis, PlannedWorkout
from cycling_coach_engine.engine.execution import StreamExecution, shortened

RIDE_TYPES = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "EBikeRide", "Velomobile", "TrackRide"}
IF_CAP = {
    WorkoutType.RECOVERY: 0.65,
    WorkoutType.ENDURANCE: 0.78,
    WorkoutType.LONG_RIDE: 0.80,
}
COMMUTE_WORDS = ("commute", "to work", "from work", "commute", "home")


def is_ride(a: Activity) -> bool:
    return a.type in RIDE_TYPES or "ride" in a.type.lower()


def is_commute(a: Activity, planned: PlannedWorkout | None) -> bool:
    if a.commute:
        return True
    name = a.name.lower()
    if any(w in name for w in COMMUTE_WORDS):
        return True
    return planned is None and not a.has_power and not a.trainer and a.moving_time_s < 45 * 60


def activity_slot(a: Activity) -> Slot | None:
    if not a.start_time:
        return None
    h = a.start_time.hour
    if h < 12:
        return Slot.MORNING
    return Slot.EVENING if a.start_time.weekday() < 5 else Slot.DAY


def match_planned(a: Activity, sessions: list[PlannedWorkout]) -> PlannedWorkout | None:
    if not is_ride(a):
        cands = [s for s in sessions if s.type == WorkoutType.STRENGTH and a.type in ("WeightTraining", "Workout")]
        return cands[0] if cands else None
    # "missed" is a candidate too: the activity may arrive after the miss check (late sync)
    cands = [s for s in sessions if s.type not in (WorkoutType.STRENGTH, WorkoutType.REST)
             and s.status in ("planned", "missed", "unverified")]
    if any(s.status == "planned" for s in cands):
        cands = [s for s in cands if s.status == "planned"] or cands
    if not cands:
        return None
    slot = activity_slot(a)
    same_slot = [s for s in cands if s.slot == slot or s.slot == Slot.DAY]
    pool = same_slot or cands
    if not a.moving_time_s and a.load:  # duration unknown: closest by load
        return min(pool, key=lambda s: abs((s.load or 0) - a.load))
    # closest by duration
    distance = min(abs(s.workout.duration_s - a.moving_time_s) for s in pool)
    nearest = [s for s in pool if abs(s.workout.duration_s - a.moving_time_s) == distance]
    return nearest[0] if len(nearest) == 1 else None



def unique_execution_match(a: Activity, verified: list):
    """A foreign paired_event_id is not evidence. More than one proven assignment is ambiguous."""
    return verified[0] if len(verified) == 1 else None


def replace_displaced_easy(a: Activity, planned: PlannedWorkout, sessions: list[PlannedWorkout]) -> None:
    """A proven moved key occupies today's same slot; do not also prescribe its flexible easy substitute."""
    if planned.date == a.date:
        return
    candidates = [s for s in sessions if s.date == a.date and s.status == "planned" and s.flexible
                  and s.type in (WorkoutType.ENDURANCE, WorkoutType.RECOVERY)
                  and s.slot in (activity_slot(a), Slot.DAY)]
    if len(candidates) == 1:
        candidates[0].status = "replaced"
        candidates[0].reason = "replaced by the moved session actually completed"

def _lc(label: str) -> str:
    return label[0].lower() + label[1:] if label[:1].isalpha() and not label[:2].isupper() else label


def _fade(works, powers) -> float:
    """Fade towards the end relative to each interval's target: in over-unders and ladders the target varies."""
    same = len(works) == len(powers)
    got = [p / (w.mean_power or 1) if same else p
           for w, p in zip(works if same else powers, powers, strict=True) if p is not None]
    return (got[-1] - got[0]) / got[0] if len(got) >= 2 and got[0] else 0


def analyze(a: Activity, planned: PlannedWorkout | None, ftp: float | None,
            stream: StreamExecution | None = None) -> ActivityAnalysis:
    """stream is execution from the power stream (engine.execution); without it, from detected intervals."""
    scores: dict[str, float] = {}
    flags: list[str] = []
    lines: list[str] = []
    dur_min = round(a.moving_time_s / 60)
    load = a.load or 0

    if not a.has_hr:
        flags.append("no_hr")
    if not a.has_power:
        flags.append("no_power")

    if a.derived_from == "wellness_day_load":
        lines.append(f"Counted in day load: {load:.0f} TSS. No duration, power, heart rate or cadence.")
        if planned:
            lines.append(f"Completion of \"{planned.workout.name}\" is not confirmed.")
        return ActivityAnalysis(id=a.id, date=a.date, outcome=Outcome.UNVERIFIED,
                                planned_id=planned.id if planned else None,
                                planned_type=planned.type if planned else None,
                                flags=flags + ["load_only"], summary_lines=lines,
                                load_delta=round(load - (planned.load if planned else 0), 1))

    if planned is None:
        if is_commute(a, None):
            lines.append(f"Commute {dur_min} min, load {load:.0f}. Counted in total load.")
            return ActivityAnalysis(id=a.id, date=a.date, outcome=Outcome.COMMUTE, flags=flags + ["commute"],
                                    summary_lines=lines, load_delta=load)
        lines.append("Unplanned ride: " + (f"{dur_min} min, " if dur_min else "") + f"load {load:.0f}"
                     + (f", IF {a.intensity:.2f}" if a.intensity else "") + ".")
        return ActivityAnalysis(id=a.id, date=a.date, outcome=Outcome.UNPLANNED, flags=flags + ["unplanned"],
                                summary_lines=lines, load_delta=load)

    kind = planned.type
    if not a.moving_time_s:  # load only: compare volume by TSS, execution is not rated
        p_load = planned.load or 0
        ratio = load / p_load if p_load else 1.0
        scores["load_ratio"] = round(ratio, 2)
        outcome = Outcome.COMPLETED if ratio >= 0.8 else Outcome.PARTIAL
        if not load:
            lines.append(f"{planned.workout.name}: a workout happened, but its volume cannot be assessed from the data.")
        else:
            word = "completed by load" if outcome == Outcome.COMPLETED else "partial by load"
            lines.append(f"{planned.workout.name}: {word}. Load {load:.0f} (plan {p_load:.0f}); "
                         "duration and details are unavailable.")
        return ActivityAnalysis(id=a.id, date=a.date, planned_id=planned.id, planned_type=kind,
                                planned_is_key=planned.is_key, outcome=outcome, scores=scores,
                                flags=flags + ["load_only"], summary_lines=lines, load_delta=round(load - p_load, 1))
    p_min = planned.workout.duration_min
    p_load = planned.load
    dur_ratio = a.moving_time_s / max(planned.workout.duration_s, 1)
    scores["duration"] = round(dur_ratio, 2)
    planned_if = planned.workout.intensity_factor()
    execution = 1.0
    execution_unknown = False
    detail: str | None = None

    if kind in INTENSITY_TYPES:
        works = planned.workout.work_steps()
        act_work = [i for i in a.intervals if i.is_work and i.avg_power]
        from cycling_coach_engine.engine.stimulus import key_stimulus
        actual = key_stimulus(a, planned=kind)
        different = (actual and actual[0] != kind and stream is not None and stream.status == "not_followed")
        if different:
            flags.extend(["different_workout", "structure_not_followed"])
            execution_unknown = True
            names = {WorkoutType.VO2MAX: "VO2max", WorkoutType.THRESHOLD: "threshold work",
                     WorkoutType.SWEET_SPOT: "Sweet Spot"}
            detail = (f"Actual work: {names[actual[0]]}, about {actual[1]} min in that zone. "
                      "The structure differs from the plan; this does not prove its intervals failed.")
            if act_work:
                detail += " Detected intervals: " + "; ".join(
                    f"{i.duration_s / 60:.1f} min at {i.avg_power:.0f} W".replace(".", ",")
                    for i in act_work[:12]) + "."
        elif stream is not None and ftp and works:  # from the power stream
            lo, hi = works[0].power_low * ftp, works[0].power_high * ftp
            if stream.status == "not_followed":
                flags.append("structure_not_followed")
                execution_unknown = True
                watts = ", ".join("—" if x is None else str(x) for x in stream.means)
                detail = {"not_attempted": f"Work intervals could not be confirmed: power in them was {watts} W against a target of "
                                           f"{lo:.0f}-{hi:.0f}.",
                          "short": "The recording is too short to compare with the plan; intervals are not credited."
                          }.get(stream.reason, f"The planned structure is not visible in the recording (deviation from the planned profile "
                                               f"~{stream.rmse} W); intervals are not credited.")
            else:
                execution = stream.execution or 0.0
                fade = _fade(works, stream.means)
                scores["fade"] = round(fade, 3)
                watts = ", ".join("—" if x is None else str(x) for x in stream.means)
                detail = (f"Intervals from the recording: {stream.hits}/{stream.total} on target ({watts} W; target {lo:.0f}-{hi:.0f})"
                          + (f", {stream.interrupted} interrupted by a recording stop" if stream.interrupted else "")
                          + (f", fade towards the end {abs(fade):.0%}" if fade < -0.03 else "") + ".")
                if stream.flexible_intervals:
                    flags.append("flexible_intervals")
                    detail += " Work intervals are confirmed by power; their duration or rest differs from the plan."
                    if dur_ratio < .9:
                        flags.append("main_done")
                if fade < -0.08:
                    flags.append("strong_fade")
                cut = shortened(stream)
                if cut:
                    flags.append(cut)
                short = [p for p in stream.parts if p[1] >= 2 and p[2] < 0.9 * p[1]]
                if short:
                    detail += " Shortened: " + ", ".join(f"{_lc(n)} {d} of {pm} min" for n, pm, d in short) + (
                        ": this shortens the ride, it is not a failure of the intervals." if cut else ".")
        elif ftp and works and act_work and a.has_power:
            # matched in order
            n = min(len(works), len(act_work))
            hit = 0
            for w, i in zip(works[:n], act_work[:n], strict=False):
                if i.avg_power >= w.power_low * ftp * 0.97:
                    hit += 1
            execution = hit / len(works)
            whole = hit == len(works) and all(i.duration_s >= 0.9 * w.duration_s for w, i in zip(works, act_work, strict=False))
            if whole and dur_ratio < .9:
                flags.append("main_done")  # intervals completed fully: only the easy part was shorter
            fade = _fade(works[:n], [i.avg_power for i in act_work[:n]])
            scores["fade"] = round(fade, 3)
            avg_w = sum(i.avg_power for i in act_work[:n]) / n
            lo, hi = works[0].power_low * ftp, works[0].power_high * ftp
            detail = (f"Intervals: {hit}/{len(works)} on target, average {avg_w:.0f} W (target {lo:.0f}-{hi:.0f})"
                      + (f", fade towards the end {abs(fade):.0%}" if fade < -0.03 else "") + ".")
            if fade < -0.08:
                flags.append("strong_fade")
        elif a.intensity and planned_if:
            execution = min(1.0, a.intensity / (planned_if * 0.95))
            execution_unknown = True
            detail = f"IF {a.intensity:.2f} against a planned {planned_if:.2f}" + (" (intervals not marked)." if a.has_power
                                                                        else ".")
        elif not a.has_power:
            flags.append("no_power_for_intervals")
            execution_unknown = True
            detail = "No power data: interval execution cannot be assessed."
        else:
            execution_unknown = True
            detail = "Not enough data to assess interval execution."
    elif kind in IF_CAP:
        cap = IF_CAP[kind]
        if a.intensity:
            if a.intensity > cap:
                flags.append("too_intense")
                execution = 0.7
                detail = f"IF {a.intensity:.2f} is above the target ({cap:.2f}): too intense for {'recovery' if kind == WorkoutType.RECOVERY else 'Z2'}."
            else:
                detail = f"IF {a.intensity:.2f} is within target."
        if drift_eligible(a):
            scores["decoupling"] = a.decoupling
            if a.decoupling > 5 and kind != WorkoutType.RECOVERY:
                flags.append("high_decoupling")
                detail = (detail or "") + f" Heart-rate drift {a.decoupling:.1f}%: several causes are possible, including conditions and hydration."
            elif a.decoupling <= 5:
                detail = (detail or "") + f" Heart-rate drift {a.decoupling:.1f}%: small for this steady ride; by itself it does not prove endurance gains."
    elif kind == WorkoutType.RACE:
        detail = f"Event: IF {a.intensity:.2f}." if a.intensity else None
    if execution_unknown:
        flags.append("execution_unknown")
    else:
        scores["execution"] = round(execution, 2)

    if execution_unknown:
        outcome = Outcome.PARTIAL
    elif "main_done" in flags:
        # all work intervals confirmed; a missing cooldown or other easy block is reported separately
        outcome = Outcome.COMPLETED
    elif dur_ratio >= 0.85 and execution >= 0.9:
        outcome = Outcome.COMPLETED
    elif dur_ratio >= 0.6 and execution >= 0.6:
        outcome = Outcome.PARTIAL
    else:
        outcome = Outcome.FAILED
    word = {Outcome.COMPLETED: "completed", Outcome.PARTIAL: "partial", Outcome.FAILED: "target not reached"}[outcome]
    if "different_workout" in flags:
        word = "planned; a different structure was done, no failure established"
    elif outcome == Outcome.PARTIAL and "too_intense" in flags and dur_ratio >= 1.0 and not execution_unknown:
        word = "completed by duration, intensity above target"
    time_percent = f" ({dur_min / p_min:.0%} of planned time)" if p_min else ""
    lines.append(f"{planned.workout.name}: {word}. {dur_min} of {p_min} min{time_percent}, "
                 f"load {load:.0f} (plan {p_load:.0f}).")
    if detail:
        lines.append(detail.strip())
    if a.has_hr and a.avg_hr and "high_decoupling" not in flags and kind in INTENSITY_TYPES:
        lines.append(f"Avg HR {a.avg_hr:.0f}" + (f", max {a.max_hr:.0f}" if a.max_hr else "") + ".")
    if not a.has_hr:
        lines.append("No heart rate: assessed by power and duration." if a.has_power else
                     "No heart rate or power data: only duration and available load to go by.")
    if a.avg_cadence and kind in INTENSITY_TYPES and a.avg_cadence < 80:
        lines.append(f"Avg cadence {a.avg_cadence:.0f}: low for intervals (secondary metric).")
    return ActivityAnalysis(
        id=a.id, date=a.date, planned_id=planned.id, planned_type=kind, planned_is_key=planned.is_key,
        outcome=outcome, scores=scores,
        flags=flags, summary_lines=lines[:5], load_delta=round(load - p_load, 1),
    )


def drift_eligible(a: Activity) -> bool:
    """Conservative descriptive gate, limited to steady aerobic rides."""
    return bool(a.has_power and a.has_hr and a.decoupling is not None and 0 <= a.decoupling <= 25
                and a.moving_time_s >= 3600 and a.intensity is not None and .55 <= a.intensity <= .75
                and a.variability_index is not None and a.variability_index <= 1.08
                and (not a.elapsed_time_s or a.elapsed_time_s <= a.moving_time_s * 1.15)
                and len(a.power_zone_secs) == 7 and sum(a.power_zone_secs) >= .8 * a.moving_time_s
                and sum(a.power_zone_secs[3:]) <= .05 * a.moving_time_s)
