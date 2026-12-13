from calendar import Calendar
from datetime import date, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app, url_for
from itsdangerous import BadData, URLSafeSerializer
from sqlalchemy import and_, or_

from ..models import Event, PrivateRentalBooking, PrivateRentalDateOverride, PrivateRentalSlot, Track, db


BOOKING_HOLD_MINUTES = 35
MAX_RENTAL_BATCH_DAYS = 366


class RentalInviteError(ValueError):
    def __init__(self, message, code, status):
        super().__init__(message)
        self.code = code
        self.status = status


def confirmed_private_rental(event):
    if event.event_type != "private" or not event.private_owner_user_id:
        return None
    return PrivateRentalBooking.query.filter_by(
        event_id=event.id, user_id=event.private_owner_user_id, status="confirmed", payment_status="paid",
    ).first()


def rental_invite_open(event):
    try:
        timezone = ZoneInfo(current_app.config.get("TRACK_TIMEZONE") or "America/New_York")
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("UTC")
    now = datetime.now(timezone)
    return event.event_date > now.date() or (
        event.event_date == now.date() and (event.event_end_time is None or now.time() < event.event_end_time)
    )


def _rental_invite_serializer():
    return URLSafeSerializer(
        current_app.secret_key, salt="private-rental-driver-invite", signer_kwargs={"digest_method": sha256},
    )


def private_rental_invite_url(event, user_id):
    if event.private_owner_user_id != user_id or not rental_invite_open(event) or not confirmed_private_rental(event):
        return None
    token = _rental_invite_serializer().dumps([event.id, user_id])
    path = url_for("user.private_rental_invite", token=token)
    base = (current_app.config.get("APP_BASE_URL") or "").rstrip("/")
    return f"{base}{path}" if base else url_for("user.private_rental_invite", token=token, _external=True)


def private_rental_event_for_invite(token, *, for_update=False):
    try:
        event_id, host_id = _rental_invite_serializer().loads(token)
        if type(event_id) is not int or type(host_id) is not int:
            return None
    except (BadData, TypeError, ValueError):
        return None
    query = Event.query.filter_by(id=event_id, private_owner_user_id=host_id, event_type="private")
    if for_update:
        query = query.populate_existing().with_for_update()
    event = query.first()
    return event if event and confirmed_private_rental(event) else None


def rental_month_context(raw_month=None, today=None):
    today = today or date.today()
    first = today.replace(day=1)
    if raw_month:
        try:
            first = datetime.strptime(raw_month, "%Y-%m").date().replace(day=1)
        except (TypeError, ValueError):
            pass
    previous_month = (first - timedelta(days=1)).replace(day=1)
    next_month = (first + timedelta(days=32)).replace(day=1)
    return {
        "first": first,
        "weeks": Calendar(firstweekday=6).monthdatescalendar(first.year, first.month),
        "label": first.strftime("%B %Y"),
        "month_value": first.strftime("%Y-%m"),
        "previous_value": previous_month.strftime("%Y-%m"),
        "next_value": next_month.strftime("%Y-%m"),
        "range_start": first - timedelta(days=7),
        "range_end": next_month + timedelta(days=7),
    }


def booking_is_active(booking, now=None):
    now = now or datetime.utcnow()
    if booking.status == "confirmed" and booking.payment_status == "paid":
        return True
    return (
        booking.status == "pending"
        and booking.payment_status == "pending"
        and booking.expires_at is not None
        and booking.expires_at > now
    )


def active_bookings_by_slot(slot_ids, now=None, *, for_update=False):
    if not slot_ids:
        return {}
    now = now or datetime.utcnow()
    query = (
        PrivateRentalBooking.query.filter(
            PrivateRentalBooking.slot_id.in_(slot_ids),
            PrivateRentalBooking.status.in_(("pending", "confirmed")),
        )
        .order_by(PrivateRentalBooking.created_at.desc(), PrivateRentalBooking.id.desc())
    )
    if for_update:
        # Writers hold the slot lock and need a current read even after an earlier snapshot.
        query = query.populate_existing().with_for_update()
    result = {}
    for booking in query.all():
        if booking.slot_id not in result and booking_is_active(booking, now=now):
            result[booking.slot_id] = booking
    return result


