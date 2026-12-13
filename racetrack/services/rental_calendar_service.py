from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app

from ..models import (
    Event, EventRegistration, PrivateRentalBooking, PrivateRentalDateChange, PrivateRentalDateOverride,
    PrivateRentalInvitation, PrivateRentalPolicy, PrivateRentalSlot, Track, User, db,
)
from .rental_service import RentalInviteError, _event_overlaps_window, active_bookings_by_slot, rental_month_context


def rental_today():
    try:
        timezone = ZoneInfo(current_app.config.get("TRACK_TIMEZONE") or "America/New_York")
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("UTC")
    return datetime.now(timezone).date()


def rental_date(value):
    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        day = date.fromisoformat(value)
    except ValueError:
        raise RentalInviteError("Choose a valid calendar date.", "invalid_date", 400) from None
    if day < rental_today() or day > rental_today() + timedelta(days=366):
        raise RentalInviteError("Choose a date within the next year.", "invalid_date", 400)
    return day


def _terms(values):
    try:
        start = datetime.strptime(values["start_time"], "%H:%M").time()
        end = datetime.strptime(values["end_time"], "%H:%M").time()
    except (KeyError, TypeError, ValueError):
        raise RentalInviteError("Choose start and end times.", "invalid_time", 400) from None
    if end <= start:
        raise RentalInviteError("End time must be after start time.", "invalid_time", 400)
    try:
        price = Decimal(str(values.get("price")))
        drivers = int(str(values.get("driver_limit")))
        if not 0 <= price <= 10_000_000 or not 1 <= drivers <= 500:
            raise ValueError
        cents = int((price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        raise RentalInviteError("Enter a valid price and a driver limit from 1 to 500.", "invalid_terms", 400) from None
    return {"start_time": start, "end_time": end, "price_cents": cents, "driver_limit": drivers}


def lock_rental_track(track_id):
    return Track.query.filter_by(id=track_id).with_for_update().one()


def _policy(track_id):
    return PrivateRentalPolicy.query.filter_by(track_id=track_id).first()


def _day_override(track_id, day):
    return db.session.get(PrivateRentalDateOverride, (track_id, day))


def _day_slots(track_id, day):
    return PrivateRentalSlot.query.filter_by(track_id=track_id, slot_date=day).order_by(PrivateRentalSlot.id).all()


def _terms_payload(source):
    return {
        "start_time": source.start_time.strftime("%H:%M"),
        "end_time": source.end_time.strftime("%H:%M"),
        "price": f"{Decimal(source.price_cents) / 100:.2f}",
        "driver_limit": source.driver_limit,
    }


def rental_policy_payload(track_id, month=None):
    policy = _policy(track_id)
    defaults = policy or PrivateRentalPolicy(
        start_time=time(9), end_time=time(17), price_cents=250000, driver_limit=20,
    )
    calendar = rental_month_context(month, today=rental_today())
    overrides = PrivateRentalDateOverride.query.filter(
        PrivateRentalDateOverride.track_id == track_id,
        PrivateRentalDateOverride.date >= calendar["range_start"],
        PrivateRentalDateOverride.date <= calendar["range_end"],
    ).all()
    return {
        "enabled": bool(policy and policy.enabled),
        "booking_days": policy.booking_days if policy else 90,
        **_terms_payload(defaults),
        "overrides": {
            row.date.isoformat(): {"blocked": True} if row.blocked else {"blocked": False, **_terms_payload(row)}
            for row in overrides
        },
    }


def _refresh_locked(policy, today):
    track_id = policy.track_id
    end = today + timedelta(days=policy.booking_days)
    slots = PrivateRentalSlot.query.filter(
        PrivateRentalSlot.track_id == track_id, PrivateRentalSlot.slot_date >= today,
    ).order_by(PrivateRentalSlot.id).with_for_update().all()
    bookings = active_bookings_by_slot([slot.id for slot in slots], for_update=True)
    open_days = {}
    if policy.enabled:
        occupied = {day for (day,) in db.session.query(Event.event_date).filter(
            Event.track_id == track_id, Event.event_date >= today, Event.event_date < end,
        ).with_for_update(read=True).all()}
        occupied.update(slot.slot_date for slot in slots if slot.id in bookings)
        manual_by_date = {}
        for slot in slots:
            if slot.is_active and not slot.automatic:
                manual_by_date.setdefault(slot.slot_date, []).append(slot)
        overrides = {row.date: row for row in PrivateRentalDateOverride.query.filter(
            PrivateRentalDateOverride.track_id == track_id,
            PrivateRentalDateOverride.date >= today,
            PrivateRentalDateOverride.date < end,
        ).with_for_update(read=True).all()}
        for offset in range(policy.booking_days):
            day = today + timedelta(days=offset)
            override = overrides.get(day)
            if day in occupied or (override and override.blocked):
                continue
            terms = override or policy
            if any(slot.start_time < terms.end_time and slot.end_time > terms.start_time
                   for slot in manual_by_date.get(day, ())):
                continue
            open_days[day] = terms

    exact = {(slot.slot_date, slot.start_time, slot.end_time): slot for slot in slots}
    keep = set()
    for day, terms in open_days.items():
        slot = exact.get((day, terms.start_time, terms.end_time))
        if slot and not slot.automatic:
            continue
        if not slot:
            slot = PrivateRentalSlot(
                track_id=track_id, slot_date=day, start_time=terms.start_time, end_time=terms.end_time,
                automatic=True,
            )
            db.session.add(slot)
        else:
            keep.add(slot.id)
        slot.is_active = True
        slot.price_cents = terms.price_cents
        slot.driver_limit = terms.driver_limit
    for slot in slots:
        if slot.automatic and slot.id not in keep and slot.id not in bookings:
            slot.is_active = False


def refresh_rental_calendar(track_id=None):
    query = db.session.query(PrivateRentalPolicy.track_id)
    if track_id is not None:
        query = query.filter_by(track_id=track_id)
    today = rental_today()
    for (policy_track_id,) in query.order_by(PrivateRentalPolicy.track_id).all():
        lock_rental_track(policy_track_id)
        policy = PrivateRentalPolicy.query.filter_by(track_id=policy_track_id).populate_existing().with_for_update().one()
        _refresh_locked(policy, today)
        db.session.commit()


def save_rental_policy(track_id, values, *, enabled):
    terms = _terms(values)
    try:
        days = int(str(values.get("booking_days")))
    except (ValueError, TypeError):
        days = 0
    if not 1 <= days <= 365:
        raise RentalInviteError("Choose a booking window from 1 to 365 days.", "invalid_window", 400)
    lock_rental_track(track_id)
    policy = _policy(track_id)
    if not policy:
        policy = PrivateRentalPolicy(track_id=track_id)
        db.session.add(policy)
    policy.enabled = enabled
    policy.booking_days = days
    for key, value in terms.items():
        setattr(policy, key, value)
    _refresh_locked(policy, rental_today())
    db.session.commit()


def save_rental_override(track_id, day, action, values):
    if action not in {"block", "custom", "reset"}:
        raise RentalInviteError("Choose how this date should be handled.", "invalid_action", 400)
    terms = _terms(values) if action == "custom" else {}
    lock_rental_track(track_id)
    policy = _policy(track_id)
    if not policy or not policy.enabled:
        raise RentalInviteError("Turn on automatic availability first.", "automatic_disabled", 409)
    slots = _day_slots(track_id, day)
    if active_bookings_by_slot([slot.id for slot in slots], for_update=True):
        raise RentalInviteError("This day has a booking or an active checkout.", "date_reserved", 409)
    if action == "custom" and any(
        slot.is_active and not slot.automatic
        and slot.start_time < terms["end_time"] and slot.end_time > terms["start_time"]
        for slot in slots
    ):
        raise RentalInviteError("These hours overlap a manually added opening. Choose another time.", "rental_conflict", 409)
    override = _day_override(track_id, day)
    if action == "reset":
        if override:
            db.session.delete(override)
    else:
        if not override:
            override = PrivateRentalDateOverride(track_id=track_id, date=day)
            db.session.add(override)
        override.blocked = action == "block"
        for key, value in terms.items():
            setattr(override, key, value)
    _refresh_locked(policy, rental_today())
    db.session.commit()


def rental_day_is_unavailable(slot, booking=None):
    policy = _policy(slot.track_id)
    if not slot.automatic and not (policy and policy.enabled):
        return False
    override = _day_override(slot.track_id, slot.slot_date)
    if override and override.blocked:
        return True
    events = Event.query.filter_by(track_id=slot.track_id, event_date=slot.slot_date)
    if booking and booking.event_id:
        events = events.filter(Event.id != booking.event_id)
    day_slots = _day_slots(slot.track_id, slot.slot_date)
    if booking and not slot.automatic:
        # A manual checkout already in progress keeps its original time window.
        events = events.filter(_event_overlaps_window(slot.start_time, slot.end_time))
        day_slots = [item for item in day_slots if item.start_time < slot.end_time and item.end_time > slot.start_time]
    if events.first():
        return True
    bookings = active_bookings_by_slot([item.id for item in day_slots])
    if booking:
        return any(item.id != booking.id for item in bookings.values())
    return bool(bookings)


def customer_rental_slots(slots, bookings):
    """Keep a customer's own reservation visible while hiding sold or blocked automatic days."""
    if not slots:
        return slots
    track_ids = {slot.track_id for slot in slots}
    automatic_tracks = {track_id for (track_id,) in db.session.query(PrivateRentalPolicy.track_id).filter(
        PrivateRentalPolicy.track_id.in_(track_ids), PrivateRentalPolicy.enabled.is_(True),
    ).all()}
    automatic_tracks.update(slot.track_id for slot in slots if slot.automatic)
    if not automatic_tracks:
        return slots
    days = {slot.slot_date for slot in slots if slot.track_id in automatic_tracks}
    closed = set(db.session.query(Event.track_id, Event.event_date).filter(
        Event.track_id.in_(automatic_tracks), Event.event_date.in_(days),
    ).all())
    closed.update(db.session.query(PrivateRentalDateOverride.track_id, PrivateRentalDateOverride.date).filter(
        PrivateRentalDateOverride.track_id.in_(automatic_tracks), PrivateRentalDateOverride.date.in_(days),
        PrivateRentalDateOverride.blocked.is_(True),
    ).all())
    closed.update((slot.track_id, slot.slot_date) for slot in slots if slot.id in bookings)
    return [slot for slot in slots if slot.id in bookings or slot.track_id not in automatic_tracks
            or (slot.track_id, slot.slot_date) not in closed]


def prepare_public_event_date(track_id, day):
    """Public events take precedence over unreserved automatic slots."""
    slots = _day_slots(track_id, day)
    policy = _policy(track_id)
    automatic_days = bool(policy and policy.enabled)
    if automatic_days or any(slot.automatic for slot in slots):
        if (
            active_bookings_by_slot([slot.id for slot in slots], for_update=True)
            or Event.query.filter_by(track_id=track_id, event_date=day, event_type="private").first()
        ):
            raise RentalInviteError(
                "This day has a private rental or active checkout. Move the booking or choose another date.",
                "date_reserved", 409,
            )
        for slot in slots:
            if slot.automatic:
                slot.is_active = False
    return automatic_days


def office_rental_booking(track_id, booking_id, *, for_update=False):
    if for_update:
        lock_rental_track(track_id)
    query = PrivateRentalBooking.query.join(PrivateRentalSlot).filter(
        PrivateRentalBooking.id == booking_id, PrivateRentalSlot.track_id == track_id,
    )
    if for_update:
        query = query.populate_existing().with_for_update()
    booking = query.first()
    if booking is None:
        raise RentalInviteError("Private day booking not found.", "booking_not_found", 404)
    return booking


def reschedule_private_day(track_id, booking_id, day, actor):
    booking = office_rental_booking(track_id, booking_id, for_update=True)
    event = booking.event
    slot = booking.slot
    if (
        booking.status != "confirmed" or not event or event.event_date < rental_today()
        or EventRegistration.query.filter(
            EventRegistration.event_id == event.id, EventRegistration.checked_in_at.is_not(None),
        ).first()
    ):
        raise RentalInviteError("Only an upcoming private day before check-in can be moved.", "cannot_move", 409)
    previous = event.event_date
    if day == previous:
        return booking, previous, []
    slots = _day_slots(track_id, day)
    override = _day_override(track_id, day)
    if (
        (override and override.blocked) or Event.query.filter_by(track_id=track_id, event_date=day).first()
        or active_bookings_by_slot([item.id for item in slots], for_update=True)
    ):
        raise RentalInviteError("This day is blocked, scheduled, or already reserved.", "date_unavailable", 409)
    destination = next(
        (item for item in slots if item.start_time == slot.start_time and item.end_time == slot.end_time), None,
    )
    if not destination:
        destination = PrivateRentalSlot(
            track_id=track_id, slot_date=day, name=slot.name, start_time=slot.start_time,
            end_time=slot.end_time, price_cents=slot.price_cents, driver_limit=slot.driver_limit,
            automatic=slot.automatic,
        )
        db.session.add(destination)
    destination.is_active = True
    booking.slot = destination
    event.event_date = day
    db.session.add(PrivateRentalDateChange(
        booking_id=booking.id, previous_date=previous, new_date=day, changed_by=actor,
    ))
    guests = db.session.query(EventRegistration.user_id).filter_by(event_id=event.id).union(
        db.session.query(PrivateRentalInvitation.recipient_id).filter_by(event_id=event.id),
    )
    recipients = {booking.buyer.email, *(email for (email,) in db.session.query(User.email).filter(
        User.id.in_(guests.statement), User.deleted_at.is_(None),
    ).all())}
    db.session.commit()
    return booking, previous, sorted(recipients)
