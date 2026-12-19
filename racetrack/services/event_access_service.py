from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from ..models import DriverTicketOrder, Event, EventRegistration, Inspection, PrivateRentalBooking, SpectatorOrder, SpectatorOrderItem
from .payment_service import effective_payment_status


@dataclass
class EventTicket:
    kind: str
    name: str
    code: str
    checked_in_at: datetime | None


@dataclass
class EventAccess:
    driver: bool = False
    spectators: int = 0
    private_role: str | None = None
    tickets: list[EventTicket] = field(default_factory=list)

    @property
    def label(self):
        if self.private_role == "host":
            return "Private day booked"
        if self.private_role == "guest":
            return "Guest spot confirmed"
        if self.driver and self.spectators:
            return "Driver + spectator tickets"
        if self.driver:
            return "Driver ticket purchased"
        if self.spectators:
            return "Spectator ticket purchased" if self.spectators == 1 else "Spectator tickets purchased"
        return "No tickets yet"


def registration_inspection_status(registration):
    inspection = Inspection.query.filter_by(event_registration_id=registration.id).first()
    if inspection is None:
        return "not_started"
    return "passed" if inspection.passed else "needs_attention"


def driver_event_checklist(registration, waiver_status):
    return {
        "waiver": waiver_status,
        "checked_in": registration.checked_in_at is not None,
        "inspection": registration_inspection_status(registration),
    }


def event_access_for_driver(user_id, *, event_id=None, from_date=None):
    """Return confirmed admission by event and the codes belonging to this driver."""
    events = Event.query
    if event_id is not None:
        events = events.filter(Event.id == event_id)
    if from_date is not None:
        events = events.filter(Event.event_date >= from_date)
    event_ids = events.with_entities(Event.id)
    access = {}
    registrations = {
        row.event_id: row for row in EventRegistration.query.filter(
            EventRegistration.user_id == user_id, EventRegistration.event_id.in_(event_ids),
        )
    }
    driver_orders = DriverTicketOrder.query.filter(
        DriverTicketOrder.user_id == user_id, DriverTicketOrder.payment_status == "paid",
        DriverTicketOrder.event_id.in_(event_ids),
    )
    for order in driver_orders:
        if order.event_id in access or effective_payment_status(order) != "paid":
            continue
        entry = access[order.event_id] = EventAccess(driver=True)
        registration = registrations.get(order.event_id)
        if registration and registration.checkin_code:
            entry.tickets.append(EventTicket("driver", "Driver admission", registration.checkin_code, registration.checked_in_at))

    bookings = PrivateRentalBooking.query.join(Event).filter(
        PrivateRentalBooking.event_id.in_(event_ids), Event.event_type == "private",
        PrivateRentalBooking.user_id == Event.private_owner_user_id,
        PrivateRentalBooking.status == "confirmed", PrivateRentalBooking.payment_status == "paid",
        or_(PrivateRentalBooking.user_id == user_id, PrivateRentalBooking.event_id.in_(list(registrations))),
    )
    for booking in bookings:
        entry = access[booking.event_id] = EventAccess(private_role="host" if booking.user_id == user_id else "guest")
        registration = registrations.get(booking.event_id)
        if registration and registration.checkin_code:
            entry.tickets.append(EventTicket("driver", "Private day entry", registration.checkin_code, registration.checked_in_at))

    spectator_items = SpectatorOrderItem.query.join(SpectatorOrder).options(
        selectinload(SpectatorOrderItem.order),
    ).filter(
        SpectatorOrder.user_id == user_id, SpectatorOrder.payment_status == "paid",
        SpectatorOrderItem.event_id.in_(event_ids),
    ).order_by(SpectatorOrder.created_at.desc(), SpectatorOrderItem.id)
    for item in spectator_items:
        if effective_payment_status(item.order) != "paid":
            continue
        entry = access.setdefault(item.event_id, EventAccess())
        entry.spectators += item.quantity
        if item.qr_code:
            entry.tickets.append(EventTicket(item.ticket_category, item.ticket_type_name, item.qr_code, item.checked_in_at))
    return access