def lock_rental_booking(booking):
    # Keep the track lock ahead of the slot and booking locks used by scheduling writers.
    Track.query.filter_by(id=booking.slot.track_id).with_for_update().one()
    db.session.refresh(booking, with_for_update=True)
    return PrivateRentalSlot.query.filter_by(id=booking.slot_id).populate_existing().with_for_update().one()


def create_rental_hold(slot, user_id, car_id, payment_method, payment_mode):
    booking = PrivateRentalBooking(
        slot_id=slot.id,
        user_id=user_id,
        car_id=car_id,
        amount_cents=max(0, slot.price_cents or 0),
        payment_method=payment_method,
        payment_mode=payment_mode,
        payment_status="pending",
        status="pending",
        expires_at=datetime.utcnow() + timedelta(minutes=BOOKING_HOLD_MINUTES),
    )
    db.session.add(booking)
    db.session.flush()
    return booking


def slot_conflicts_with_event(track_id, slot_date, start_time, end_time, exclude_event_id=None):
    query = Event.query.filter(Event.track_id == track_id, Event.event_date == slot_date)
    if exclude_event_id:
        query = query.filter(Event.id != exclude_event_id)
    return query.filter(_event_overlaps_window(start_time, end_time)).with_for_update(read=True).first()


def _event_overlaps_window(start_time, end_time):
    return or_(
        Event.event_start_time.is_(None),
        Event.event_end_time.is_(None),
        and_(Event.event_start_time < end_time, Event.event_end_time > start_time),
    )


def rental_availability_conflicts(track_id, slot_dates, start_time, end_time, *, approved_closed_dates=()):
    """Check a batch against the current schedule while the caller holds the track lock."""
    slots = (
        PrivateRentalSlot.query.with_entities(PrivateRentalSlot.slot_date, PrivateRentalSlot.is_active)
        .filter(
            PrivateRentalSlot.track_id == track_id,
            PrivateRentalSlot.slot_date.in_(slot_dates),
            or_(
                and_(
                    PrivateRentalSlot.is_active.is_(True),
                    PrivateRentalSlot.start_time < end_time,
                    PrivateRentalSlot.end_time > start_time,
                ),
                and_(PrivateRentalSlot.start_time == start_time, PrivateRentalSlot.end_time == end_time),
            ),
        )
        .order_by(PrivateRentalSlot.is_active.desc())
        .with_for_update(read=True)
        .all()
    )
    conflicts = {}
    for slot_date, is_active in slots:
        if is_active:
            conflicts.setdefault(slot_date, ("rental_conflict", "That time overlaps another private rental slot."))
        else:
            conflicts.setdefault(slot_date, ("duplicate_slot", "That exact rental slot already exists."))

    remaining = set(slot_dates) - conflicts.keys()
    unchecked = remaining.difference(approved_closed_dates)
    if unchecked:
        blocked = db.session.query(PrivateRentalDateOverride.date).filter(
            PrivateRentalDateOverride.track_id == track_id,
            PrivateRentalDateOverride.date.in_(unchecked),
            PrivateRentalDateOverride.blocked.is_(True),
        ).with_for_update(read=True).all()
        for (day,) in blocked:
            conflicts[day] = ("date_blocked", "This date is closed to private rentals.")
            remaining.remove(day)
    if remaining:
        events = (
            Event.query.with_entities(Event.event_date, Event.event_name)
            .filter(Event.track_id == track_id, Event.event_date.in_(remaining), _event_overlaps_window(start_time, end_time))
            .order_by(Event.id.asc())
            .with_for_update(read=True)
            .all()
        )
        for event_date, event_name in events:
            conflicts.setdefault(event_date, ("event_conflict", f"That time overlaps {event_name}. Choose another window."))
    return conflicts


