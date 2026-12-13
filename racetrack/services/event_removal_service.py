from ..models import (
    DriverTicketOrder, DriverWaiver, Event, EventRegistration, PrivateRentalBooking,
    PrivateRentalInvitation, SocialPost, SpectatorCartItem, SpectatorOrderItem, SpectatorTicketOrder,
    TrackCarStatus, TrackRun, db,
)
from .rental_calendar_service import lock_rental_track


def review_event_removal(track_id, *, dates=None, event_ids=None, for_update=False):
    query = Event.query.filter_by(track_id=track_id)
    if dates is not None:
        query = query.filter(Event.event_date.in_(dates))
    if event_ids is not None:
        query = query.filter(Event.id.in_(event_ids))
    if for_update:
        query = query.populate_existing().with_for_update()
    events = query.order_by(Event.id).all()
    public_ids = [event.id for event in events if event.event_type == "public"]
    protected = {}
    if public_ids:
        for message, models in (
            ("Has tickets or orders", (DriverTicketOrder, SpectatorTicketOrder, SpectatorOrderItem)),
            ("Has registrations or waivers", (EventRegistration, DriverWaiver)),
            ("Has track activity or community posts", (TrackRun, TrackCarStatus, SocialPost)),
            ("Has private rental records", (PrivateRentalBooking, PrivateRentalInvitation)),
        ):
            for model in models:
                references = db.session.query(model.event_id).filter(model.event_id.in_(public_ids))
                if for_update:
                    references = references.with_for_update(read=True)
                for (event_id,) in references:
                    protected.setdefault(event_id, message)
    return [
        (event, protected.get(event.id) if event.event_type == "public" else "Private rental event")
        for event in sorted(events, key=lambda item: (item.event_date, item.id))
    ]


def remove_reviewed_events(track_id, reviewed):
    lock_rental_track(track_id)
    rows = review_event_removal(track_id, event_ids=reviewed, for_update=True)
    removable = [event for event, reason in rows if not reason and reviewed[event.id] == event.event_date.isoformat()]
    if removable:
        SpectatorCartItem.query.filter(SpectatorCartItem.event_id.in_([event.id for event in removable])).delete(
            synchronize_session=False,
        )
        for event in removable:
            db.session.delete(event)
    db.session.commit()
    return len(removable)
