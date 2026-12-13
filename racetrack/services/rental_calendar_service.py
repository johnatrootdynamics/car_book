from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app

from ..models import (
    Event, EventRegistration, PrivateRentalBooking, PrivateRentalDateChange, PrivateRentalDateOverride,
    PrivateRentalInvitation, PrivateRentalPolicy, PrivateRentalSlot, Track, User, db,
)
from .rental_service import (
    MAX_RENTAL_BATCH_DAYS, RentalInviteError, _event_overlaps_window, active_bookings_by_slot,
    rental_month_context, stage_rental_availability,
)


class RentalScheduleApprovalRequired(RentalInviteError):
    def __init__(self, days):
        super().__init__("Selected dates are closed to private rentals. Approve reopening them to continue.",
                         "rental_dates_closed", 409)
        self.closed_dates = [day.isoformat() for day in sorted(days)]


def rental_today():
    try:
        timezone = ZoneInfo(current_app.config.get("TRACK_TIMEZONE") or "America/New_York")
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("UTC")
    return datetime.now(timezone).date()


def rental_date(value, *, max_days=366):
    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        day = date.fromisoformat(value)
    except ValueError:
        raise RentalInviteError("Choose a valid calendar date.", "invalid_date", 400) from None
    today = rental_today()
    if day < today or (max_days is not None and day > today + timedelta(days=max_days)):
        message = "Choose an upcoming date." if max_days is None else "Choose a date within the next year."
        raise RentalInviteError(message, "invalid_date", 400)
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


def closed_rental_dates(track_id, first_day):
    return [day.isoformat() for (day,) in db.session.query(PrivateRentalDateOverride.date).filter(
        PrivateRentalDateOverride.track_id == track_id, PrivateRentalDateOverride.date >= first_day,
        PrivateRentalDateOverride.blocked.is_(True),
    ).order_by(PrivateRentalDateOverride.date)]


def _locked_closures(track_id, dates):
    return PrivateRentalDateOverride.query.filter(
        PrivateRentalDateOverride.track_id == track_id, PrivateRentalDateOverride.date.in_(dates),
        PrivateRentalDateOverride.blocked.is_(True),
    ).populate_existing().with_for_update().all()


def _reopen_closures(overrides):
    for override in overrides:
        if override.start_time is not None and override.end_time is not None:
            override.blocked = False
        else:
            db.session.delete(override)


def _day_slots(track_id, day):
    return PrivateRentalSlot.query.filter_by(track_id=track_id, slot_date=day).order_by(PrivateRentalSlot.id).all()


def _model_terms(source):
    return {name: getattr(source, name) for name in ("start_time", "end_time", "price_cents", "driver_limit")}


def _session_payload(terms):
    return {
        "start_time": terms["start_time"].strftime("%H:%M"), "end_time": terms["end_time"].strftime("%H:%M"),
        "price": f"{Decimal(terms['price_cents']) / 100:.2f}", "driver_limit": terms["driver_limit"],
    }


def _terms_payload(source):
    return _session_payload(_model_terms(source))


def _schedule_terms(sessions):
    if not isinstance(sessions, list) or not 1 <= len(sessions) <= 12 or not all(isinstance(row, dict) for row in sessions):
        raise RentalInviteError("Enter between 1 and 12 sessions per day.", "invalid_sessions", 400)
    ordered = sorted(map(_terms, sessions), key=lambda row: row["start_time"])
    if any(first["end_time"] > second["start_time"] for first, second in zip(ordered, ordered[1:])):
        raise RentalInviteError("Session times must not overlap.", "rental_conflict", 400)
    return ordered


