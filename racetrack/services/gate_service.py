from dataclasses import dataclass
from datetime import date

from sqlalchemy import or_

from ..models import Car, DriverTicketOrder, Event, EventRegistration, SpectatorOrder, SpectatorOrderItem, User, VendorAccount
from .payment_service import payment_is_confirmed
from .rental_service import confirmed_private_rental
from .ticket_service import normalize_ticket_code


class GateError(ValueError):
    def __init__(self, message, code, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def gate_events(track_id, today):
    return Event.query.filter_by(track_id=track_id, event_date=today).order_by(Event.event_start_time, Event.id)


def gate_event(track_id, raw_id, today, *, history=False):
    if raw_id in (None, "") and history:
        return None
    if raw_id in (None, ""):
        raise GateError("Select one of today's events to check tickets.", "select_event")
    if not str(raw_id).isascii() or not str(raw_id).isdigit() or len(str(raw_id)) > 10:
        raise GateError("Select a valid event.", "invalid_event")
    event = Event.query.filter_by(track_id=track_id, id=int(raw_id)).first()
    if not event:
        raise GateError("That event was not found at your track.", "event_not_found", 404)
    if history and event.event_date >= today:
        raise GateError("Ticket history is available for past events.", "event_not_historical", 409)
    if not history and event.event_date != today:
        raise GateError("Check-in is only available for today's events.", "event_not_today", 409)
    return event


def gate_history_date(value, today):
    if not value:
        return None
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise GateError("Choose a valid date for ticket history.", "invalid_date") from None
    if day >= today:
        raise GateError("Choose a date before today for ticket history.", "invalid_date")
    return day


def driver_gate_order(registration):
    return DriverTicketOrder.query.filter_by(event_id=registration.event_id, user_id=registration.user_id).order_by(
        DriverTicketOrder.created_at.desc(), DriverTicketOrder.id.desc(),
    ).first()


def driver_gate_state(registration, order):
    paid = confirmed_private_rental(registration.event) or (order and payment_is_confirmed(
        order.payment_status, order.payment_method, order.amount_cents, order.provider_transaction_id,
    ))
    return "unpaid" if not paid else ("used" if registration.checked_in_at else "valid")


def spectator_gate_state(item):
    order = item.order
    paid = payment_is_confirmed(order.payment_status, order.payment_method, order.total_cents, order.provider_transaction_id)
    return "unpaid" if not paid else ("used" if item.checked_in_at else "valid")


@dataclass
class GateTicket:
    code: str
    event: Event
    kind: str
    ticket_type: str
    name: str
    state: str
    record: EventRegistration | SpectatorOrderItem
    order: DriverTicketOrder | SpectatorOrder | None


def driver_gate_ticket(registration):
    order = driver_gate_order(registration)
    user = registration.user
    return GateTicket(registration.checkin_code, registration.event, "driver", "Driver admission",
                      f"{user.first_name} {user.last_name}".strip(), driver_gate_state(registration, order), registration, order)


def spectator_gate_ticket(item):
    order = item.order
    if item.ticket_category == "vendor":
        name = order.vendor.business_name if order.vendor else (order.vendor_business_name or "Vendor")
    else:
        name = order.guest_full_name or (f"{order.buyer.first_name} {order.buyer.last_name}".strip() if order.buyer else "Guest")
    return GateTicket(item.qr_code, item.event, item.ticket_category, item.ticket_type_name,
                      name, spectator_gate_state(item), item, order)


def gate_ticket_lookup(track_id, lookup, *, event=None, before=None, day=None):
    """Find tickets in one active event, or in past events for read-only history."""
    if event is None and before is None:
        raise GateError("Select an event to look up tickets.", "select_event")
    filters = [Event.track_id == track_id]
    if event:
        filters.append(Event.id == event.id)
    if before:
        filters.append(Event.event_date < before)
    if day:
        filters.append(Event.event_date == day)
    drivers = EventRegistration.query.join(Event).filter(*filters)
    spectators = SpectatorOrderItem.query.join(Event).filter(*filters)
    code = normalize_ticket_code(lookup)
    if code:
        item = spectators.filter(SpectatorOrderItem.qr_code == code).first()
        if item:
            return [spectator_gate_ticket(item)], True
        registration = drivers.filter(EventRegistration.checkin_code == code).first()
        if registration:
            return [driver_gate_ticket(registration)], True
        if not before:
            registration = (drivers.join(User, User.id == EventRegistration.user_id)
                            .join(Car, Car.id == EventRegistration.car_id)
                            .filter(or_(User.static_qr_code == code, Car.static_qr_code == code)).first())
            if registration:
                return [driver_gate_ticket(registration)], True
    looks_like_code = lookup.lower().startswith(("http://", "https://")) or code.startswith(("TKT-", "DRT-", "DRV-", "CAR-"))
    if code and not before and (looks_like_code or ("-" in code and len(lookup.split()) == 1)):
        if (
            SpectatorOrderItem.query.join(Event).filter(Event.track_id == track_id, SpectatorOrderItem.qr_code == code).first()
            or EventRegistration.query.join(Event).filter(Event.track_id == track_id, EventRegistration.checkin_code == code).first()
        ):
            raise GateError("Wrong event. This ticket belongs to another event.", "wrong_event", 409)
    if looks_like_code:
        raise GateError("No ticket matches that code here.", "ticket_not_found", 404)

    drivers = drivers.join(User, User.id == EventRegistration.user_id)
    spectators = (spectators.join(SpectatorOrder).outerjoin(User, User.id == SpectatorOrder.user_id)
                  .outerjoin(VendorAccount, VendorAccount.id == SpectatorOrder.vendor_id)
                  .filter(SpectatorOrderItem.qr_code.isnot(None)))
    for term in lookup.split()[:5]:
        like = f"%{term}%"
        drivers = drivers.filter(or_(User.first_name.ilike(like), User.last_name.ilike(like), User.email.ilike(like), User.username.ilike(like)))
        spectators = spectators.filter(or_(
            SpectatorOrder.guest_full_name.ilike(like), SpectatorOrder.guest_email.ilike(like), SpectatorOrder.vendor_business_name.ilike(like),
            User.first_name.ilike(like), User.last_name.ilike(like), User.email.ilike(like), User.username.ilike(like),
            VendorAccount.business_name.ilike(like),
        ))
    driver_rows = drivers.order_by(Event.event_date.desc(), EventRegistration.id.desc()).limit(30).all()
    spectator_rows = spectators.order_by(Event.event_date.desc(), SpectatorOrderItem.id.desc()).limit(30).all()
    tickets = [driver_gate_ticket(row) for row in driver_rows] + [spectator_gate_ticket(row) for row in spectator_rows]
    tickets.sort(key=lambda ticket: (-ticket.event.event_date.toordinal(), ticket.name.casefold(), ticket.code))
    return tickets[:30], False
