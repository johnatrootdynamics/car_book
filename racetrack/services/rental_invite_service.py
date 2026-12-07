from datetime import date, timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import selectinload

from ..models import Event, EventRegistration, PrivateRentalBooking, PrivateRentalInvitation, User, UserBlock, db
from .rental_service import RentalInviteError, confirmed_private_rental, rental_invite_open


def _blocked_between(user_id, counterpart_id):
    return db.session.query(UserBlock.id).filter(or_(
        and_(UserBlock.blocker_user_id == user_id, UserBlock.blocked_user_id == counterpart_id),
        and_(UserBlock.blocked_user_id == user_id, UserBlock.blocker_user_id == counterpart_id),
    )).exists()


def _registration_exists(event_id, user_id):
    return db.session.query(EventRegistration.id).filter(
        EventRegistration.event_id == event_id, EventRegistration.user_id == user_id,
    ).exists()


def _invitation_exists(event_id, user_id):
    return db.session.query(PrivateRentalInvitation.id).filter(
        PrivateRentalInvitation.event_id == event_id, PrivateRentalInvitation.recipient_id == user_id,
    ).exists()


def _visible_drivers(host_id):
    return User.query.filter(
        User.id != host_id, User.deleted_at.is_(None), User.community_suspended_at.is_(None),
        ~_blocked_between(host_id, User.id),
    )


def hosted_private_rental(event_id, host_id, *, for_update=False):
    query = Event.query.filter_by(id=event_id, event_type="private", private_owner_user_id=host_id)
    if for_update:
        query = query.populate_existing().with_for_update()
    event = query.first()
    return event if event and confirmed_private_rental(event) else None


def private_rental_guest_list(event):
    accepted = User.query.join(EventRegistration, EventRegistration.user_id == User.id).filter(
        EventRegistration.event_id == event.id, User.id != event.private_owner_user_id, User.deleted_at.is_(None),
    ).order_by(User.username, User.id).all()
    pending = _visible_drivers(event.private_owner_user_id).join(
        PrivateRentalInvitation, PrivateRentalInvitation.recipient_id == User.id,
    ).filter(
        PrivateRentalInvitation.event_id == event.id, ~_registration_exists(event.id, User.id),
    ).order_by(User.username, User.id).all()
    return accepted, pending


def find_private_rental_guests(event, raw_username):
    username = (raw_username or "").strip().lstrip("@").lower()[:80]
    if not username or event.private_owner.community_suspended_at or not rental_invite_open(event):
        return []
    return _visible_drivers(event.private_owner_user_id).filter(
        User.username.startswith(username, autoescape=True),
        ~_invitation_exists(event.id, User.id), ~_registration_exists(event.id, User.id),
    ).order_by(User.username, User.id).limit(12).all()


def send_private_rental_invitations(event_id, host_id, recipient_ids):
    if not isinstance(recipient_ids, list) or not 1 <= len(recipient_ids) <= 25 or any(
        type(recipient_id) is not int or recipient_id <= 0 for recipient_id in recipient_ids
    ):
        raise RentalInviteError("Select 1 to 25 drivers to invite.", "invalid_recipients", 400)
    event = hosted_private_rental(event_id, host_id, for_update=True)
    if not event:
        raise RentalInviteError("Private rental not found.", "rental_not_found", 404)
    if event.private_owner.community_suspended_at:
        raise RentalInviteError("Username invitations are unavailable for this account.", "invites_restricted", 403)
    if not rental_invite_open(event):
        raise RentalInviteError("This private day has ended.", "invite_expired", 410)

    requested = set(recipient_ids)
    eligible = {row.id for row in _visible_drivers(host_id).with_entities(User.id).filter(
        User.id.in_(requested),
    ).with_for_update(read=True).all()}
    if eligible != requested:
        raise RentalInviteError("One or more selected drivers can no longer be invited.", "invalid_recipients", 400)
    registered = {row.user_id for row in EventRegistration.query.with_entities(EventRegistration.user_id).filter_by(
        event_id=event.id,
    ).with_for_update().all()}
    already_invited = {row.recipient_id for row in PrivateRentalInvitation.query.with_entities(PrivateRentalInvitation.recipient_id).filter_by(
        event_id=event.id,
    ).with_for_update().all()}
    new_recipients = sorted(requested - registered - already_invited)
    if new_recipients and event.driver_capacity and len(registered) >= event.driver_capacity:
        raise RentalInviteError("This private day has reached its driver limit.", "rental_full", 409)
    db.session.add_all(PrivateRentalInvitation(event_id=event.id, recipient_id=recipient) for recipient in new_recipients)
    db.session.commit()
    return len(new_recipients)


def _received_invites_query(user_id):
    return Event.query.join(PrivateRentalInvitation, PrivateRentalInvitation.event_id == Event.id).join(
        PrivateRentalBooking, PrivateRentalBooking.event_id == Event.id,
    ).join(User, User.id == Event.private_owner_user_id).filter(
        PrivateRentalInvitation.recipient_id == user_id, Event.event_type == "private",
        PrivateRentalBooking.user_id == Event.private_owner_user_id,
        PrivateRentalBooking.status == "confirmed", PrivateRentalBooking.payment_status == "paid",
        User.deleted_at.is_(None), User.community_suspended_at.is_(None), ~_blocked_between(user_id, User.id),
    )


def received_private_rental_invites(user_id):
    events = _received_invites_query(user_id).options(selectinload(Event.track), selectinload(Event.private_owner)).filter(
        Event.event_date >= date.today() - timedelta(days=1), ~_registration_exists(Event.id, user_id),
    ).order_by(Event.event_date, Event.event_start_time, Event.id).all()
    return [event for event in events if rental_invite_open(event)]


def private_rental_for_invited_driver(event_id, user_id, *, for_update=False):
    query = _received_invites_query(user_id).filter(Event.id == event_id)
    if for_update:
        query = query.populate_existing().with_for_update()
    return query.first()