def _event_blocks_session(event, start, end):
    return (event.event_type != "private" or not event.event_start_time or not event.event_end_time
            or (event.event_start_time < end and event.event_end_time > start))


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
        "sessions": [_terms_payload(defaults), *(defaults.extra_sessions or [])],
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
    open_sessions = {}
    if policy.enabled:
        events_by_date = {}
        events = Event.query.filter(
            Event.track_id == track_id, Event.event_date >= today, Event.event_date < end,
        ).with_for_update(read=True).all()
        for event in events:
            events_by_date.setdefault(event.event_date, []).append(event)
        conflicts_by_date = {}
        for slot in slots:
            if slot.id in bookings or (slot.is_active and not slot.automatic):
                conflicts_by_date.setdefault(slot.slot_date, []).append(slot)
        overrides = {row.date: row for row in PrivateRentalDateOverride.query.filter(
            PrivateRentalDateOverride.track_id == track_id,
            PrivateRentalDateOverride.date >= today,
            PrivateRentalDateOverride.date < end,
        ).with_for_update(read=True).all()}
        defaults = [_model_terms(policy), *map(_terms, policy.extra_sessions or [])]
        for offset in range(policy.booking_days):
            day = today + timedelta(days=offset)
            override = overrides.get(day)
            if override and override.blocked:
                continue
            for terms in [_model_terms(override)] if override else defaults:
                start, stop = terms["start_time"], terms["end_time"]
                if any(_event_blocks_session(event, start, stop) for event in events_by_date.get(day, ())):
                    continue
                if any(slot.start_time < stop and slot.end_time > start for slot in conflicts_by_date.get(day, ())):
                    continue
                open_sessions[day, start, stop] = terms

    exact = {(slot.slot_date, slot.start_time, slot.end_time): slot for slot in slots}
    keep = set()
    for (day, start, stop), terms in open_sessions.items():
        slot = exact.get((day, start, stop))
        if slot and (not slot.automatic or slot.cleared_at is not None):
            continue
        if not slot:
            slot = PrivateRentalSlot(
                track_id=track_id, slot_date=day, start_time=start, end_time=stop,
                automatic=True,
            )
            db.session.add(slot)
        else:
            keep.add(slot.id)
        slot.is_active = True
        slot.price_cents = terms["price_cents"]
        slot.driver_limit = terms["driver_limit"]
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
    try:
        days = int(str(values.get("booking_days")))
    except (ValueError, TypeError):
        days = 0
    if not 1 <= days <= 365:
        raise RentalInviteError("Choose a booking window from 1 to 365 days.", "invalid_window", 400)
    lock_rental_track(track_id)
    policy = _policy(track_id)
    sessions = values.get("sessions", [values, *((policy.extra_sessions or []) if policy else [])])
    primary, *extras = _schedule_terms(sessions)
    if not policy:
        policy = PrivateRentalPolicy(track_id=track_id)
        db.session.add(policy)
    policy.enabled = enabled
    policy.booking_days = days
    for key, value in primary.items():
        setattr(policy, key, value)
    policy.extra_sessions = [_session_payload(terms) for terms in extras] or None
    _refresh_locked(policy, rental_today())
    db.session.commit()


def save_rental_schedule(track_id, values, *, created_by_employee_id, approved_closed_dates=()):
    if not isinstance(values, dict):
        raise RentalInviteError("Enter your private-day schedule.", "invalid_schedule", 400)
    mode = values.get("mode")
    if mode == "rolling":
        save_rental_policy(track_id, {**values, "sessions": values.get("sessions")}, enabled=True)
        return None
    if mode != "dates":
        raise RentalInviteError("Choose specific dates or a rolling window.", "invalid_schedule", 400)
    raw_dates = values.get("dates")
    if not isinstance(raw_dates, list) or not 1 <= len(raw_dates) <= MAX_RENTAL_BATCH_DAYS:
        raise RentalInviteError(f"Select 1 to {MAX_RENTAL_BATCH_DAYS} dates.", "invalid_dates", 400)
    dates = sorted({rental_date(value) for value in raw_dates})
    sessions = _schedule_terms(values.get("sessions"))
    return _publish_dated_sessions(track_id, dates, sessions, name="Private track rental",
                                   created_by_employee_id=created_by_employee_id,
                                   approved_closed_dates=approved_closed_dates, skip_public_dates=True)


def create_private_opening(track_id, day, *, name, start_time, end_time, price_cents, driver_limit,
                           created_by_employee_id, approved_closed_dates=()):
    result = _publish_dated_sessions(
        track_id, [day], [{"start_time": start_time, "end_time": end_time,
                          "price_cents": price_cents, "driver_limit": driver_limit}],
        name=name[:120], created_by_employee_id=created_by_employee_id,
        approved_closed_dates=approved_closed_dates, skip_public_dates=False,
    )
    if not result["added"]:
        conflict = result["skipped"][0]
        raise RentalInviteError(conflict["message"], conflict["code"], 409)
    return PrivateRentalSlot.query.filter_by(track_id=track_id, slot_date=day,
                                             start_time=start_time, end_time=end_time).one()


