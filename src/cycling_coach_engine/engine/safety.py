"""Assignment-date enforcement of the existing recovery policy; no predicted recovery."""
from cycling_coach_engine import methodology
from cycling_coach_engine.domain.enums import INTENSITY_TYPES, WorkoutType
from cycling_coach_engine.engine import library, strength, strength_rules
from cycling_coach_engine.engine.recovery import RED, assess
from cycling_coach_engine.engine.stimulus import awaiting_review


def constrain(ctx, session):
    """Return a safe copy or None. Completed history is immutable; no added dose."""
    if session.status != 'planned' or session.date < ctx.today or awaiting_review(ctx, session):
        return session
    rec = assess(ctx, session.date)
    if rec.rest:
        return None
    kind = session.type
    if any(p == kind.value or (p == 'ride' and kind.is_ride) for p in rec.avoid_provoking):
        return None
    if (rec.no_intensity or rec.level == RED) and kind == WorkoutType.STRENGTH:
        return None
    minutes = min(session.workout.duration_min, rec.max_duration_min or session.workout.duration_min)
    hi = set(methodology.thresholds('strength').get('high_intensity_types', []))
    heavy = kind.value in hi and strength_rules.heavy_legs_recent(
        ctx.strength_history, strength_rules.at(session.date, session.slot.value)) is not None
    blocked = rec.no_intensity or rec.level == RED or heavy
    if blocked and kind in (*INTENSITY_TYPES, WorkoutType.RACE, WorkoutType.RACE_SPECIFIC):
        kind = WorkoutType.RECOVERY if rec.level == RED else WorkoutType.ENDURANCE
        minutes = min(minutes, 60)
    if rec.level == RED and kind == WorkoutType.LONG_RIDE:
        kind, minutes = WorkoutType.ENDURANCE, min(minutes, 90)
    embedded = blocked and any(max(s.power_low, s.power_high) > library.ZONES['z2'][1]
                               for s in session.workout.flat_steps())
    cadence = bool(rec.avoid_provoking or any(f.startswith('injury_') for f in rec.flags)) and session.variant == 'cadence'
    if kind == session.type and minutes == session.workout.duration_min and not embedded and not cadence:
        return session
    if minutes < 20:
        return None
    workout = library.build(library.BuildRequest(kind, minutes, variant='steady'))
    return session.model_copy(update={'workout': workout, 'base_workout': workout, 'variant': 'steady',
                                      'is_key': False, 'flexible': True, 'basis': None, 'delivery': 'pending',
                                      'reason': 'recovery restrictions: ' + '; '.join([*rec.reasons, *(['heavy legs in the last 24 h'] if heavy else [])])})


def enforce_plan(ctx, plan):
    """Modify only unexecuted assignments, including frozen future slots; return affected dates."""
    touched = set()
    for day in plan.days:
        if day.date < ctx.today:
            continue
        safe = [x for s in day.sessions if (x := constrain(ctx, s)) is not None]
        if safe != day.sessions:
            day.sessions, day.rest = safe, not safe
            day.note = 'The plan is limited by current recovery information; recovery is not assumed.'
            touched.add(day.date)
    touched |= _fix_heavy_legs(plan)
    return touched


def _fix_heavy_legs(plan):
    """Planned heavy legs less than 24 h before a high-intensity ride become "upper and core"."""
    th = methodology.thresholds('strength')
    hi = set(th.get('high_intensity_types', []))
    rides = [strength_rules.at(s.date, s.slot.value) for d in plan.days for s in d.sessions
             if s.status == 'planned' and s.type.value in hi]
    touched = set()
    for day in plan.days:
        for s in day.sessions:
            if s.type != WorkoutType.STRENGTH or s.workout.strength_kind != 'heavy_legs' or s.status != 'planned':
                continue
            t = strength_rules.at(s.date, s.slot.value)
            if any(0 <= (r - t).total_seconds() < th.get('no_intensity_after_heavy_legs_h', 24) * 3600 for r in rides):
                keep = [x for x in (s.workout.strength_plan or [])
                        if x['exercise'].startswith('Mobility') or strength.infer_kind([x['exercise']]) != 'heavy_legs']
                s.workout = s.workout.model_copy(update={'strength_kind': 'upper_core', 'strength_plan': keep or None})
                touched.add(day.date)
    return touched