def publish_rental_availability(
    track_id, dates, *, name, start_time, end_time, price_cents, driver_limit, created_by_employee_id,
):
    Track.query.filter_by(id=track_id).with_for_update().one()
    created_dates, conflicts = stage_rental_availability(
        track_id, dates, name=name, start_time=start_time, end_time=end_time, price_cents=price_cents,
        driver_limit=driver_limit, created_by_employee_id=created_by_employee_id,
    )
    db.session.commit()
    return created_dates, conflicts


def stage_rental_availability(
    track_id, dates, *, name, start_time, end_time, price_cents, driver_limit, created_by_employee_id,
    reopen_automatic_on=(),
):
    conflicts = rental_availability_conflicts(track_id, dates, start_time, end_time,
                                             approved_closed_dates=reopen_automatic_on)
    created_dates = [day for day in dates if day not in conflicts]
    db.session.add_all([
        PrivateRentalSlot(
            track_id=track_id, name=name, slot_date=day, start_time=start_time, end_time=end_time,
            price_cents=price_cents, driver_limit=driver_limit, created_by_employee_id=created_by_employee_id,
        )
        for day in created_dates
    ])
    reusable_dates = [day for day, (code, _message) in conflicts.items() if code == "duplicate_slot"]
    if reusable_dates:
        reusable = PrivateRentalSlot.query.filter(
            PrivateRentalSlot.track_id == track_id, PrivateRentalSlot.slot_date.in_(reusable_dates),
            PrivateRentalSlot.start_time == start_time, PrivateRentalSlot.end_time == end_time,
            PrivateRentalSlot.is_active.is_(False),
            or_(PrivateRentalSlot.cleared_at.is_not(None),
                and_(PrivateRentalSlot.automatic.is_(True), PrivateRentalSlot.slot_date.in_(reopen_automatic_on))),
        ).with_for_update().all()
        bookings = active_bookings_by_slot([slot.id for slot in reusable], for_update=True)
        blocked = {day for (day,) in db.session.query(PrivateRentalDateOverride.date).filter(
            PrivateRentalDateOverride.track_id == track_id, PrivateRentalDateOverride.date.in_(reusable_dates),
            PrivateRentalDateOverride.blocked.is_(True),
        ).with_for_update(read=True).all()}.difference(reopen_automatic_on)
        for slot in reusable:
            if (slot.id in bookings or slot.slot_date in blocked
                or slot_conflicts_with_event(track_id, slot.slot_date, start_time, end_time)):
                continue
            slot.automatic = False
            slot.is_active = True
            slot.name = name
            slot.price_cents = price_cents
            slot.driver_limit = driver_limit
            slot.created_by_employee_id = created_by_employee_id
            created_dates.append(slot.slot_date)
            del conflicts[slot.slot_date]
    return created_dates, conflicts


def slot_conflicts_with_slot(
    track_id,
    slot_date,
    start_time,
    end_time,
    exclude_slot_id=None,
):
    query = PrivateRentalSlot.query.filter(
        PrivateRentalSlot.track_id == track_id,
        PrivateRentalSlot.slot_date == slot_date,
        PrivateRentalSlot.is_active.is_(True),
        PrivateRentalSlot.start_time < end_time,
        PrivateRentalSlot.end_time > start_time,
    )
    if exclude_slot_id:
        query = query.filter(PrivateRentalSlot.id != exclude_slot_id)
    return query.order_by(PrivateRentalSlot.start_time.asc()).with_for_update(read=True).first()


def event_conflicts_with_rental_slot(
    track_id,
    event_date,
    start_time=None,
    end_time=None,
    exclude_slot_id=None,
):
    query = PrivateRentalSlot.query.filter(
        PrivateRentalSlot.track_id == track_id,
        PrivateRentalSlot.slot_date == event_date,
        PrivateRentalSlot.is_active.is_(True),
    )
    if exclude_slot_id:
        query = query.filter(PrivateRentalSlot.id != exclude_slot_id)
    if start_time and end_time:
        query = query.filter(
            PrivateRentalSlot.start_time < end_time,
            PrivateRentalSlot.end_time > start_time,
        )
    return query.order_by(PrivateRentalSlot.start_time.asc()).with_for_update(read=True).first()
