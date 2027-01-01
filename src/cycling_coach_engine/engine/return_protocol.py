"""Return-after-break protocol.

Start: at least `min_gap_days` days without activities, or an "ill"/"break" input. A 5-9 day break gives 3-5
easy days (Z1-Z2) then one moderate session; 10-20 days about a week of Z1-Z2 then the usual plan; over 20 a
two-week rebuild block and a suggestion to re-test FTP (the athlete decides). After illness there is no
intensity until symptoms are gone plus 2 days (engine.recovery), and it stays paused while HRV or resting HR is
worse than baseline. The protocol is active after the athlete confirms the new plan. Thresholds: `return`."""
from __future__ import annotations

from datetime import date, timedelta

from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import WorkoutType
from cycling_coach_engine.domain.models import ReturnState
from cycling_coach_engine.engine.analysis import is_ride
from cycling_coach_engine.engine.context import PlanningContext

_RETURN_RU = {"illness": "after illness", "injury": "after injury", "travel": "after travel",
              "break": "after a break"}
_GENTLE_KEYS = (WorkoutType.SWEET_SPOT, WorkoutType.TEMPO)


def gap_text(gap: int) -> str:
    return "there was no training break" if gap <= 0 else f"{gap} days without training"


def _th() -> dict:
    return methodology.thresholds("return")


RETURN_WEEK = timedelta(days=7)  # "first week after a break": 7 days from the day of return


def _recent_break(days: list[date], start: date, min_gap: int) -> tuple[date | None, int, date] | None:
    """Latest break of at least min_gap days whose first week has not passed: (return day or None if ongoing,
    length of the break, last day before it)."""
    if (start - days[-1]).days - 1 >= min_gap:
        return None, (start - days[-1]).days - 1, days[-1]
    for prev, nxt in zip(reversed(days[:-1]), reversed(days[1:]), strict=True):
        if start >= nxt + RETURN_WEEK:
            return None
        if (nxt - prev).days - 1 >= min_gap:
            return nxt, (nxt - prev).days - 1, prev
    return None


def return_context(ctx: PlanningContext, start: date) -> tuple[str, int] | None:
    """Return: (reason, days without activity before it) or None. Active for the first week after the return (7 days
    from the first ride after a break/illness) or while the break continues. Reason from memory facts: recent
    illness/injury, travel ended, otherwise a plain break of at least return_gap_days."""
    th = methodology.thresholds("recovery")
    recent = start - timedelta(days=th.get("return_recent_days", 14))
    days = sorted({a.date for a in ctx.activities if a.date < start and is_ride(a)})  # a walk is not a ride
    if not days:
        return None  # no history: a start, not a break

    def regular(last: date) -> bool:  # there was regular training before the break, so there is something to return to
        return sum(last - timedelta(days=28) <= d <= last for d in days) >= th.get("return_min_prior_rides", 3)

    brk = _recent_break(days, start, int(th.get("return_gap_days", 5)))
    ill = max((h.resolved_on for h in ctx.health if h.kind == "illness" and h.resolved_on
               and recent <= h.resolved_on <= start), default=None)
    if ill is not None:
        if brk and (brk[0] is None or brk[0] >= ill or ill < brk[0] + RETURN_WEEK):
            # a break after an illness mark is the illness itself; a button pressed after the return (in its first
            # week) belongs to the same episode: break length and return day stay real
            back, gap, prev = brk
        else:
            back = next((d for d in days if d >= ill), None)
            prev = next((d for d in reversed(days) if d < (back or start)), None)
            gap = (back or start) - prev - timedelta(days=1) if prev else timedelta(0)
            gap = gap.days
        if (back is None or start < back + RETURN_WEEK) and (prev is None or regular(prev)):
            return "illness", gap
    injured = any(i.status == "resolved" and (i.resolved_on or i.meta.ended_reported_on or start) >= recent
                  and any(o.date >= recent for o in i.observations) for i in ctx.injuries)
    if injured and (inj := _recent_break(days, start, 3)) and regular(inj[2]):
        return "injury", inj[1]
    if brk is None or not regular(brk[2]):
        return None
    if any(t.meta.effective_to and start - timedelta(days=7) <= t.meta.effective_to < start for t in ctx.travel):
        return "travel", brk[1]
    return "break", brk[1]


