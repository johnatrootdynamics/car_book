from sqlalchemy import or_

from ..models import DriverWaiver, Event, EventRegistration, TrackWaiverTemplate, db


VOIDED_WAIVER = "voided"
WAIVER_REPLACEMENT_WARNING = (
    "Replacing the waiver will void all previously signed waivers for this event. "
    "Every driver must sign the new waiver."
)


class EventWaiverChangeError(ValueError):
    def __init__(self, message, code, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def track_default_waiver(track_id):
    return (
        TrackWaiverTemplate.query.filter_by(
            track_id=track_id, is_active=True, required_for_checkin=True,
        )
        .order_by(TrackWaiverTemplate.updated_at.desc(), TrackWaiverTemplate.id.desc())
        .first()
    )


def required_waiver_template_for_event(event):
    """Return the event waiver, falling back to the track selection for legacy events."""
    if event and event.waiver_template_id:
        return TrackWaiverTemplate.query.filter_by(
            id=event.waiver_template_id,
            track_id=event.track_id,
        ).first()
    if not event:
        return None
    return track_default_waiver(event.track_id)


def event_waiver_options(event):
    return TrackWaiverTemplate.query.filter_by(track_id=event.track_id).order_by(
        TrackWaiverTemplate.title.asc(), TrackWaiverTemplate.id.asc()
    ).all()


def event_driver_waiver(event, driver_id, template, *, include_track=False, lock=False):
    query = DriverWaiver.query.filter_by(
        track_id=event.track_id, driver_id=driver_id, waiver_template_id=template.id,
    ).filter(DriverWaiver.status != VOIDED_WAIVER)
    if include_track and not event.waiver_revision:
        query = query.filter(or_(DriverWaiver.event_id == event.id, DriverWaiver.event_id.is_(None)))
    else:
        query = query.filter_by(event_id=event.id)
    if lock:
        query = query.populate_existing().with_for_update()
    return query.order_by(
        DriverWaiver.event_id.desc(), DriverWaiver.updated_at.desc(), DriverWaiver.id.desc()
    ).first()


def assign_event_waiver(event, driver_id, template):
    waiver = event_driver_waiver(event, driver_id, template, lock=True)
    if not waiver:
        waiver = DriverWaiver(
            track_id=event.track_id, driver_id=driver_id, event_id=event.id,
            waiver_template_id=template.id, status="not_sent",
        )
        db.session.add(waiver)
    return waiver


def replace_event_waiver(event, template_id, *, expected_revision, confirmed):
    """Switch requirements and assign fresh records in the same transaction."""
    db.session.refresh(event, with_for_update=True)
    if type(expected_revision) is not int or expected_revision != event.waiver_revision:
        raise EventWaiverChangeError(
            "The waiver changed since you opened this event. Review the current waiver and try again.",
            "waiver_changed", 409,
        )
    if not confirmed:
        raise EventWaiverChangeError(WAIVER_REPLACEMENT_WARNING, "confirmation_required")
    template = TrackWaiverTemplate.query.filter_by(
        id=template_id, track_id=event.track_id,
    ).with_for_update().first()
    if not template:
        raise EventWaiverChangeError("Choose a waiver from your track.", "invalid_waiver")
    current = required_waiver_template_for_event(event)
    if current and template.id == current.id:
        return False

    old_waivers = DriverWaiver.query.filter_by(track_id=event.track_id, event_id=event.id).filter(
        DriverWaiver.status != VOIDED_WAIVER,
    ).order_by(DriverWaiver.id).populate_existing().with_for_update().all()
    for waiver in old_waivers:
        waiver.status = VOIDED_WAIVER
        waiver.signing_url = None

    event.waiver_template_id = template.id
    event.waiver_revision += 1
    drivers = db.session.query(EventRegistration.user_id).filter_by(event_id=event.id).with_for_update().all()
    for driver_id in {row.user_id for row in drivers}:
        db.session.add(DriverWaiver(
            track_id=event.track_id, driver_id=driver_id, event_id=event.id,
            waiver_template_id=template.id, status="not_sent",
        ))
    return True


def event_waiver_status(event, driver_id, *, lock=False, replacement_only=False):
    if lock:
        db.session.refresh(event, with_for_update=True)
    if replacement_only and not event.waiver_revision:
        return "not_required", None
    template = required_waiver_template_for_event(event)
    if not template:
        return ("missing" if event.waiver_revision else "not_required"), None
    waiver = event_driver_waiver(event, driver_id, template, include_track=True, lock=lock)
    return ("signed" if waiver and waiver.status == "signed" else "missing"), waiver


def get_required_waiver_status(track_id, driver_id, event_id=None):
    if event_id is not None:
        event = Event.query.filter_by(id=event_id, track_id=track_id).first()
        return event_waiver_status(event, driver_id) if event else ("missing", None)
    template = track_default_waiver(track_id)
    if not template:
        return "not_required", None
    waiver = DriverWaiver.query.filter_by(
        track_id=track_id, driver_id=driver_id, waiver_template_id=template.id, event_id=None,
    ).filter(DriverWaiver.status != VOIDED_WAIVER).order_by(DriverWaiver.updated_at.desc()).first()
    return ("signed" if waiver and waiver.status == "signed" else "missing"), waiver