def _publish_dated_sessions(track_id, dates, sessions, *, name, created_by_employee_id,
                            approved_closed_dates, skip_public_dates):
    lock_rental_track(track_id)
    policy = _policy(track_id)
    today = rental_today()
    closures = _locked_closures(track_id, dates)
    closed_days = {override.date for override in closures}
    public_days = {day for (day,) in db.session.query(Event.event_date).filter(
        Event.track_id == track_id, Event.event_date.in_(dates), Event.event_type != "private",
    ).with_for_update(read=True).all()}
    if not skip_public_dates and not (policy and policy.enabled):
        public_days.intersection_update(closed_days)
    eligible = [day for day in dates if day not in public_days]
    closed_days.difference_update(public_days)
    if any(day.isoformat() not in approved_closed_dates for day in closed_days):
        raise RentalScheduleApprovalRequired(closed_days)
    if policy and policy.enabled:
        _refresh_locked(policy, today)
    added = 0
    published_dates = set()
    skipped = []
    for terms in sessions:
        created, conflicts = stage_rental_availability(
            track_id, eligible, name=name, created_by_employee_id=created_by_employee_id,
            approved_closed_dates=closed_days, **terms,
        )
        added += len(created)
        published_dates.update(created)
        for day in dates:
            reason = conflicts.get(day)
            if day in public_days:
                reason = ("event_conflict", "A public event is scheduled.")
            if reason:
                skipped.append({"date": day.isoformat(), **_session_payload(terms), "code": reason[0], "message": reason[1]})
    reopened = [override for override in closures if override.date in published_dates]
    _reopen_closures(reopened)
    if reopened and policy and policy.enabled:
        _refresh_locked(policy, today)
    db.session.commit()
    return {"added": added, "reopened": len(reopened), "skipped": skipped, "first_date": dates[0].isoformat()}


def save_rental_override(track_id, day, action, values):
    if action not in {"block", "custom", "reset"}:
        raise RentalInviteError("Choose how this date should be handled.", "invalid_action", 400)
    terms = _terms(values) if action == "custom" else {}
    lock_rental_track(track_id)
    policy = _policy(track_id)
    override = _day_override(track_id, day)
    if action == "custom" and not (policy and policy.enabled):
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
    if policy and policy.enabled:
        _refresh_locked(policy, rental_today())
    db.session.commit()


def reopen_rental_dates(track_id, dates):
    lock_rental_track(track_id)
    today = rental_today()
    overrides = _locked_closures(track_id, [day for day in dates if day >= today])
    _reopen_closures(overrides)
    policy = _policy(track_id)
    if overrides and policy and policy.enabled:
        _refresh_locked(policy, today)
    db.session.commit()
    return len(overrides)


def rental_day_is_unavailable(slot, booking=None):
    if slot.cleared_at is not None and not slot.is_active:
        return True
    override = _day_override(slot.track_id, slot.slot_date)
    if override and override.blocked:
        return True
    policy = _policy(slot.track_id)
    if not slot.automatic and not (policy and policy.enabled):
        return False
    events = Event.query.filter_by(track_id=slot.track_id, event_date=slot.slot_date)
    if booking and booking.event_id:
        events = events.filter(Event.id != booking.event_id)
    if booking and not slot.automatic:
        # A manual checkout already in progress keeps its original time window.
        blocked = events.filter(_event_overlaps_window(slot.start_time, slot.end_time)).first() is not None
    else:
        blocked = any(_event_blocks_session(event, slot.start_time, slot.end_time) for event in events)
    if blocked:
        return True
    day_slots = [item for item in _day_slots(slot.track_id, slot.slot_date)
                 if item.start_time < slot.end_time and item.end_time > slot.start_time]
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
    days = {slot.slot_date for slot in slots}
    closed = set(db.session.query(PrivateRentalDateOverride.track_id, PrivateRentalDateOverride.date).filter(
        PrivateRentalDateOverride.track_id.in_(track_ids), PrivateRentalDateOverride.date.in_(days),
        PrivateRentalDateOverride.blocked.is_(True),
    ).all())
    events_by_day = {}
    for event in Event.query.filter(Event.track_id.in_(automatic_tracks), Event.event_date.in_(days)):
        events_by_day.setdefault((event.track_id, event.event_date), []).append(event)
    held_by_day = {}
    for booking in bookings.values():
        held = booking.slot
        held_by_day.setdefault((held.track_id, held.slot_date), []).append(held)
    visible = []
    for slot in slots:
        key = (slot.track_id, slot.slot_date)
        if slot.id in bookings:
            visible.append(slot)
        elif key in closed:
            continue
        elif slot.track_id not in automatic_tracks:
            visible.append(slot)
        elif (not any(_event_blocks_session(event, slot.start_time, slot.end_time)
                                             for event in events_by_day.get(key, ()))
              and not any(held.start_time < slot.end_time and held.end_time > slot.start_time
                          for held in held_by_day.get(key, ()))):
            visible.append(slot)
    return visible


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