def tier_for(gap: int) -> str:
    th = _th()
    return "short" if gap <= th.get("short_max_gap_days", 9) else "medium" if gap <= th.get("medium_max_gap_days", 20) else "long"


def build(why: str, gap: int, today: date) -> ReturnState:
    th = _th()
    real = max(gap, 0)  # the text shows the actual break, not a substituted minimum
    gap = max(gap, int(th.get("min_gap_days", 5)))  # illness/injury/button with a short break counts as the minimal break
    tier = tier_for(gap)
    if tier == "short":
        lo, hi = th.get("short_easy_days", [3, 5])
        easy = min(hi, max(lo, lo + (gap - int(th.get("min_gap_days", 5))) // 2))
        return ReturnState(why=why, gap_days=real, tier=tier, anchor=today, easy_days=int(easy), moderate=True)
    if tier == "medium":
        return ReturnState(why=why, gap_days=real, tier=tier, anchor=today, easy_days=int(th.get("medium_easy_days", 7)))
    return ReturnState(why=why, gap_days=real, tier=tier, anchor=today, easy_days=int(th.get("long_easy_days", 14)),
                       ftp_check=True)


def trigger(ctx: PlanningContext, today: date) -> ReturnState | None:
    """Whether the protocol is needed today: a break/illness in the data or a manual input with no activity after."""
    from cycling_coach_engine.engine.recovery import active_health

    st = ctx.state
    if st.manual_return != "illness" and any(h.kind == "illness" and h.resolved_on is None for h in active_health(ctx, today)):
        return None  # still ill: too early to return, the protocol starts after recovery
    rc = return_context(ctx, today)
    manual = bool(st.manual_return and st.manual_return_on
                  and not any(a.date >= st.manual_return_on and is_ride(a) for a in ctx.activities))
    if manual:
        return build(st.manual_return, max(rc[1] if rc else 0, 0), today)
    return build(rc[0], rc[1], today) if rc else None


def end(rs: ReturnState) -> date:
    """Last day of the protocol (inclusive)."""
    return rs.anchor + timedelta(days=rs.easy_days if rs.moderate else rs.easy_days - 1)


def new_illness(ctx: PlanningContext, prev: ReturnState) -> bool:
    """An illness ended after the previous proposal: a different episode; a "break" proposed during the illness
    must not hide the protocol after it."""
    return any(h.kind == "illness" and h.resolved_on and h.resolved_on <= ctx.today
               and (h.date > prev.anchor if prev.why == "illness" else h.resolved_on >= prev.anchor) for h in ctx.health)


def in_cooldown(prev: ReturnState | None, new: ReturnState, today: date) -> bool:
    """Automatic repeat soon after the previous protocol (coaching heuristic): short gaps after it are its own rest
    days, not a new break. A manual input and breaks of 10 days or more are not blocked."""
    th = _th()
    return bool(prev and new.tier == "short"
                and (today - end(prev)).days < int(th.get("repeat_cooldown_days", 14)))


def active(ctx: PlanningContext, day: date) -> ReturnState | None:
    rs = ctx.state.return_protocol
    return rs if rs and rs.confirmed and not rs.dismissed and rs.anchor <= day <= end(rs) else None


def mode_on(rs: ReturnState, day: date) -> str | None:
    """easy: Z1-Z2 without intensity; moderate: one moderate session; None: a normal day."""
    i = (day - rs.anchor).days
    if i < 0:
        return None
    if i < rs.easy_days:
        return "easy"
    return "moderate" if rs.moderate and i == rs.easy_days else None
