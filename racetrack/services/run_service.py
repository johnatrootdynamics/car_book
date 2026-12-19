from datetime import datetime, timedelta, timezone

from sqlalchemy import or_

from ..models import Event, SocialPost, Track, TrackCarStatus, TrackRun, TrackRunParticipant, db
from .track_time import event_end_utc, track_timezone


AUTO_EXIT_SECONDS = 55


def visible_community_run_posts():
    return ~SocialPost.track_run.has(TrackRun.event.has(Event.event_type == "private"))


def open_run_entry(track_id, car_id):
    return (
        TrackRunParticipant.query.join(TrackRun)
        .filter(TrackRun.track_id == track_id, TrackRun.status == "active",
                TrackRunParticipant.car_id == car_id, TrackRunParticipant.exited_at.is_(None))
    )


def active_run_ids(event_id):
    entries = (
        db.session.query(TrackRunParticipant.car_id, TrackRunParticipant.run_id).join(TrackRun)
        .filter(TrackRun.event_id == event_id, TrackRun.status == "active", TrackRunParticipant.exited_at.is_(None))
        .order_by(TrackRunParticipant.entered_at.asc())
    )
    return dict(entries.all())


def enter_run(track, event, car, observed_at):
    if open_run_entry(track.id, car.id).with_for_update().first():
        return
    run = (
        TrackRun.query.join(TrackRunParticipant)
        .filter(TrackRun.track_id == track.id, TrackRun.event_id == event.id,
                TrackRun.status == "active", TrackRunParticipant.entered_at <= observed_at,
                TrackRunParticipant.entered_at >= observed_at - timedelta(seconds=track.run_gap_seconds))
        .order_by(TrackRunParticipant.entered_at.desc(), TrackRunParticipant.id.desc())
        .with_for_update().first()
    )
    if run and TrackRunParticipant.query.filter_by(run_id=run.id, car_id=car.id).with_for_update().first():
        # A new lap by the same car needs its own participant record.
        run = None
    if not run:
        run = TrackRun(track_id=track.id, event_id=event.id, started_at=observed_at)
        db.session.add(run)
    db.session.add(TrackRunParticipant(run=run, car_id=car.id, driver_id=car.user_id, entered_at=observed_at))


def exit_run(track_id, car_id, exited_at):
    participant = open_run_entry(track_id, car_id).with_for_update().first()
    if not participant:
        return
    run = db.session.get(TrackRun, participant.run_id, with_for_update=True)
    cutoff = event_end_utc(run.event) if run.event else None
    if cutoff is not None:
        exited_at = min(exited_at, cutoff)
    participant.exited_at = max(participant.entered_at, exited_at)
    entries = TrackRunParticipant.query.filter_by(run_id=participant.run_id)
    if not entries.filter_by(exited_at=None).with_for_update().first():
        run.status = "completed"
        last_exit = entries.order_by(TrackRunParticipant.exited_at.desc()).with_for_update().first().exited_at
        run.ended_at = max(run.started_at, min(last_exit, cutoff)) if cutoff is not None else last_exit


def expire_stale_track_states(track_id, timeout_seconds=AUTO_EXIT_SECONDS):
    """Clear cars and close runs at the event cutoff or after the entrance timeout."""
    now = datetime.utcnow()
    timeout = timedelta(seconds=timeout_seconds)
    active_runs = TrackRun.query.filter_by(track_id=track_id, status="active")
    on_track = TrackCarStatus.query.filter_by(track_id=track_id, is_on_track=True)
    local_date = now.replace(tzinfo=timezone.utc).astimezone(track_timezone()).date()
    events = Event.query.filter(
        Event.track_id == track_id,
        Event.event_date <= local_date,
        or_(Event.id.in_(active_runs.statement.with_only_columns(TrackRun.event_id)),
            Event.id.in_(on_track.statement.with_only_columns(TrackCarStatus.event_id))),
    )
    cutoffs = {event.id: cutoff for event in events if (cutoff := event_end_utc(event)) <= now}
    candidates = TrackCarStatus.query.filter(
        TrackCarStatus.track_id == track_id,
        TrackCarStatus.is_on_track.is_(True),
        or_(TrackCarStatus.changed_at <= now - timeout, TrackCarStatus.event_id.in_(cutoffs)),
    )
    if not cutoffs and not candidates.first():
        return 0

    # Share the track lock with entrance and exit scans.
    db.session.query(Track.id).filter_by(id=track_id).with_for_update().one()
    states = candidates.populate_existing().with_for_update().all()
    for state in states:
        deadline = state.changed_at + timeout
        cutoff = cutoffs.get(state.event_id)
        if cutoff is not None:
            deadline = min(deadline, cutoff)
        state.is_on_track = False
        exit_run(track_id, state.car_id, deadline)
    # Close any active run lacking a matching on-track state, including legacy data.
    for run in active_runs.filter(TrackRun.event_id.in_(cutoffs)).with_for_update().all():
        cutoff = cutoffs[run.event_id]
        for participant in run.participants:
            if participant.exited_at is None:
                participant.exited_at = max(participant.entered_at, cutoff)
        run.ended_at = max(run.started_at, cutoff)
        run.status = "completed"
    db.session.commit()
    return len(states)
