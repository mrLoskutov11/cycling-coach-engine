"""Interval execution from the power stream. The bout-matching method follows CrankAddict/section-11
(MIT, `_structure_bouts`).

Plan steps are laid onto the recording and the start of the plan is found by the smallest error between the
target profile and power. A work interval counts if data covers at least 95 % of it, the recording did not
stop inside it and its average power is at least 97 % of the lower target bound. If the alignment is poor,
the planned structure is not visible in the recording and per-interval execution is not rated.

Three cases are kept apart: a recording stop (time jumps; pauses are cut from the timeline but remembered, so
an interval with a stop is not counted as continuous), missing data (time exists, power does not; lowers
coverage) and rest inside the workout (low power; part of the average). The start is found by search because
the workout start offset is not available."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from cycling_coach_engine.domain.workout import Repeat, Workout

COVERAGE = 0.95
HIT = 0.97
# PROJECT ASSUMPTION (not a validated threshold): mean alignment error over non-work parts <= 12 % of FTP.
# Based on a small number of cases; generality is not established.
MAX_RMSE_FTP = 0.12
# PROJECT ASSUMPTION: an interval is "attempted" if its average is >= 80 % of the lower target; below that it was
# not attempted (e.g. Z2 instead of Sweet Spot). None attempted means "not performed", not a failure.
ATTEMPT = 0.8
NEAR_BEST = 1.05  # alignments within 5 % of the best are equivalent: take the worst one by counted intervals
STOP_S = 10  # a recording stop over 10 s inside a work interval interrupts it (shorter: sensor/GPS glitch)
SHORT_STEP_S = 60  # short efforts (30/15): the first 2 s are ramp-up, like adherence_start in section-11
COARSE_S = 5


@dataclass
class Series:
    watts: list[float | None]  # 1 Hz over "recording time" (stops cut out)
    stops: dict[int, int] = field(default_factory=dict)  # index in the series -> length of the stop before it, s


@dataclass
class StreamExecution:
    status: str  # followed | partly | missed | not_followed
    reason: str = ""  # for not_followed: alignment | short | not_attempted
    hits: int = 0
    total: int = 0
    means: list[int | None] = field(default_factory=list)  # average power of the work intervals, W
    rmse: float | None = None  # alignment error over non-work parts, W
    offset_s: int = 0
    interrupted: int = 0  # work intervals with a recording stop inside
    unreached: int = 0  # work intervals after the end of the recording (ride ended early)
    parts: list[tuple[str, int, int]] = field(default_factory=list)  # (plan part, planned min, min in recording)
    flexible_intervals: bool = False  # intervals confirmed individually rather than by the rigid plan grid
    steps: list[tuple[int, int, int | None, float]] = field(default_factory=list)  # (target W, planned s, actual W, coverage share)

    @property
    def execution(self) -> float | None:
        return None if self.status == "not_followed" or not self.total else self.hits / self.total


def recorded_series(time: list, watts: list) -> Series:
    """Recording stops (time jumps) are cut from the timeline and remembered; missing power is None."""
    if not time or not watts or len(time) != len(watts):
        return Series([])
    removed, rec, stops = 0, [], {}
    prev = time[0]
    for t in time:
        gap = max(0, t - prev - 1)
        removed += gap
        rec.append(int(t - removed))
        if gap:
            stops[rec[-1]] = int(gap)
        prev = t
    out: list[float | None] = [None] * (rec[-1] + 1)
    for t, w in zip(rec, watts, strict=True):
        if 0 <= t < len(out) and isinstance(w, (int, float)) and w >= 0:
            out[t] = float(w)
    return Series(out, stops)


def _profile(w: Workout, ftp: float) -> list[float]:
    prof: list[float] = []
    for s in w.flat_steps():
        prof += [s.mean_power * ftp] * s.duration_s
    return prof


def _error(prof: list[float], series: list[float | None], off: int, stride: int = 1) -> tuple[float, int]:
    sq = n = 0
    for i in range(0, len(prof), stride):
        tgt, j = prof[i], off + i
        if j >= len(series):
            break
        if series[j] is not None:
            sq += (series[j] - tgt) ** 2
            n += stride
    return (sq * stride / n if n else math.inf), n


def _candidates(w: Workout, series: list[float | None], ftp: float) -> list[tuple[int, float]]:
    """All alignments (start, error W) nearly as good as the best; at least a quarter of the plan must be recorded."""
    prof = _profile(w, ftp)
    if not prof or not series:
        return []
    need = len(prof) // 4

    def err(off: int, stride: int = 1) -> float:
        e, n = _error(prof, series, off, stride)
        return e if n >= need else math.inf

    # the plan fits into the recording: only such starts; shorter recording: at least a quarter of the plan
    last = len(series) - len(prof) if len(series) >= len(prof) else len(series) - need
    coarse = {o: err(o, COARSE_S) for o in range(0, max(1, last + 1), COARSE_S)}
    best = min(coarse.values())
    if math.isinf(best):
        return []
    near = [o for o, e in coarse.items() if e <= best * NEAR_BEST ** 2]  # squared errors
    out = []
    for o in near:  # refine second by second around each
        fine = min(range(max(0, o - COARSE_S + 1), o + COARSE_S), key=err)
        out.append((fine, math.sqrt(err(fine))))
    return sorted(set(out), key=lambda x: x[1])


def align(w: Workout, series: list[float | None], ftp: float) -> tuple[int, float] | None:
    c = _candidates(w, series, ftp)
    return c[0] if c else None


def cadence_feedback(w: Workout, power: Series, cadence: Series, ftp: float) -> list[str]:
    """Assess cadence only where power pins down the scheduled step."""
    steps = w.flat_steps()
    targets = [(step, sum(x.duration_s for x in steps[:i])) for i, step in enumerate(steps)
               if step.cadence_low is not None and step.cadence_high is not None]
    if not targets:
        return []
    if not cadence.watts:
        return ["Cadence by interval: no cadence time series."]
    gate = MAX_RMSE_FTP * ftp
    fits = [(off, err) for off, err in _candidates(w, power.watts, ftp) if err <= gate]
    if not fits or max(o for o, _ in fits) - min(o for o, _ in fits) > COARSE_S:
        return ["Cadence by interval: the workout start could not be determined unambiguously from power."]
    off = fits[0][0]
    lines, missing = [], 0
    for step, start in targets:
        begin, end = off + start, off + start + step.duration_s
        observed = [v for v in cadence.watts[begin:end] if v is not None]
        covered = sum(v is not None for v in power.watts[begin:end])
        interrupted = any(begin < t < end and gap > STOP_S for t, gap in cadence.stops.items())
        if len(observed) < COVERAGE * step.duration_s or covered < COVERAGE * step.duration_s or interrupted:
            missing += 1
            continue
        lo, hi = step.cadence_low, step.cadence_high
        fraction = sum(lo <= v <= hi for v in observed) / len(observed)
        lines.append(f"{start // 60}:{start % 60:02d} / {lo}-{hi}: {fraction:.0%} in target")
    out = ["Cadence by step (time from workout start, rpm): " + ", ".join(lines) + "."] if lines else []
    if missing:
        out.append(f"Cadence: {missing} of {len(targets)} steps lack coverage or contain a recording pause.")
    return out


def _rest_rmse(w: Workout, series: list[float | None], ftp: float, off: int) -> float | None:
    """Alignment error over non-work parts: a dip inside a work interval is what is being assessed, not a sign
    of a different ride."""
    sq = n = 0
    cur = off
    for st in w.flat_steps():
        if not st.work:
            tgt = st.mean_power * ftp
            for j in range(cur, min(cur + st.duration_s, len(series))):
                if series[j] is not None:
                    sq += (series[j] - tgt) ** 2
                    n += 1
        cur += st.duration_s
    return math.sqrt(sq / n) if n else None


def _parts(w: Workout, s: Series, off: int) -> list[tuple[str, int, int]]:
    """Plan parts (warm-up, sets, Z2, cool-down): how many minutes of each are recorded at this alignment."""
    out, cur = [], off
    for it in w.items:
        dur = it.duration_s
        have = sum(1 for j in range(cur, min(cur + dur, len(s.watts))) if s.watts[j] is not None)
        if isinstance(it, Repeat):
            label = f"{it.count}×{round(it.steps[0].duration_s / 60) or 1}′" if it.steps[0].duration_s >= 60 \
                else f"{it.count}×{it.steps[0].duration_s}″"
        else:
            label = it.text or f"{round(dur / 60)}′"
        out.append((label, round(dur / 60), round(have / 60)))
        cur += dur
    return out


def _score(w: Workout, s: Series, ftp: float, off: int) -> tuple[int, list[int | None], int, int, int]:
    means: list[int | None] = []
    hits = interrupted = attempted = unreached = 0
    cur = off
    for st in w.flat_steps():
        a = cur + (2 if st.duration_s <= SHORT_STEP_S else 1)  # first seconds for the power response
        b = cur + st.duration_s
        cur = b
        if not st.work:
            continue
        unreached += a >= len(s.watts)
        vals = [s.watts[j] for j in range(a, min(b, len(s.watts))) if s.watts[j] is not None]
        m = sum(vals) / len(vals) if vals else None
        covered = len(vals) >= COVERAGE * (b - a)
        stopped = any(g > STOP_S for i, g in s.stops.items() if a < i < b)
        interrupted += stopped
        means.append(round(m) if m is not None and covered else None)
        hits += covered and not stopped and m is not None and m >= st.power_low * ftp * HIT
        attempted += m is not None and m >= st.power_low * ftp * ATTEMPT
    return hits, means, interrupted, attempted, unreached


def step_results(w: Workout, s: Series, ftp: float, off: int) -> list[tuple[int, int, int | None, float]]:
    """Planned vs actual over work intervals: (target W at mid-range, planned duration, actual average, coverage)."""
    out, cur = [], off
    for st in w.flat_steps():
        a, b = cur + (2 if st.duration_s <= SHORT_STEP_S else 1), cur + st.duration_s
        cur = b
        if not st.work:
            continue
        vals = [s.watts[j] for j in range(a, min(b, len(s.watts))) if s.watts[j] is not None]
        out.append((round(st.mean_power * ftp), st.duration_s, round(sum(vals) / len(vals)) if vals else None,
                    min(1.0, len(vals) / max(1, b - a))))
    return out


def evaluate(w: Workout, s: Series, ftp: float) -> StreamExecution | None:
    works = [x for x in w.flat_steps() if x.work]
    if not works or not s.watts or not ftp:
        return None
    gate = MAX_RMSE_FTP * ftp
    cands = [(off, _rest_rmse(w, s.watts, ftp, off)) for off, _ in _candidates(w, s.watts, ftp)]
    ok = [(off, err) for off, err in cands if err is not None and err <= gate]
    if not ok:
        errs = [e for _, e in cands if e is not None]
        return StreamExecution("not_followed", "alignment" if errs else "short", 0, len(works),
                               rmse=round(min(errs)) if errs else None)
    # of equivalent alignments take the worst: one lucky surge must not hide a weak repeat
    scored = [(_score(w, s, ftp, off), off, err) for off, err in ok]
    (hits, means, interrupted, attempted, unreached), off, err = min(scored, key=lambda x: (x[0][0], x[2]))
    # A short recording can otherwise align its easy tail with the warmup and
    # discard the actual efforts. Such an alignment cannot prove failed repeats.
    # 120 s is a conservative project heuristic, not a physiological threshold.
    excluded_work = sum(v is not None and v >= min(w.power_low for w in works) * ftp * HIT
                        for v in s.watts[:off])
    if not hits and unreached and excluded_work >= 120:
        return StreamExecution("not_followed", "alignment", 0, len(works), rmse=round(err))
    if not attempted:
        return StreamExecution("not_followed", "not_attempted", 0, len(works), means, round(err), off)
    status = "followed" if hits == len(works) else "partly" if hits else "missed"
    return StreamExecution(status, "", hits, len(works), means, round(err), off, interrupted, unreached,
                           _parts(w, s, off), steps=step_results(w, s, ftp, off))


def shortened(r: StreamExecution) -> str | None:
    """main_done: all work intervals on target, other parts missing; cut_short: the recording ended before some
    intervals and all that happened were on target. Otherwise None."""
    short = [p for p in r.parts if p[1] >= 2 and p[2] < 0.9 * p[1]]
    if r.hits == r.total and short:
        return "main_done"
    if r.unreached and r.hits == r.total - r.unreached:
        return "cut_short"
    return None


def confirm_flexible_intervals(w: Workout, s: Series, ftp: float, intervals: list) -> StreamExecution | None:
    """Conservative fallback for a linked workout: verify each marked work interval against 1 Hz power.

    Changing recovery and interval lengths breaks fixed-grid alignment. Only homogeneous long repeats with
    complete, ordered, non-overlapping work intervals can be confirmed; ambiguity remains unknown.
    """
    works = [step for step in w.flat_steps() if step.work]
    observed = [i for i in intervals if i.is_work]
    if not ftp or len(works) < 2 or len(observed) != len(works):
        return None
    signature = {(x.duration_s, x.power_low, x.power_high) for x in works}
    if len(signature) != 1 or works[0].duration_s < 120:
        return None
    # Recorded-series indices differ from elapsed indices if samples have gaps: never guess the mapping.
    if s.stops:
        return None
    means = []
    last_end = -1
    for target, iv in zip(works, observed, strict=True):
        start, length = iv.start_s, iv.duration_s
        if start is None or start < last_end or length < target.duration_s * COVERAGE or length > 2 * target.duration_s:
            return None
        end = start + length
        if start < 0 or end > len(s.watts):
            return None
        values = [v for v in s.watts[start:end] if v is not None]
        if len(values) < COVERAGE * length:
            return None
        lower, upper = target.power_low * ftp * HIT, target.power_high * ftp * 1.05
        avg = sum(values) / len(values)
        if not lower <= avg <= upper or sum(v >= lower for v in values) < .90 * len(values):
            return None
        means.append(round(avg))
        last_end = end
    return StreamExecution("followed", "flexible_intervals", len(works), len(works), means,
                           flexible_intervals=True)
