"""Track-scoped checkout discounts and durable redemption reservations."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from hmac import new as hmac_digest
import re

from flask import current_app
from sqlalchemy.exc import IntegrityError

from ..models import Coupon, CouponUse, DriverTicketOrder, Event, PrivateRentalBooking, RfidTagOrder, SpectatorOrder, db
from .rental_calendar_service import rental_today

PRODUCTS = {
    "driver": "Driver tickets",
    "spectator": "Spectator tickets",
    "vendor": "Vendor tickets",
    "rental": "Private rentals",
    "rfid": "RFID tags",
}
TRACK_PRODUCTS = {key: label for key, label in PRODUCTS.items() if key != "rfid"}
ORDER_TYPES = {
    "driver": DriverTicketOrder, "spectator": SpectatorOrder,
    "rental": PrivateRentalBooking, "rfid": RfidTagOrder,
}
CHECKOUT_WINDOW = timedelta(minutes=35)


class CouponError(ValueError):
    pass


@dataclass(frozen=True)
class CouponLine:
    product: str
    unit_cents: int
    quantity: int = 1
    event_id: int | None = None


@dataclass(frozen=True)
class CouponQuote:
    units: tuple
    subtotal_cents: int
    total_cents: int
    coupon: Coupon | None
    customer_key: str

    @property
    def discount_cents(self):
        return self.subtotal_cents - self.total_cents

    def payload(self):
        return {
            "code": self.coupon.code if self.coupon else "",
            "subtotal_cents": self.subtotal_cents,
            "discount_cents": self.discount_cents,
            "total_cents": self.total_cents,
        }


def coupon_scope(track_id):
    return f"track:{track_id}" if track_id is not None else "enterprise"


def _code(value):
    if not isinstance(value, str):
        raise CouponError("Enter a valid coupon code.")
    return value.strip().upper()


def _number(value, label, maximum, *, optional=False):
    if optional and value in (None, ""):
        return None
    if type(value) not in (str, int) or not re.fullmatch(r"[0-9]{1,9}", str(value)):
        raise CouponError(f"{label} must be a whole number from 1 to {maximum:,}.")
    number = int(value)
    if not 1 <= number <= maximum:
        raise CouponError(f"{label} must be from 1 to {maximum:,}.")
    return number


def create_coupon(track_id, values):
    code = _code(values.get("code", ""))
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,39}", code):
        raise CouponError("Use 3–40 letters, numbers, dashes, or underscores for the code.")
    products = values.get("products")
    choices = TRACK_PRODUCTS if track_id is not None else {"rfid": PRODUCTS["rfid"]}
    if not isinstance(products, list) or not products or any(
        not isinstance(product, str) or product not in choices for product in products
    ):
        raise CouponError("Choose at least one product.")
    event_id = _number(values.get("event_id"), "Event", 999999999, optional=True)
    if event_id and (
        track_id is None or "rental" in products
        or not Event.query.filter_by(id=event_id, track_id=track_id, event_type="public").first()
    ):
        raise CouponError("Choose a public event at your track. Private rentals use the all-events option.")
    expires_on = values.get("expires_on")
    if expires_on:
        try:
            expires_on = date.fromisoformat(expires_on)
        except (ValueError, TypeError) as exc:
            raise CouponError("Enter an expiration date in YYYY-MM-DD format.") from exc
        if expires_on < rental_today():
            raise CouponError("The expiration date must be today or later.")
    coupon = Coupon(
        scope=coupon_scope(track_id), code=code,
        percent=_number(values.get("percent"), "Discount", 100),
        products=[product for product in choices if product in products],
        event_id=event_id, expires_on=expires_on or None,
        max_uses=_number(values.get("max_uses"), "Use limit", 1000000, optional=True),
        per_customer=_number(values.get("per_customer"), "Customer limit", 1000000, optional=True),
    )
    db.session.add(coupon)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise CouponError("That code already exists. Choose a new code.") from exc
    return coupon


def revoke_coupon(track_id, coupon_id):
    coupon = Coupon.query.filter_by(id=coupon_id, scope=coupon_scope(track_id)).with_for_update().first_or_404()
    coupon.revoked_at = coupon.revoked_at or datetime.utcnow()
    db.session.commit()


def _coupon_use(kind, order_id):
    return CouponUse.query.filter_by(order_kind=kind, order_id=order_id).populate_existing().with_for_update().first()


def reserve_coupon(quote, kind, order):
    if quote.coupon:
        db.session.add(CouponUse(
            coupon_id=quote.coupon.id, order_kind=kind, order_id=order.id,
            customer_key=quote.customer_key, discount_cents=quote.discount_cents,
        ))


def use_coupon(kind, order):
    use = _coupon_use(kind, order.id)
    if use and not use.used_at:
        use.used_at = datetime.utcnow()


def release_coupon(kind, order):
    use = _coupon_use(kind, order.id)
    if use and not use.used_at:
        use.released_at = use.released_at or datetime.utcnow()


def guard_coupon_capture(kind, order):
    use = _coupon_use(kind, order.id)
    if use and use.released_at and not use.used_at:
        raise CouponError("This coupon reservation ended. Start a new checkout.")


def _checkout_credentials(kind, order):
    from ..user_routes import _enterprise_payment_credentials, _payment_credentials

    if kind == "rfid":
        return _enterprise_payment_credentials(order.payment_method, mode=order.payment_mode)
    if kind == "spectator":
        track = order.items[0].event.track
    else:
        track = order.slot.track if kind == "rental" else order.event.track
    return _payment_credentials(track, order.payment_method, mode=order.payment_mode)


def _release_if_unpaid(use, order, *, replace=False):
    """Release only when the old provider session can no longer collect payment."""
    from .payment_service import get_paypal_order
    from ..user_routes import stripe

    if not order or not order.provider_session_id:
        use.released_at = datetime.utcnow()
        return True
    try:
        credentials = _checkout_credentials(use.order_kind, order)
        if order.payment_method == "paypal":
            # Every app and web capture checks this reservation under the same row lock.
            status = get_paypal_order(credentials, order.provider_session_id).get("status")
            can_release = status in {"CREATED", "SAVED", "PAYER_ACTION_REQUIRED", "VOIDED"}
        elif order.payment_method == "stripe" and stripe:
            stripe_session = stripe.checkout.Session.retrieve(
                order.provider_session_id, api_key=credentials["secret_key"]
            )
            if replace and stripe_session.status == "open":
                stripe_session = stripe.checkout.Session.expire(
                    order.provider_session_id, api_key=credentials["secret_key"]
                )
            can_release = stripe_session.status == "expired"
        else:
            can_release = False
    except Exception:
        current_app.logger.warning("Could not check payment for coupon reservation %s", use.id)
        return False
    if can_release:
        use.released_at = datetime.utcnow()
    return can_release


def cancel_coupon_checkout(kind, order):
    use = _coupon_use(kind, order.id)
    if use and not use.used_at and not use.released_at and not _release_if_unpaid(use, order, replace=True):
        raise CouponError("A discounted payment is still in progress. Finish that checkout or wait for it to expire.")


def retry_coupon_checkout(kind, order):
    use = _coupon_use(kind, order.id)
    if not use:
        return None
    if not use.released_at and use.checkout_url and order.payment_status == "pending":
        if use.created_at >= datetime.utcnow() - CHECKOUT_WINDOW or not _release_if_unpaid(use, order):
            return use.checkout_url
        db.session.commit()
    if use.released_at or order.provider_session_id:
        raise CouponError("This coupon is tied to its original checkout. Return to the cart to start over.")


def save_coupon_checkout_url(kind, order, url):
    use = _coupon_use(kind, order.id)
    if use:
        use.checkout_url = url


def coupon_quote(track_id, lines, code="", email="", *, reserve=False):
    units = tuple(line.unit_cents for line in lines)
    subtotal = sum(unit * line.quantity for unit, line in zip(units, lines))
    code = _code(code)
    customer_key = hmac_digest(
        str(current_app.secret_key).encode(), email.strip().casefold().encode(), sha256,
    ).hexdigest() if email else ""
    if not code:
        return CouponQuote(units, subtotal, subtotal, None, customer_key)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,39}", code):
        raise CouponError("That coupon is unavailable.")

    coupon = (Coupon.query.filter_by(scope=coupon_scope(track_id), code=code)
              .populate_existing().with_for_update().first())
    if not coupon or coupon.revoked_at or (coupon.expires_on and coupon.expires_on < rental_today()):
        raise CouponError("That coupon is unavailable.")

    uses = (CouponUse.query.filter_by(coupon_id=coupon.id, released_at=None)
            .populate_existing().with_for_update().all())
    if coupon.max_uses or (coupon.per_customer and customer_key):
        cutoff = datetime.utcnow() - CHECKOUT_WINDOW
        for use in uses:
            if not use.used_at and use.created_at < cutoff:
                _release_if_unpaid(use, db.session.get(ORDER_TYPES[use.order_kind], use.order_id))
        active = [use for use in uses if not use.released_at]
        if coupon.max_uses and len(active) >= coupon.max_uses:
            raise CouponError("This coupon has reached its use limit.")
        if coupon.per_customer and customer_key and sum(
            use.customer_key == customer_key for use in active
        ) >= coupon.per_customer:
            raise CouponError("You have reached the limit for this coupon.")
    if reserve and coupon.per_customer and not customer_key:
        raise CouponError("Enter your checkout email to use this coupon.")

    discounts = tuple(
        (line.unit_cents * coupon.percent + 50) // 100
        if line.product in coupon.products and (coupon.event_id is None or coupon.event_id == line.event_id)
        else 0
        for line in lines
    )
    total = subtotal - sum(discount * line.quantity for discount, line in zip(discounts, lines))
    if total == subtotal:
        raise CouponError("That coupon does not apply to the products in this cart.")
    return CouponQuote(tuple(unit - discount for unit, discount in zip(units, discounts)),
                       subtotal, total, coupon, customer_key)


def coupon_dashboard(track_id):
    coupons = Coupon.query.filter_by(scope=coupon_scope(track_id)).order_by(Coupon.id.desc()).all()
    uses_by_coupon = {coupon.id: [] for coupon in coupons}
    if coupons:
        for use in CouponUse.query.filter(CouponUse.coupon_id.in_(uses_by_coupon)).order_by(CouponUse.id.desc()):
            uses_by_coupon[use.coupon_id].append(use)
    events = []
    if track_id is not None:
        events = (Event.query.filter_by(track_id=track_id, event_type="public")
                  .order_by(Event.event_date.desc(), Event.id.desc()).all())
    event_names = {event.id: event.event_name for event in events}
    today = rental_today()
    result = []
    for coupon in coupons:
        uses = uses_by_coupon[coupon.id]
        completed = [use for use in uses if use.used_at]
        reserved = sum(not use.used_at and not use.released_at for use in uses)
        if coupon.revoked_at:
            status = "Revoked"
        elif coupon.expires_on and coupon.expires_on < today:
            status = "Expired"
        elif coupon.max_uses and len(completed) >= coupon.max_uses:
            status = "Used up"
        else:
            status = "Active"
        result.append({
            "id": coupon.id, "code": coupon.code, "percent": coupon.percent,
            "products": [PRODUCTS[product] for product in coupon.products],
            "event": event_names.get(coupon.event_id, "Removed event") if coupon.event_id else None,
            "expires_on": coupon.expires_on.isoformat() if coupon.expires_on else None,
            "max_uses": coupon.max_uses, "per_customer": coupon.per_customer,
            "status": status, "used": len(completed), "reserved": reserved,
            "discount_cents": sum(use.discount_cents for use in completed),
        })
    return {
        "coupons": result,
        "products": TRACK_PRODUCTS if track_id is not None else {"rfid": PRODUCTS["rfid"]},
        "events": [{"id": event.id, "name": event.event_name, "date": event.event_date.isoformat()}
                   for event in events if event.event_date >= today],
    }


def checkout_discount(track_id, lines, values, email):
    quote = coupon_quote(track_id, lines, values.get("coupon_code", ""), email, reserve=True)
    expected = values.get("coupon_total_cents")
    if quote.coupon and expected not in (None, "") and str(expected) != str(quote.total_cents):
        raise CouponError("The discounted total changed. Apply the coupon again to review your total.")
    return quote
