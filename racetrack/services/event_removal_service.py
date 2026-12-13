from datetime import datetime

from sqlalchemy import and_, or_

from ..models import (
    DriverTicketOrder, DriverWaiver, Event, EventRegistration, PrivateRentalBooking,
    PrivateRentalInvitation, PrivateRentalSlot, SocialPost, SpectatorCartItem, SpectatorOrderItem, SpectatorTicketOrder,
    TrackCarStatus, TrackRun, db,
)
from .rental_calendar_service import customer_rental_slots, lock_rental_track
from .rental_service import active_bookings_by_slot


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


def _stage_event_removal(track_id, reviewed):
    if not reviewed:
        return 0
    rows = review_event_removal(track_id, event_ids=reviewed, for_update=True)
    removable = [event for event, reason in rows if not reason and reviewed[event.id] == event.event_date.isoformat()]
    if removable:
        SpectatorCartItem.query.filter(SpectatorCartItem.event_id.in_([event.id for event in removable])).delete(
            synchronize_session=False,
        )
        for event in removable:
            db.session.delete(event)
    return len(removable)


def remove_reviewed_events(track_id, reviewed):
    lock_rental_track(track_id)
    count = _stage_event_removal(track_id, reviewed)
    db.session.commit()
    return count


def review_rental_removal(track_id, *, dates=None, slot_ids=None, for_update=False):
    query = PrivateRentalSlot.query.filter_by(track_id=track_id, is_active=True)
    if dates is not None:
        query = query.filter(PrivateRentalSlot.slot_date.in_(dates))
    if slot_ids is not None:
        query = query.filter(PrivateRentalSlot.id.in_(slot_ids))
    if for_update:
        query = query.populate_existing().with_for_update()
    slots = query.order_by(PrivateRentalSlot.id).all()
    if not slots:
        return []
    ids = [slot.id for slot in slots]
    active = active_bookings_by_slot(ids, for_update=for_update)
    payment_records = db.session.query(PrivateRentalBooking.slot_id, PrivateRentalBooking.event_id).filter(
        PrivateRentalBooking.slot_id.in_(ids),
        or_(PrivateRentalBooking.event_id.is_not(None), PrivateRentalBooking.payment_status == "paid",
            and_(PrivateRentalBooking.payment_status == "pending", or_(
                PrivateRentalBooking.provider_session_id.is_not(None),
                PrivateRentalBooking.provider_transaction_id.is_not(None),
            ))),
    ).order_by(PrivateRentalBooking.id)
    if for_update:
        payment_records = payment_records.with_for_update(read=True)
    protected = dict(payment_records.all())
    return [
        (slot, "Has a booking or checkout" if slot.id in active or slot.id in protected else None,
         active[slot.id].event_id if slot.id in active else protected.get(slot.id))
        for slot in customer_rental_slots(slots, active)
    ]


def clear_reviewed_calendar(track_id, events, rentals):
    lock_rental_track(track_id)
    event_count = _stage_event_removal(track_id, events)
    rental_count = 0
    if rentals:
        cleared_at = datetime.utcnow()
        for slot, reason, _event_id in review_rental_removal(track_id, slot_ids=rentals, for_update=True):
            if not reason and rentals[slot.id] == slot.slot_date.isoformat():
                slot.is_active = False
                slot.cleared_at = cleared_at
                rental_count += 1
    db.session.commit()
    return event_count, rental_count
