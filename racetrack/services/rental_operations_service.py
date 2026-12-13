from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
from uuid import uuid4

import requests
import stripe
from flask import current_app

from ..models import PrivateRentalRefund, db
from .email_service import send_email
from .payment_service import ONLINE_PAYMENT_PROVIDERS, PayPalError, _paypal_api_base, _paypal_headers
from .rental_calendar_service import office_rental_booking
from .rental_service import RentalInviteError


def rental_refund_payload(booking):
    refund = booking.refund
    if not refund:
        return None
    return {
        "status": refund.status, "amount_cents": refund.amount_cents,
        "requested_by": refund.requested_by, "provider_refund_id": refund.provider_refund_id,
    }


def can_refund_rental(booking):
    return (
        booking.payment_status == "paid" and booking.amount_cents > 0
        and booking.payment_method in ONLINE_PAYMENT_PROVIDERS
        and booking.payment_mode in {"live", "test"} and bool(booking.provider_transaction_id)
    )


def _provider_refund(provider, transaction_id, amount_cents, credentials, key, provider_refund_id):
    if provider == "stripe":
        secret = credentials["secret_key"]
        if provider_refund_id:
            refund = stripe.Refund.retrieve(provider_refund_id, api_key=secret)
        else:
            target = "payment_intent" if transaction_id.startswith("pi_") else "charge"
            refund = stripe.Refund.create(
                **{target: transaction_id}, amount=amount_cents, api_key=secret, idempotency_key=key,
            )
        return refund["id"], refund["status"], refund["amount"], refund["currency"]

    base = _paypal_api_base(credentials["mode"])
    if provider_refund_id:
        response = requests.get(
            f"{base}/v2/payments/refunds/{quote(provider_refund_id, safe='')}",
            headers=_paypal_headers(credentials), timeout=20,
        )
    else:
        headers = _paypal_headers(credentials, request_id=key)
        headers["Prefer"] = "return=representation"
        response = requests.post(
            f"{base}/v2/payments/captures/{quote(transaction_id, safe='')}/refund",
            headers=headers, json={"amount": {"value": f"{Decimal(amount_cents) / 100:.2f}", "currency_code": "USD"}},
            timeout=20,
        )
    response.raise_for_status()
    refund = response.json()
    amount = refund.get("amount") or {}
    cents = Decimal(str(amount.get("value"))) * 100
    return refund["id"], refund["status"].lower(), cents, amount.get("currency_code", "")


def refund_private_day(track_id, booking_id, actor):
    from ..user_routes import _payment_credentials

    booking = office_rental_booking(track_id, booking_id, for_update=True)
    if not can_refund_rental(booking):
        raise RentalInviteError(
            "This booking has no verified Stripe or PayPal payment to refund here.", "refund_unavailable", 409,
        )
    now = datetime.utcnow()
    refund = booking.refund
    if refund and (refund.status in {"succeeded", "failed"} or (
        refund.status == "processing" and now - refund.attempted_at < timedelta(seconds=90)
    )):
        return refund
    if refund and not refund.provider_refund_id and now - refund.created_at >= timedelta(hours=6):
        raise RentalInviteError(
            "Check the original payment in the provider dashboard before proceeding.", "refund_needs_review", 409,
        )

    provider = booking.payment_method
    transaction_id = booking.provider_transaction_id
    credentials = _payment_credentials(booking.slot.track, provider, mode=booking.payment_mode)
    if not credentials["secret_key"] or (provider == "paypal" and not credentials["public_key"]):
        raise RentalInviteError("The original payment account needs credentials.", "refund_credentials_missing", 409)
    if provider == "stripe" and (
        not transaction_id.startswith(("pi_", "ch_"))
        or (booking.payment_mode == "test" and not credentials["secret_key"].startswith(("sk_test_", "rk_test_")))
        or (booking.payment_mode == "live" and not credentials["secret_key"].startswith(("sk_live_", "rk_live_")))
    ):
        raise RentalInviteError("Check the original Stripe payment and account mode.", "refund_payment_mismatch", 409)
    if not refund:
        refund = PrivateRentalRefund(
            booking_id=booking.id, amount_cents=booking.amount_cents, request_key=str(uuid4()),
            requested_by=actor,
        )
        db.session.add(refund)
    refund.status = "processing"
    refund.attempted_at = now
    key, amount, provider_id = refund.request_key, refund.amount_cents, refund.provider_refund_id
    db.session.commit()

    state = "unverified"
    try:
        response_id, result, response_amount, currency = _provider_refund(
            provider, transaction_id, amount, credentials, key, provider_id,
        )
        provider_id = response_id
        if result in {"failed", "cancelled", "canceled"}:
            state = "failed"
        elif provider_id and response_amount == amount and currency.lower() == "usd":
            if result in {"completed", "succeeded"}:
                state = "succeeded"
            elif result in {"pending", "requires_action"}:
                state = "pending"
    except (requests.RequestException, PayPalError, stripe.StripeError, InvalidOperation, KeyError, ValueError, TypeError, AttributeError) as error:
        current_app.logger.warning("Refund status unavailable for booking %s (%s)", booking_id, type(error).__name__)

    booking = office_rental_booking(track_id, booking_id, for_update=True)
    refund = booking.refund
    if refund.status == "succeeded":
        return refund
    refund.provider_refund_id = provider_id or refund.provider_refund_id
    refund.status = state
    db.session.commit()
    if state == "succeeded":
        _notify(
            [booking.buyer.email], f"Private day refund at {booking.slot.track.name}",
            f"Your refund of ${Decimal(amount) / 100:,.2f} was issued to your original {provider.title()} payment.",
        )
    return refund


def notify_private_day_move(booking, previous, recipients):
    if recipients:
        event = booking.event
        _notify(
            recipients, f"New date for {event.event_name}",
            f"Your private day at {booking.slot.track.name} moved from {previous:%B %d, %Y} "
            f"to {event.event_date:%B %d, %Y}. See your Track Ops tickets for the updated date.",
        )


def _notify(recipients, subject, body):
    for email in recipients:
        try:
            send_email(email, subject, body)
        except Exception:
            current_app.logger.exception("Could not send private rental update")
