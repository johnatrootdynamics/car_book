import secrets
import os
import json
import hashlib
from io import BytesIO
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, Response, abort, current_app, flash, jsonify, make_response, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from werkzeug.utils import secure_filename
from werkzeug.security import check_password_hash

from .forms import CarForm, DriverCheckoutForm, EventSignupForm, SocialCommentForm, SpectatorCheckoutForm
from .models import (
    Car,
    Event,
    EventClassSlot,
    EventLineupLane,
    DriverTicketOrder,
    DriverWaiver,
    DriverConnection,
    EnterprisePaymentMethod,
    EventRegistration,
    Inspection,
    PrivateRentalBooking,
    PrivateRentalSlot,
    RfidTag,
    RfidTagCartItem,
    RfidTagOrder,
    RfidTagOrderItem,
    RfidTagSettings,
    SocialComment,
    SocialPost,
    SpectatorCart,
    SpectatorCartItem,
    SpectatorOrder,
    SpectatorOrderItem,
    SpectatorTicketOrder,
    SpectatorTicketType,
    Track,
    TrackDriverClass,
    TrackDriverClassOption,
    TrackPaymentMethod,
    TrackSubscription,
    TrackRun,
    TrackRunParticipant,
    TrackRunVote,
    TrackWaiverTemplate,
    User,
    UserBlock,
    VendorAccount,
    db,
)
from .services.storage_service import upload_public_image
from .services.community_moderation import community_text_error
from .services.email_service import send_driver_purchase_receipt, send_private_rental_confirmation, send_spectator_order_receipt
from .services.capacity_service import (
    driver_already_has_ticket,
    driver_order_fits_capacity,
    spectator_order_fits_capacity,
    ticket_availability,
)
from .services.coupon_service import (
    CouponError, CouponLine, cancel_coupon_checkout, checkout_discount, coupon_quote,
    guard_coupon_capture, release_coupon, reserve_coupon, retry_coupon_checkout,
    save_coupon_checkout_url, use_coupon,
)
from .services.payment_service import (
    PayPalError,
    capture_paypal_order,
    create_paypal_order,
    create_driver_stripe_checkout_session,
    create_private_rental_stripe_checkout_session,
    create_rfid_stripe_checkout_session,
    create_stripe_checkout_session,
    mark_driver_ticket_paid,
    mark_private_rental_paid,
    mark_order_paid,
    payment_is_confirmed,
    paypal_capture_details,
    verify_paypal_webhook_signature,
)
from .services.rental_service import (
    RentalInviteError,
    active_bookings_by_slot,
    booking_is_active,
    create_rental_hold,
    lock_rental_booking,
    private_rental_event_for_invite,
    private_rental_invite_url,
    rental_invite_open,
    confirmed_private_rental,
    rental_month_context,
)
from .services.rental_invite_service import (
    find_private_rental_guests,
    hosted_private_rental,
    mark_private_invite_read,
    private_invite_notifications,
    private_rental_attendee,
    update_private_day_details,
    private_rental_for_invited_driver,
    private_rental_guest_list,
    received_private_rental_invites,
    send_private_rental_invitations,
    unread_private_invites,
)
from .services.rental_calendar_service import (
    customer_rental_slots, lock_rental_track, refresh_rental_calendar, rental_day_is_unavailable, rental_today,
)
from .services.event_access_service import event_access_for_driver
from .services.wallet_service import wallet_links_for_ticket
from .services.run_service import expire_stale_track_states, visible_community_run_posts
from .services.track_time import format_track_time
from .services.ticket_service import (
    code_qr_png,
    ensure_order_ticket_codes,
    generate_driver_ticket_code,
    generate_ticket_code,
    ticket_verification_url,
)
from .services.waiver_service import (
    VOIDED_WAIVER, assign_event_waiver, event_waiver_status, required_waiver_template_for_event,
)

try:
    import stripe
except Exception:  # pragma: no cover
    stripe = None


user_bp = Blueprint("user", __name__, url_prefix="/user")
user_bp.add_app_template_filter(format_track_time, "track_time")


@user_bp.route("/tickets/<code>/wallet/apple")
def apple_wallet_ticket(code):
    from .services.wallet_service import build_apple_pass, resolve_wallet_ticket

    ticket = resolve_wallet_ticket(code)
    if not ticket:
        abort(404)
    try:
        pass_data = build_apple_pass(ticket)
    except Exception:
        current_app.logger.exception("Could not build Apple Wallet pass for ticket %s", code)
        return "Apple Wallet is temporarily unavailable for this ticket.", 503
    filename = f"{ticket['event'].event_name}-ticket.pkpass"
    safe_name = secure_filename(filename) or "trackops-ticket.pkpass"
    return send_file(
        BytesIO(pass_data),
        mimetype="application/vnd.apple.pkpass",
        as_attachment=True,
        download_name=safe_name,
        max_age=0,
    )


@user_bp.route("/tickets/<code>/wallet/google")
def google_wallet_ticket(code):
    from .services.wallet_service import build_google_wallet_url, resolve_wallet_ticket

    ticket = resolve_wallet_ticket(code)
    if not ticket:
        abort(404)
    try:
        return redirect(build_google_wallet_url(ticket))
    except Exception:
        current_app.logger.exception("Could not build Google Wallet pass for ticket %s", code)
        return "Google Wallet is temporarily unavailable for this ticket.", 503


@user_bp.route("/rfid-tags", methods=["GET", "POST"])
@login_required
def rfid_tags():
    guard = require_user()
    if guard:
        return guard
    cars = Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
    if request.method == "POST":
        serial = (request.form.get("serial") or "").strip().upper()
        code = (request.form.get("activation_code") or "").strip().upper()
        try:
            car_id = int(request.form.get("car_id") or 0)
        except ValueError:
            car_id = 0
        car = Car.query.filter_by(id=car_id, user_id=current_user.id).first()
        tag = RfidTag.query.filter_by(public_serial=serial).first()
        if not car:
            flash("Choose one of your cars.", "error")
        elif not tag or tag.status != "inventory" or not check_password_hash(tag.activation_code_hash, code):
            flash("That tag serial or activation code is invalid.", "error")
        else:
            tag.car_id = car.id
            tag.activated_by_user_id = current_user.id
            tag.activated_at = datetime.utcnow()
            tag.status = "active"
            db.session.commit()
            flash("RFID tag activated and assigned to your car.", "success")
            return redirect(url_for("user.rfid_tags"))
    tags = RfidTag.query.filter_by(activated_by_user_id=current_user.id, status="active").order_by(RfidTag.activated_at.desc()).all()
    settings = RfidTagSettings.query.get(1)
    if not settings:
        settings = RfidTagSettings(id=1, price_cents=0)
        db.session.add(settings)
        db.session.commit()
    ordered_car_ids = {
        item.car_id for item in RfidTagOrderItem.query.join(RfidTagOrder).filter(
            RfidTagOrder.user_id == current_user.id,
            RfidTagOrder.fulfillment_status != "cancelled",
            ~RfidTagOrderItem.tag.has(status="removed"),
        ).all()
    }
    return render_template("user/rfid_tags.html", cars=cars, tags=tags, settings=settings,
                           ordered_car_ids=ordered_car_ids, money=_money)


@user_bp.post("/rfid-tags/<int:tag_id>/remove")
@login_required
def rfid_tag_remove(tag_id):
    guard = require_user()
    if guard:
        return guard
    tag = RfidTag.query.filter_by(
        id=tag_id, activated_by_user_id=current_user.id, status="active"
    ).with_for_update().first_or_404()
    # Keep the inventory and order record without making the old one-time code usable again.
    tag.status = "removed"
    tag.car_id = None
    tag.activated_by_user_id = None
    db.session.commit()
    flash(f"RFID tag {tag.public_serial} was removed from your account.", "success")
    return redirect(url_for("user.rfid_tags", _anchor="activated-tags"))


@user_bp.route("/rfid-tags/cart/add/<int:car_id>", methods=["POST"])
@login_required
def rfid_tag_cart_add(car_id):
    guard = require_user()
    if guard:
        return guard
    car = Car.query.filter_by(id=car_id, user_id=current_user.id).first_or_404()
    if RfidTag.query.filter_by(car_id=car.id, status="active").first():
        flash("That car already has an active RFID tag.", "error")
        return redirect(url_for("user.rfid_tags"))
    existing_order = RfidTagOrderItem.query.join(RfidTagOrder).filter(
        RfidTagOrderItem.car_id == car.id,
        RfidTagOrder.user_id == current_user.id,
        RfidTagOrder.fulfillment_status != "cancelled",
        ~RfidTagOrderItem.tag.has(status="removed"),
    ).first()
    if existing_order:
        flash("A tag has already been ordered for that car.", "error")
        return redirect(url_for("user.rfid_tags"))
    cart = _get_or_create_spectator_cart()
    if not RfidTagCartItem.query.filter_by(cart_id=cart.id, car_id=car.id).first():
        db.session.add(RfidTagCartItem(cart_id=cart.id, car_id=car.id))
        db.session.commit()
    flash("RFID tag added to your cart.", "success")
    return redirect(url_for("user.spectator_cart"))


@user_bp.route("/rfid-tags/cart/remove/<int:item_id>", methods=["POST"])
@login_required
def rfid_tag_cart_remove(item_id):
    guard = require_user()
    if guard:
        return guard
    cart = _get_or_create_spectator_cart()
    item = RfidTagCartItem.query.filter_by(id=item_id, cart_id=cart.id).first_or_404()
    db.session.delete(item)
    db.session.commit()
    flash("RFID tag removed from your cart.", "success")
    return redirect(url_for("user.spectator_cart"))


def _mark_rfid_tag_order_paid(order, transaction_id=None):
    if order.total_cents > 0 and order.payment_method in {"stripe", "paypal"} and not transaction_id:
        raise ValueError("Paid enterprise store orders require a provider transaction ID.")
    use_coupon("rfid", order)
    order.payment_status = "paid"
    order.provider_transaction_id = transaction_id
    order.paid_at = order.paid_at or datetime.utcnow()
    db.session.commit()


RFID_PAYMENT_PROVIDER_LABELS = {
    "stripe": "Credit or debit card (Stripe)",
    "paypal": "PayPal",
}


def _enterprise_payment_credentials(provider, mode=None):
    method = EnterprisePaymentMethod.query.filter_by(provider=provider).first()
    default_mode = (
        current_app.config.get("PAYPAL_MODE", "live")
        if provider == "paypal"
        else "live"
    )
    selected_mode = (mode or (method.mode if method else default_mode) or "live").lower()
    if selected_mode not in {"live", "test"}:
        selected_mode = "live"
    is_test = selected_mode == "test"
    public_key = getattr(method, "test_public_key" if is_test else "public_key", None)
    secret_key = getattr(method, "test_secret_key" if is_test else "secret_key", None)
    webhook_secret = getattr(method, "test_webhook_secret" if is_test else "webhook_secret", None)
    if not is_test:
        if provider == "stripe":
            secret_key = secret_key or current_app.config.get("STRIPE_SECRET_KEY")
            webhook_secret = webhook_secret or current_app.config.get("STRIPE_WEBHOOK_SECRET")
        elif provider == "paypal":
            public_key = public_key or current_app.config.get("PAYPAL_CLIENT_ID")
            secret_key = secret_key or current_app.config.get("PAYPAL_SECRET_KEY")
            webhook_secret = webhook_secret or current_app.config.get("PAYPAL_WEBHOOK_ID")
    return {
        "public_key": public_key,
        "secret_key": secret_key,
        "webhook_secret": webhook_secret,
        "mode": selected_mode,
    }


def _rfid_payment_choices():
    choices = []
    for provider, label in RFID_PAYMENT_PROVIDER_LABELS.items():
        method = EnterprisePaymentMethod.query.filter_by(provider=provider).first()
        credentials = _enterprise_payment_credentials(provider)
        if method is not None:
            enabled = method.is_enabled
        elif provider == "paypal":
            enabled = bool(credentials["public_key"] and credentials["secret_key"])
        else:
            enabled = bool(credentials["secret_key"])
        ready_for_checkout = bool(
            credentials["secret_key"]
            and credentials["webhook_secret"]
            and (provider != "paypal" or credentials["public_key"])
        )
        if enabled and ready_for_checkout:
            choices.append((provider, label))
    return choices


@user_bp.route("/rfid-tags/checkout", methods=["GET", "POST"])
@login_required
def rfid_tag_checkout():
    guard = require_user()
    if guard:
        return guard
    cart = _get_or_create_spectator_cart()
    items = RfidTagCartItem.query.filter_by(cart_id=cart.id).all()
    if not items:
        flash("There are no RFID tags in your cart.", "error")
        return redirect(url_for("user.rfid_tags"))
    settings = RfidTagSettings.query.get(1) or RfidTagSettings(price_cents=0)
    total_cents = max(0, settings.price_cents or 0) * len(items)
    payment_choices = _rfid_payment_choices()
    if request.method == "POST":
        try:
            quote = checkout_discount(
                None, [CouponLine("rfid", max(0, settings.price_cents or 0), len(items))],
                request.form, current_user.email,
            )
        except CouponError as exc:
            flash(str(exc), "error")
            return redirect(url_for("user.rfid_tag_checkout"))
        total_cents = quote.total_cents
        available_providers = {value for value, _label in payment_choices}
        payment_method = (request.form.get("payment_method") or "").lower()
        if total_cents > 0 and payment_method not in available_providers:
            flash("Choose an available enterprise store payment provider.", "error")
            return redirect(url_for("user.rfid_tag_checkout"))
        if payment_method not in RFID_PAYMENT_PROVIDER_LABELS:
            payment_method = payment_choices[0][0] if payment_choices else "stripe"
        credentials = _enterprise_payment_credentials(payment_method)
        order = RfidTagOrder(
            order_number=f"RFID-{datetime.utcnow():%Y%m%d}-{secrets.token_hex(3).upper()}",
            user_id=current_user.id,
            total_cents=total_cents,
            payment_method=payment_method,
            payment_mode=credentials["mode"],
            shipping_name=f"{current_user.first_name} {current_user.last_name}",
            shipping_street=current_user.street,
            shipping_city=current_user.city,
            shipping_state=current_user.state,
            shipping_postal_code=current_user.postal_code,
        )
        db.session.add(order)
        db.session.flush()
        reserve_coupon(quote, "rfid", order)
        for item in items:
            db.session.add(RfidTagOrderItem(order_id=order.id, car_id=item.car_id,
                                            unit_price_cents=quote.units[0]))
            db.session.delete(item)
        if total_cents <= 0:
            _mark_rfid_tag_order_paid(order)
            return redirect(url_for("user.rfid_tag_order", order_id=order.id))
        if payment_method == "paypal":
            if not credentials["public_key"] or not credentials["secret_key"]:
                db.session.rollback()
                flash("PayPal payments are not configured yet.", "error")
                return redirect(url_for("user.rfid_tag_checkout"))
            try:
                paypal_order, approve_url = create_paypal_order(
                    credentials, order.total_cents, "CarBook UHF RFID vehicle tags", f"rfid:{order.id}",
                    url_for("user.rfid_tag_paypal_return", order_id=order.id, _external=True),
                    url_for("user.rfid_tag_order", order_id=order.id, _external=True), f"rfid-create-{order.id}")
                order.provider_session_id = paypal_order["id"]
                if quote.coupon:
                    save_coupon_checkout_url("rfid", order, approve_url)
                db.session.commit()
                return redirect(approve_url)
            except PayPalError:
                current_app.logger.exception("RFID tag PayPal checkout creation failed")
                db.session.rollback()
                flash("PayPal could not start checkout. Please try again.", "error")
                return redirect(url_for("user.rfid_tag_checkout"))
        if not stripe or not credentials["secret_key"]:
            db.session.rollback()
            flash("Online tag payments are not configured yet.", "error")
            return redirect(url_for("user.rfid_tag_checkout"))
        try:
            checkout = create_rfid_stripe_checkout_session(
                stripe, order,
                success_url=url_for("user.rfid_tag_payment_return", order_id=order.id, _external=True) + "?session_id={CHECKOUT_SESSION_ID}",
                cancel_url=url_for("user.rfid_tag_order", order_id=order.id, _external=True),
                api_key=credentials["secret_key"],
            )
            order.provider_session_id = checkout.id
            if quote.coupon:
                save_coupon_checkout_url("rfid", order, checkout.url)
            db.session.commit()
            return redirect(checkout.url, code=303)
        except Exception:
            current_app.logger.exception("RFID tag checkout creation failed")
            db.session.rollback()
            flash("Stripe could not start checkout. Please try again.", "error")
            return redirect(url_for("user.rfid_tag_checkout"))
    return render_template(
        "user/rfid_tag_checkout.html",
        items=items,
        total_cents=total_cents,
        money=_money,
        payment_methods=payment_choices,
    )


@user_bp.route("/rfid-tags/order/<int:order_id>")
@login_required
def rfid_tag_order(order_id):
    order = RfidTagOrder.query.filter_by(id=order_id, user_id=current_user.id).first_or_404()
    return render_template(
        "user/rfid_tag_order.html",
        order=order,
        money=_money,
        payment_methods=_rfid_payment_choices(),
    )


@user_bp.route("/rfid-tags/order/<int:order_id>/pay", methods=["POST"])
@login_required
def rfid_tag_order_pay(order_id):
    order = RfidTagOrder.query.filter_by(id=order_id, user_id=current_user.id).first_or_404()
    if order.payment_status == "paid":
        return redirect(url_for("user.rfid_tag_order", order_id=order.id))
    try:
        resume_url = retry_coupon_checkout("rfid", order)
        if resume_url:
            return redirect(resume_url, code=303)
    except CouponError as exc:
        flash(str(exc), "error")
        return redirect(url_for("user.rfid_tag_order", order_id=order.id))
    payment_method = (request.form.get("payment_method") or order.payment_method or "stripe").lower()
    available_providers = {value for value, _label in _rfid_payment_choices()}
    if payment_method not in available_providers:
        flash("That enterprise store payment provider is not available.", "error")
        return redirect(url_for("user.rfid_tag_order", order_id=order.id))
    if payment_method == "paypal":
        credentials = _enterprise_payment_credentials("paypal")
        if not credentials["public_key"] or not credentials["secret_key"]:
            flash("PayPal payments are not configured yet.", "error")
            return redirect(url_for("user.rfid_tag_order", order_id=order.id))
        try:
            paypal_order, approve_url = create_paypal_order(
                credentials, order.total_cents, "CarBook UHF RFID vehicle tags", f"rfid:{order.id}",
                url_for("user.rfid_tag_paypal_return", order_id=order.id, _external=True),
                url_for("user.rfid_tag_order", order_id=order.id, _external=True), f"rfid-retry-{order.id}")
            order.payment_method = "paypal"
            order.payment_mode = credentials["mode"]
            order.provider_session_id = paypal_order["id"]
            db.session.commit()
            return redirect(approve_url)
        except PayPalError:
            current_app.logger.exception("RFID tag PayPal retry failed")
            flash("PayPal could not start checkout. Please try again later.", "error")
            return redirect(url_for("user.rfid_tag_order", order_id=order.id))
    credentials = _enterprise_payment_credentials("stripe")
    if not stripe or not credentials["secret_key"]:
        flash("Online tag payments are not configured yet.", "error")
        return redirect(url_for("user.rfid_tag_order", order_id=order.id))
    try:
        stripe.api_key = credentials["secret_key"]
        checkout = stripe.checkout.Session.create(
            mode="payment", customer_email=current_user.email,
            line_items=[{"price_data": {"currency": "usd", "unit_amount": order.items[0].unit_price_cents,
                         "product_data": {"name": "CarBook UHF RFID vehicle tag"}}, "quantity": len(order.items)}],
            metadata={"rfid_tag_order_id": str(order.id)},
            success_url=url_for("user.rfid_tag_payment_return", order_id=order.id, _external=True) + "?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=url_for("user.rfid_tag_order", order_id=order.id, _external=True),
        )
        order.provider_session_id = checkout.id
        order.payment_method = "stripe"
        order.payment_mode = credentials["mode"]
        db.session.commit()
        return redirect(checkout.url, code=303)
    except Exception:
        current_app.logger.exception("RFID tag payment retry failed")
        flash("Stripe could not start checkout. Please try again later.", "error")
        return redirect(url_for("user.rfid_tag_order", order_id=order.id))


@user_bp.route("/rfid-tags/order/<int:order_id>/paypal-return")
@login_required
def rfid_tag_paypal_return(order_id):
    order = RfidTagOrder.query.filter_by(id=order_id, user_id=current_user.id).first_or_404()
    paypal_order_id = (request.args.get("token") or "").strip()
    if order.payment_method != "paypal" or paypal_order_id != order.provider_session_id:
        flash("PayPal could not confirm this order.", "error")
        return redirect(url_for("user.rfid_tag_order", order_id=order.id))
    if order.payment_status != "paid":
        try:
            guard_coupon_capture("rfid", order)
            captured = capture_paypal_order(
                _enterprise_payment_credentials("paypal", mode=order.payment_mode),
                paypal_order_id,
                f"rfid-capture-{order.id}",
            )
            details = paypal_capture_details(captured)
            if (details["status"] != "COMPLETED" or details["currency"] != "USD"
                    or details["value"] != f"{order.total_cents / 100:.2f}" or not details["transaction_id"]):
                raise PayPalError("PayPal capture did not match the RFID order.")
            _mark_rfid_tag_order_paid(order, details["transaction_id"])
            flash(f"Order {order.order_number} paid successfully.", "success")
        except CouponError as exc:
            flash(str(exc), "error")
        except (PayPalError, TypeError, KeyError):
            current_app.logger.exception("PayPal RFID capture failed for order %s", order.id)
            flash("PayPal is still processing this payment. Please try again shortly.", "error")
    return redirect(url_for("user.rfid_tag_order", order_id=order.id))


@user_bp.route("/rfid-tags/order/<int:order_id>/payment-return")
@login_required
def rfid_tag_payment_return(order_id):
    order = RfidTagOrder.query.filter_by(id=order_id, user_id=current_user.id).first_or_404()
    session_id = request.args.get("session_id")
    if order.payment_status != "paid" and session_id and session_id == order.provider_session_id and stripe:
        try:
            credentials = _enterprise_payment_credentials("stripe", mode=order.payment_mode)
            stripe.api_key = credentials["secret_key"]
            checkout = stripe.checkout.Session.retrieve(session_id)
            if checkout.payment_status == "paid" and int(checkout.amount_total or -1) == order.total_cents:
                _mark_rfid_tag_order_paid(order, checkout.payment_intent)
        except Exception:
            current_app.logger.exception("Could not verify RFID tag payment return")
    return redirect(url_for("user.rfid_tag_order", order_id=order.id))
FORCED_BOLDSIGN_TEMPLATE_ID = os.getenv(
    "BOLDSIGN_FORCED_TEMPLATE_ID", "e5c8f024-64df-4bdc-9142-3a04c01a154a"
)
PAYMENT_PROVIDER_LABELS = {
    "stripe": "Stripe",
    "paypal": "PayPal",
    "toast": "Toast",
    "quickbooks": "QuickBooks Payments",
    "other": "Other / Manual",
}


def _payment_credentials(track, provider, method=None, mode=None):
    if method is None:
        method = TrackPaymentMethod.query.filter_by(
            track_id=track.id,
            provider=provider,
        ).first()
    selected_mode = (mode or (method.mode if method else "live") or "live").lower()
    if selected_mode not in {"live", "test"}:
        selected_mode = "live"

    prefix = "test_" if selected_mode == "test" else ""
    credentials = {
        "method": method,
        "mode": selected_mode,
        "public_key": getattr(method, f"{prefix}public_key", None) if method else None,
        "secret_key": getattr(method, f"{prefix}secret_key", None) if method else None,
        "webhook_secret": getattr(method, f"{prefix}webhook_secret", None) if method else None,
        "merchant_id": getattr(method, f"{prefix}merchant_id", None) if method else None,
        "extra_config": getattr(method, f"{prefix}extra_config", None) if method else None,
    }
    # Tracks configured before provider records existed remain valid in live mode.
    if provider == "stripe" and selected_mode == "live":
        credentials["secret_key"] = credentials["secret_key"] or track.stripe_secret_key
        credentials["webhook_secret"] = credentials["webhook_secret"] or track.stripe_webhook_secret
    return credentials


def _generate_car_qr_code():
    while True:
        code = f"CAR-{secrets.token_hex(4).upper()}"
        if not Car.query.filter_by(static_qr_code=code).first():
            return code


def _generate_user_qr_code():
    while True:
        code = f"DRV-{secrets.token_hex(4).upper()}"
        if not User.query.filter_by(static_qr_code=code).first():
            return code


def _money(cents):
    return f"${(cents or 0) / 100:,.2f}"


def _configured_payment_choices(track, amount_cents):
    methods = TrackPaymentMethod.query.filter_by(track_id=track.id, is_enabled=True).all()
    methods_by_provider = {
        method.provider: method
        for method in methods
        if method.provider in PAYMENT_PROVIDER_LABELS
    }
    providers = list(methods_by_provider)
    if not providers:
        providers = [track.spectator_payment_provider or "stripe"]

    choices = []
    for provider in providers:
        credentials = _payment_credentials(
            track,
            provider,
            method=methods_by_provider.get(provider),
        )
        if amount_cents > 0 and provider not in {"stripe", "paypal"}:
            continue
        if provider == "stripe" and amount_cents > 0 and not (
            credentials["secret_key"] and credentials["webhook_secret"]
        ):
            continue
        if provider == "paypal" and amount_cents > 0 and not (
            credentials["public_key"]
            and credentials["secret_key"]
            and credentials["webhook_secret"]
        ):
            continue
        label = PAYMENT_PROVIDER_LABELS.get(provider, provider.title())
        if credentials["mode"] == "test":
            label = f"{label} (Test mode)"
        choices.append((provider, label))
    if not choices and amount_cents <= 0:
        choices.append(("other", PAYMENT_PROVIDER_LABELS["other"]))
    return choices


def _get_or_create_default_ticket_type(event, ticket_category="spectator"):
    ticket_category = "vendor" if ticket_category == "vendor" else "spectator"
    ticket_type = (
        SpectatorTicketType.query.filter_by(
            event_id=event.id,
            ticket_category=ticket_category,
            is_active=True,
        )
        .order_by(SpectatorTicketType.created_at.asc())
        .first()
    )
    if ticket_type:
        return ticket_type
    ticket_type = SpectatorTicketType(
        event_id=event.id,
        name="Vendor Admission" if ticket_category == "vendor" else "General Admission",
        ticket_category=ticket_category,
        price_cents=max(
            0,
            (event.vendor_price_cents if ticket_category == "vendor" else event.spectator_price_cents) or 0,
        ),
        is_active=True,
        max_per_order=20 if ticket_category == "vendor" else 10,
    )
    db.session.add(ticket_type)
    db.session.commit()
    return ticket_type


def _event_ticket_availability(event):
    return {
        category: ticket_availability(event, category)
        for category in ("driver", "spectator", "vendor")
    }


def _ticket_purchase_limit(event, ticket_type):
    category = ticket_type.ticket_category if ticket_type else "spectator"
    availability = ticket_availability(event, category)
    per_order = max(1, int(ticket_type.max_per_order or 10)) if ticket_type else 10
    if availability["unlimited"]:
        return per_order, availability
    return min(per_order, availability["remaining"]), availability


def _get_or_create_spectator_cart():
    account_type = getattr(current_user, "account_type", None) if current_user.is_authenticated else None
    owner_field = "user_id" if account_type == "user" else ("vendor_id" if account_type == "vendor" else None)
    owner_id = current_user.id if owner_field else None
    if owner_id:
        owner_filter = {owner_field: owner_id}
        account_cart = SpectatorCart.query.filter_by(**owner_filter).first()
        guest_token = session.get("spectator_cart_token")
        guest_cart = (
            SpectatorCart.query.filter_by(session_token=guest_token).first()
            if guest_token
            else None
        )

        if guest_cart and guest_cart.id != getattr(account_cart, "id", None):
            if not account_cart:
                setattr(guest_cart, owner_field, owner_id)
                guest_cart.session_token = None
                session.pop("spectator_cart_token", None)
                db.session.commit()
                return guest_cart

            guest_items = list(guest_cart.items)
            account_items = list(account_cart.items)
            guest_track_ids = {item.event.track_id for item in guest_items}
            account_track_ids = {item.event.track_id for item in account_items}
            can_merge = not guest_items or not account_items or guest_track_ids == account_track_ids
            if can_merge:
                for guest_item in guest_items:
                    existing = SpectatorCartItem.query.filter_by(
                        cart_id=account_cart.id,
                        event_id=guest_item.event_id,
                        ticket_type_id=guest_item.ticket_type_id,
                    ).first()
                    if existing:
                        max_qty = guest_item.ticket_type.max_per_order if guest_item.ticket_type else 10
                        existing.quantity = min(
                            (existing.quantity or 0) + (guest_item.quantity or 0),
                            max_qty or 10,
                        )
                        db.session.delete(guest_item)
                    else:
                        guest_item.cart = account_cart
                db.session.delete(guest_cart)
                session.pop("spectator_cart_token", None)
                session.pop("spectator_cart_merge_notice", None)
                db.session.commit()
            elif not session.get("spectator_cart_merge_notice"):
                session["spectator_cart_merge_notice"] = True
                flash(
                    "Your saved account cart is for another track, so it was kept separate from the guest cart.",
                    "error",
                )
            return account_cart

        if account_cart:
            return account_cart
        account_cart = SpectatorCart(**owner_filter)
        db.session.add(account_cart)
        db.session.commit()
        return account_cart

    token = session.get("spectator_cart_token")
    if not token:
        token = secrets.token_hex(16)
        session["spectator_cart_token"] = token
    cart = SpectatorCart.query.filter_by(session_token=token).first()
    if cart:
        return cart
    cart = SpectatorCart(session_token=token)
    db.session.add(cart)
    db.session.commit()
    return cart


def _cart_item_count(cart):
    return sum(item.quantity for item in cart.items) + len(cart.rfid_tag_items)


def require_user():
    if not current_user.is_authenticated:
        flash("Please sign in as a driver.", "error")
        return redirect(url_for("auth.user_login"))
    if current_user.account_type != "user":
        flash("Driver access required for that page.", "error")
        return redirect(url_for("employee.dashboard"))
    return None


def _safe_send_email(send_fn, *args):
    try:
        send_fn(*args)
    except Exception as exc:
        current_app.logger.warning("Email send failed: %s", exc)


def _default_track_class_name(track_id):
    options = TrackDriverClassOption.query.filter_by(track_id=track_id).order_by(
        TrackDriverClassOption.sort_order.asc(), TrackDriverClassOption.id.asc()
    ).all()
    if not options:
        options = [
            TrackDriverClassOption(track_id=track_id, name=name, sort_order=index)
            for index, name in enumerate(("A", "B", "C"))
        ]
        db.session.add_all(options)
        db.session.flush()
    return next((option.name for option in options if option.name == "C"), options[0].name)


def _ensure_event_registration(event, user, car):
    if not car.static_qr_code:
        car.static_qr_code = _generate_car_qr_code()

    reg = EventRegistration.query.filter_by(event_id=event.id, user_id=user.id).first()
    if not reg:
        reg = EventRegistration(
            event_id=event.id,
            user_id=user.id,
            car_id=car.id,
            checkin_code=generate_driver_ticket_code(),
        )
        db.session.add(reg)
        db.session.flush()

    track_class = TrackDriverClass.query.filter_by(track_id=event.track_id, user_id=user.id).first()
    if not track_class:
        db.session.add(TrackDriverClass(
            track_id=event.track_id, user_id=user.id,
            driver_class=_default_track_class_name(event.track_id),
        ))
    return reg


def _create_driver_post_purchase_steps(driver_ticket_order):
    event = driver_ticket_order.event
    user = driver_ticket_order.buyer
    car = driver_ticket_order.car
    db.session.refresh(event, with_for_update=True)
    reg = _ensure_event_registration(event, user, car)

    if event.event_type != "private" and not SocialPost.query.filter_by(event_registration_id=reg.id).first():
        db.session.add(
            SocialPost(
                user_id=user.id,
                event_id=event.id,
                event_registration_id=reg.id,
                post_type="event_signup",
                title=f"@{user.username} signed up for {event.event_name}",
                body=f"Driving: {car.car_year} {car.make} {car.model}",
            )
        )

    return _ensure_driver_event_waivers(event, user)


def _ensure_driver_event_waivers(event, user):
    required_template = required_waiver_template_for_event(event)
    if not required_template and FORCED_BOLDSIGN_TEMPLATE_ID:
        fallback_template = TrackWaiverTemplate(
            track_id=event.track_id,
            title="Track Waiver",
            boldsign_template_id=FORCED_BOLDSIGN_TEMPLATE_ID,
            is_active=True,
            required_for_checkin=True,
        )
        db.session.add(fallback_template)
        db.session.flush()
        required_template = fallback_template

    if not required_template:
        return False, None
    waiver = assign_event_waiver(event, user.id, required_template)
    if waiver.status == "signed":
        return False, None
    db.session.flush()
    return True, waiver.id


def _finalize_driver_ticket_order(driver_ticket_order, transaction_id=None):
    if driver_ticket_order.payment_status != "paid":
        mark_driver_ticket_paid(driver_ticket_order, transaction_id=transaction_id)
        use_coupon("driver", driver_ticket_order)
        needs_waiver_action, created_waiver_id = _create_driver_post_purchase_steps(driver_ticket_order)
        db.session.commit()
        _safe_send_email(send_driver_purchase_receipt, driver_ticket_order)
        return needs_waiver_action, created_waiver_id
    if transaction_id and not driver_ticket_order.provider_transaction_id:
        driver_ticket_order.provider_transaction_id = transaction_id
        driver_ticket_order.paid_at = driver_ticket_order.paid_at or datetime.utcnow()
    needs_waiver_action, created_waiver_id = _create_driver_post_purchase_steps(driver_ticket_order)
    db.session.commit()
    return needs_waiver_action, created_waiver_id


def _finalize_private_rental_booking(booking, transaction_id=None):
    slot = lock_rental_booking(booking)
    if booking.status == "confirmed" and booking.event_id:
        if transaction_id and not booking.provider_transaction_id:
            booking.provider_transaction_id = transaction_id
            booking.paid_at = booking.paid_at or datetime.utcnow()
            db.session.commit()
        return booking.event

    if booking.payment_status == "canceled":
        raise ValueError("That private rental checkout has been canceled.")
    if rental_day_is_unavailable(slot, booking):
        raise ValueError("That private rental day is no longer available.")
    conflicting_booking = (
        PrivateRentalBooking.query.filter(
            PrivateRentalBooking.slot_id == slot.id,
            PrivateRentalBooking.id != booking.id,
            PrivateRentalBooking.status == "confirmed",
            PrivateRentalBooking.payment_status == "paid",
        )
        .order_by(PrivateRentalBooking.created_at.asc())
        .with_for_update()
        .first()
    )
    if conflicting_booking:
        raise ValueError("That private rental slot has already been booked.")

    mark_private_rental_paid(booking, transaction_id=transaction_id)
    use_coupon("rental", booking)
    event = Event(
        track_id=slot.track_id,
        event_name=slot.name,
        event_date=slot.slot_date,
        event_type="private",
        private_owner_user_id=booking.user_id,
        driver_price_cents=0,
        spectator_price_cents=0,
        vendor_price_cents=0,
        driver_capacity=slot.driver_limit,
        spectator_capacity=0,
        vendor_capacity=0,
        event_start_time=slot.start_time,
        event_end_time=slot.end_time,
    )
    db.session.add(event)
    db.session.flush()
    if not booking.car.static_qr_code:
        booking.car.static_qr_code = _generate_car_qr_code()
    db.session.add(
        EventRegistration(
            event_id=event.id,
            user_id=booking.user_id,
            car_id=booking.car_id,
            checkin_code=generate_driver_ticket_code(),
        )
    )
    if not TrackDriverClass.query.filter_by(
        track_id=slot.track_id,
        user_id=booking.user_id,
    ).first():
        db.session.add(
            TrackDriverClass(
                track_id=slot.track_id, user_id=booking.user_id,
                driver_class=_default_track_class_name(slot.track_id),
            )
        )
    if not TrackSubscription.query.filter_by(
        track_id=slot.track_id,
        user_id=booking.user_id,
    ).first():
        db.session.add(TrackSubscription(track_id=slot.track_id, user_id=booking.user_id))
    booking.event_id = event.id
    _ensure_driver_event_waivers(event, booking.buyer)
    db.session.commit()
    _safe_send_email(send_private_rental_confirmation, booking)
    return event


def register_private_rental_guest(event, driver, car_id):
    if not event:
        raise RentalInviteError("This private day invitation is invalid.", "invalid_invite", 404)
    db.session.refresh(event, with_for_update=True)
    registrations = EventRegistration.query.filter_by(event_id=event.id).with_for_update().all()
    if any(registration.user_id == driver.id for registration in registrations):
        return event
    if not rental_invite_open(event):
        raise RentalInviteError("This private day has ended.", "invite_expired", 410)
    if event.driver_capacity and len(registrations) >= event.driver_capacity:
        raise RentalInviteError("This private day has reached its driver limit.", "rental_full", 409)
    car = None
    if type(car_id) is int:
        car = Car.query.filter_by(id=car_id, user_id=driver.id).with_for_update(read=True).first()
    if not car:
        raise RentalInviteError("Choose a vehicle from your garage.", "invalid_vehicle", 400)
    _ensure_event_registration(event, driver, car)
    _ensure_driver_event_waivers(event, driver)
    db.session.commit()
    return event


def _start_private_rental_payment(booking, success_url, cancel_url, *, include_paypal_payee=False):
    track = booking.slot.track
    provider = booking.payment_method
    credentials = _payment_credentials(track, provider, mode=booking.payment_mode)
    if provider == "stripe" and stripe and credentials["secret_key"] and credentials["webhook_secret"]:
        checkout = create_private_rental_stripe_checkout_session(
            stripe, booking, success_url, cancel_url, api_key=credentials["secret_key"]
        )
        booking.provider_session_id = checkout.id
        booking.provider_checkout_url = checkout.url
        order = None
    elif provider == "paypal" and all(
        credentials[key] for key in ("public_key", "secret_key", "webhook_secret")
    ):
        order, approval_url = create_paypal_order(
            credentials, booking.amount_cents, f"Private track rental - {track.name}",
            f"private-rental:{booking.id}", success_url, cancel_url,
            f"private-rental-create-{booking.id}",
            include_payee=include_paypal_payee,
        )
        booking.provider_session_id = order["id"]
        booking.provider_checkout_url = approval_url
    else:
        raise ValueError("Online payments are unavailable for this private rental.")
    if not booking.provider_session_id or not booking.provider_checkout_url:
        raise ValueError("The payment provider did not return a checkout session.")
    return order


def _capture_private_rental_paypal(booking, paypal_order_id):
    slot = lock_rental_booking(booking)
    if booking.payment_method != "paypal" or not paypal_order_id or paypal_order_id != booking.provider_session_id:
        raise ValueError("The PayPal order does not match the private rental.")
    if booking.payment_status == "paid":
        return booking.event
    if booking.payment_status != "pending":
        return None
    blocking_booking = active_bookings_by_slot([slot.id], for_update=True).get(slot.id)
    if not slot.is_active or (blocking_booking and blocking_booking.id != booking.id):
        booking.payment_status = booking.status = "failed"
        booking.failure_reason = "That rental time is no longer available. PayPal was not captured."
        db.session.commit()
        return None
    credentials = _paypal_credentials_for_order(private_rental_booking=booking)
    guard_coupon_capture("rental", booking)
    captured = capture_paypal_order(
        credentials, paypal_order_id, f"private-rental-capture-{booking.id}"
    )
    transaction_id = _validated_paypal_capture(paypal_capture_details(captured), booking.amount_cents)
    return _finalize_private_rental_booking(booking, transaction_id=transaction_id)


def _finalize_spectator_order(order, transaction_id=None):
    ticket_codes_added = ensure_order_ticket_codes(order)
    if order.payment_status == "paid":
        if transaction_id and not order.provider_transaction_id:
            order.provider_transaction_id = transaction_id
            order.paid_at = order.paid_at or datetime.utcnow()
            db.session.commit()
        elif ticket_codes_added:
            db.session.commit()
        return
    mark_order_paid(order, transaction_id=transaction_id)
    use_coupon("spectator", order)
    for order_item in SpectatorOrderItem.query.filter_by(order_id=order.id).all():
        db.session.add(
            SpectatorTicketOrder(
                event_id=order_item.event_id,
                user_id=order.user_id,
                vendor_id=order.vendor_id,
                buyer_type="vendor" if order.vendor_id else ("user" if order.user_id else "guest"),
                guest_full_name=order.guest_full_name,
                guest_email=order.guest_email,
                guest_phone=order.guest_phone,
                quantity=order_item.quantity,
                payment_method=order.payment_method,
                ticket_category=order_item.ticket_category or "spectator",
                status="recorded",
            )
        )
    if order.user_id:
        cart = SpectatorCart.query.filter_by(user_id=order.user_id).first()
        if cart:
            for item in list(cart.items):
                db.session.delete(item)
    elif order.vendor_id:
        cart = SpectatorCart.query.filter_by(vendor_id=order.vendor_id).first()
        if cart:
            for item in list(cart.items):
                db.session.delete(item)
    db.session.commit()
    _safe_send_email(send_spectator_order_receipt, order)


def _paypal_credentials_for_order(
    spectator_order=None,
    driver_ticket_order=None,
    private_rental_booking=None,
):
    if spectator_order:
        track = spectator_order.items[0].event.track if spectator_order.items else None
        mode = spectator_order.payment_mode
    elif private_rental_booking:
        track = private_rental_booking.slot.track
        mode = private_rental_booking.payment_mode
    else:
        track = driver_ticket_order.event.track if driver_ticket_order else None
        mode = driver_ticket_order.payment_mode if driver_ticket_order else None
    return _payment_credentials(track, "paypal", mode=mode) if track else None


def _validated_paypal_capture(details, expected_cents):
    try:
        captured_cents = int(Decimal(str(details.get("value"))) * 100)
    except (InvalidOperation, TypeError, ValueError):
        raise PayPalError("PayPal returned an invalid captured amount.")
    if (
        details.get("status") != "COMPLETED"
        or details.get("currency") != "USD"
        or captured_cents != int(expected_cents or 0)
        or not details.get("transaction_id")
    ):
        raise PayPalError("PayPal payment confirmation did not match the order.")
    return details["transaction_id"]


@user_bp.route("/dashboard")
@login_required
def dashboard():
    guard = require_user()
    if guard:
        return guard
    if not current_user.static_qr_code:
        current_user.static_qr_code = _generate_user_qr_code()
        db.session.commit()
    cars = Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
    admission = event_access_for_driver(current_user.id, from_date=rental_today())
    events = (
        Event.query.join(EventRegistration, EventRegistration.event_id == Event.id)
        .filter(EventRegistration.user_id == current_user.id, Event.id.in_(list(admission)))
        .order_by(Event.event_date, Event.event_start_time, Event.id)
        .all()
    )
    from .waiver_routes import get_required_waiver_status

    track_classes = (
        TrackDriverClass.query.join(Track, Track.id == TrackDriverClass.track_id)
        .filter(TrackDriverClass.user_id == current_user.id)
        .order_by(Track.name.asc())
        .all()
    )
    track_class_by_track_id = {item.track_id: item.driver_class for item in track_classes}

    waiver_by_event = {}
    event_progress_by_event = {}
    slot_notice_by_event = {}
    slot_time_by_event = {}
    event_ids = [event.id for event in events]
    registrations = (
        EventRegistration.query.filter(
            EventRegistration.user_id == current_user.id,
            EventRegistration.event_id.in_(event_ids),
        ).all()
        if event_ids
        else []
    )
    registration_by_event = {registration.event_id: registration for registration in registrations}
    registration_ids = [registration.id for registration in registrations]
    inspections = (
        Inspection.query.filter(Inspection.event_registration_id.in_(registration_ids)).all()
        if registration_ids
        else []
    )
    inspection_by_registration = {
        inspection.event_registration_id: inspection for inspection in inspections
    }
    for event in events:
        status, waiver = get_required_waiver_status(event.track_id, current_user.id, event.id)
        waiver_by_event[event.id] = {"status": status, "waiver": waiver}
        registration = registration_by_event.get(event.id)
        inspection = inspection_by_registration.get(registration.id) if registration else None
        event_progress_by_event[event.id] = {
            "waiver_complete": status in {"signed", "not_required"},
            "checked_in": bool(registration and registration.checked_in_at),
            "inspection": inspection,
        }
        driver_class = track_class_by_track_id.get(
            event.track_id, _default_track_class_name(event.track_id)
        )
        slot = (
            EventClassSlot.query.filter_by(event_id=event.id, class_code=driver_class)
            .order_by(EventClassSlot.start_time.asc())
            .first()
        )
        if slot:
            slot_time_by_event[event.id] = slot.start_time.strftime('%I:%M %p').lstrip('0')
            now_dt = datetime.now()
            start_dt = datetime.combine(event.event_date, slot.start_time)
            end_dt = datetime.combine(event.event_date, slot.end_time)
            if start_dt - timedelta(minutes=15) <= now_dt < start_dt:
                slot_notice_by_event[event.id] = f"Your class ({driver_class}) starts at {slot.start_time.strftime('%I:%M %p').lstrip('0')}"
            elif start_dt <= now_dt <= end_dt:
                slot_notice_by_event[event.id] = f"Your class ({driver_class}) is active now"

    return render_template(
        "user/dashboard.html",
        cars=cars,
        events=events,
        waiver_by_event=waiver_by_event,
        event_progress_by_event=event_progress_by_event,
        slot_notice_by_event=slot_notice_by_event,
        slot_time_by_event=slot_time_by_event,
        track_class_by_track_id=track_class_by_track_id,
    )


@user_bp.route("/private-rentals")
@login_required
def private_rental_tracks():
    guard = require_user()
    if guard:
        return guard
    refresh_rental_calendar()
    slots = (
        PrivateRentalSlot.query.filter(
            PrivateRentalSlot.slot_date >= rental_today(),
            PrivateRentalSlot.is_active.is_(True),
        )
        .order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc())
        .all()
    )
    bookings_by_slot = active_bookings_by_slot([slot.id for slot in slots])
    slots = customer_rental_slots(slots, bookings_by_slot)
    availability_by_track = {}
    for slot in slots:
        booking = bookings_by_slot.get(slot.id)
        if booking and booking.user_id != current_user.id:
            continue
        availability_by_track.setdefault(slot.track_id, {"track": slot.track, "next_date": slot.slot_date})
    return render_template(
        "user/private_rental_tracks.html",
        rental_invitations=received_private_rental_invites(current_user.id),
        track_options=sorted(
            availability_by_track.values(),
            key=lambda item: item["track"].name.casefold(),
        ),
    )


@user_bp.route("/tracks/<int:track_id>/private-rentals")
@login_required
def private_rental_calendar(track_id):
    guard = require_user()
    if guard:
        return guard
    track = Track.query.get_or_404(track_id)
    refresh_rental_calendar(track.id)
    today = rental_today()
    calendar = rental_month_context(request.args.get("month"), today=today)
    slots = (
        PrivateRentalSlot.query.filter(
            PrivateRentalSlot.track_id == track.id,
            PrivateRentalSlot.slot_date >= max(today, calendar["first"]),
            PrivateRentalSlot.slot_date <= calendar["range_end"],
            PrivateRentalSlot.is_active.is_(True),
        )
        .order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc())
        .all()
    )
    bookings_by_slot = active_bookings_by_slot([slot.id for slot in slots])
    slots = customer_rental_slots(slots, bookings_by_slot)
    slots_by_date = {}
    selected_slot = None
    slot_id = request.args.get("slot", type=int)
    for slot in slots:
        booking = bookings_by_slot.get(slot.id)
        if booking and booking.user_id != current_user.id:
            continue
        if slot.id == slot_id:
            selected_slot = slot
        if slot.slot_date.month != calendar["first"].month:
            continue
        slots_by_date.setdefault(slot.slot_date, []).append(slot)
    if selected_slot:
        selected_booking = bookings_by_slot.get(selected_slot.id)
        return render_template(
            "user/private_rental_checkout.html",
            track=track, slot=selected_slot, booking=selected_booking, money=_money,
            cars=Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all() if not selected_booking else [],
            payment_choices=_configured_payment_choices(track, selected_slot.price_cents) if not selected_booking else [],
        )

    try:
        day = date.fromisoformat(request.args.get("day", ""))
    except ValueError:
        day = None
    selected_day = day if day in slots_by_date else None
    my_bookings = (
        PrivateRentalBooking.query.join(
            PrivateRentalSlot,
            PrivateRentalSlot.id == PrivateRentalBooking.slot_id,
        )
        .filter(
            PrivateRentalBooking.user_id == current_user.id,
            PrivateRentalSlot.track_id == track.id,
            PrivateRentalSlot.slot_date >= today,
            PrivateRentalBooking.status.in_(("pending", "confirmed")),
        )
        .order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc())
        .all()
    )
    my_bookings = [booking for booking in my_bookings if booking_is_active(booking)]
    return render_template(
        "user/private_rental_calendar.html",
        track=track,
        calendar=calendar,
        slots_by_date=slots_by_date,
        bookings_by_slot=bookings_by_slot,
        my_bookings=my_bookings,
        selected_day=selected_day,
        unavailable=slot_id is not None,
        today=today,
        money=_money,
    )


@user_bp.route("/private-rentals/slots/<int:slot_id>/book", methods=["POST"])
@login_required
def private_rental_book(slot_id):
    guard = require_user()
    if guard:
        return guard
    existing_slot = db.session.get(PrivateRentalSlot, slot_id)
    if not existing_slot:
        abort(404)
    lock_rental_track(existing_slot.track_id)
    slot = PrivateRentalSlot.query.filter_by(id=slot_id).populate_existing().with_for_update().first_or_404()
    calendar_url = url_for(
        "user.private_rental_calendar",
        track_id=slot.track_id,
        month=slot.slot_date.strftime("%Y-%m"),
        day=slot.slot_date.isoformat(),
    )
    checkout_args = {"track_id": slot.track_id, "month": slot.slot_date.strftime("%Y-%m"), "slot": slot.id}
    checkout_url = url_for("user.private_rental_calendar", **checkout_args)
    if not slot.is_active or slot.slot_date < rental_today():
        flash("That private rental slot is no longer available.", "error")
        return redirect(calendar_url)

    active_booking = active_bookings_by_slot([slot.id], for_update=True).get(slot.id)
    if active_booking:
        if active_booking.user_id == current_user.id and active_booking.status == "pending":
            if active_booking.provider_checkout_url:
                return redirect(active_booking.provider_checkout_url)
        flash("That private rental slot is already booked or currently in checkout.", "error")
        return redirect(calendar_url)
    if rental_day_is_unavailable(slot):
        flash("That private rental day is no longer available.", "error")
        return redirect(calendar_url)
    if "price_cents" in request.form and request.form.get("price_cents", type=int) != slot.price_cents:
        flash("The rental price changed. Review the updated total before booking.", "error")
        return redirect(checkout_url)

    car_id = request.form.get("car_id", type=int)
    car = Car.query.filter_by(id=car_id, user_id=current_user.id).first()
    if not car:
        flash("Choose one of your vehicles before booking.", "error")
        return redirect(checkout_url)

    try:
        quote = checkout_discount(
            slot.track_id, [CouponLine("rental", slot.price_cents)], request.form, current_user.email,
        )
    except CouponError as exc:
        flash(str(exc), "error")
        return redirect(checkout_url)
    payment_choices = _configured_payment_choices(slot.track, quote.total_cents)
    allowed_providers = {value for value, _label in payment_choices}
    payment_method = (request.form.get("payment_method") or "").strip().lower()
    if quote.coupon and quote.total_cents == 0:
        payment_method = "other"
    if payment_method not in allowed_providers and not (quote.coupon and quote.total_cents == 0):
        flash("Choose an available payment method.", "error")
        return redirect(checkout_url)
    credentials = _payment_credentials(slot.track, payment_method)
    booking = create_rental_hold(
        slot, current_user.id, car.id, payment_method, credentials["mode"], amount_cents=quote.total_cents,
    )
    reserve_coupon(quote, "rental", booking)

    if booking.amount_cents <= 0:
        event = _finalize_private_rental_booking(booking)
        flash("Your private track rental is confirmed.", "success")
        return redirect(url_for("user.event_detail", event_id=event.id))

    success_endpoint = (
        "user.private_rental_paypal_return" if payment_method == "paypal"
        else "user.private_rental_booking_success"
    )
    try:
        _start_private_rental_payment(
            booking,
            url_for(success_endpoint, booking_id=booking.id, _external=True),
            url_for("user.private_rental_calendar", _external=True, **checkout_args),
        )
        db.session.commit()
        return redirect(booking.provider_checkout_url)
    except Exception:
        current_app.logger.exception("Private rental checkout creation failed")
        db.session.rollback()
        flash("Payment checkout could not be started. Please try again.", "error")
        return redirect(checkout_url)


@user_bp.route("/private-rentals/bookings/<int:booking_id>/success")
@login_required
def private_rental_booking_success(booking_id):
    guard = require_user()
    if guard:
        return guard
    booking = PrivateRentalBooking.query.filter_by(
        id=booking_id,
        user_id=current_user.id,
    ).first_or_404()
    if booking.status == "confirmed" and booking.event_id:
        flash("Your private track rental is confirmed and added to your dashboard.", "success")
        return redirect(url_for("user.event_detail", event_id=booking.event_id))
    flash("Payment is processing. Your rental remains held while confirmation completes.", "success")
    return redirect(
        url_for(
            "user.private_rental_calendar",
            track_id=booking.slot.track_id,
            month=booking.slot.slot_date.strftime("%Y-%m"),
            slot=booking.slot_id,
        )
    )


@user_bp.route("/private-rentals/bookings/<int:booking_id>/release", methods=["POST"])
@login_required
def private_rental_booking_release(booking_id):
    guard = require_user()
    if guard:
        return guard
    booking = PrivateRentalBooking.query.filter_by(
        id=booking_id,
        user_id=current_user.id,
        status="pending",
    ).first_or_404()
    lock_rental_booking(booking)
    if booking.payment_status == "paid":
        flash("A paid rental cannot be released from the calendar.", "error")
    else:
        booking.status = "canceled"
        booking.payment_status = "canceled"
        booking.failure_reason = "Released by driver before payment confirmation."
        db.session.commit()
        flash("The rental hold was released.", "success")
    return redirect(
        url_for(
            "user.private_rental_calendar",
            track_id=booking.slot.track_id,
            month=booking.slot.slot_date.strftime("%Y-%m"),
            day=booking.slot.slot_date.isoformat(),
        )
    )


@user_bp.route("/private-rentals/invite/<token>", methods=["GET", "POST"])
def private_rental_invite(token):
    is_driver = current_user.is_authenticated and getattr(current_user, "account_type", None) == "user"
    event = private_rental_event_for_invite(token, for_update=is_driver and request.method == "POST")
    return _private_rental_invite_page(event, token=token)


@user_bp.route("/private-rentals/invitations/<int:event_id>", methods=["GET", "POST"])
@login_required
def private_rental_account_invite(event_id):
    guard = require_user()
    if guard:
        return guard
    event = private_rental_for_invited_driver(event_id, current_user.id, for_update=request.method == "POST")
    return _private_rental_invite_page(event, named_invitation=True)


@user_bp.get("/notifications")
@login_required
def notifications():
    guard = require_user()
    if guard:
        return guard
    items = private_invite_notifications(current_user.id)
    return render_template("user/notifications.html", items=items), 200, {"Cache-Control": "private, no-store"}


@user_bp.get("/notifications/state")
@login_required
def notification_state():
    guard = require_user()
    if guard:
        return guard
    if request.args.get("inbox") == "1":
        items = private_invite_notifications(current_user.id)
        payload = {
            "unread_count": sum(invite.read_at is None for _, invite in items),
            "inbox_html": render_template("user/_notification_list.html", items=items),
        }
    else:
        payload = {"unread_count": unread_private_invites(current_user.id)}
    return jsonify(payload), 200, {"Cache-Control": "private, no-store"}


@user_bp.post("/notifications/<int:invitation_id>/open")
@login_required
def open_notification(invitation_id):
    guard = require_user()
    if guard:
        return guard
    event_id = mark_private_invite_read(current_user.id, invitation_id)
    if event_id is None:
        flash("This invitation is no longer available.", "info")
        return redirect(url_for("user.notifications"))
    return redirect(url_for("user.private_rental_account_invite", event_id=event_id))


def _private_rental_invite_page(event, *, token=None, named_invitation=False):
    is_driver = current_user.is_authenticated and getattr(current_user, "account_type", None) == "user"
    if not event:
        return render_template("user/private_rental_invite.html", event=None, error="This invitation is invalid."), 404
    if is_driver and EventRegistration.query.filter_by(event_id=event.id, user_id=current_user.id).first():
        return redirect(url_for("user.event_detail", event_id=event.id))
    if not rental_invite_open(event):
        return render_template("user/private_rental_invite.html", event=None, error="This private day has ended."), 410

    error = None
    status = 200
    if request.method == "POST" and is_driver:
        try:
            accepted = register_private_rental_guest(event, current_user, request.form.get("car_id", type=int))
        except RentalInviteError as caught:
            db.session.rollback()
            error, status = str(caught), caught.status
        else:
            flash("You’re signed up for the private day.", "success")
            return redirect(url_for("user.event_detail", event_id=accepted.id))
    elif request.method == "POST":
        return redirect(url_for("auth.user_login", next=request.path))

    cars = Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all() if is_driver else []
    response = current_app.make_response((render_template(
        "user/private_rental_invite.html", event=event if is_driver else None, error=error,
        token=token, named_invitation=named_invitation, cars=cars,
        needs_driver_account=current_user.is_authenticated and not is_driver,
        availability=ticket_availability(event, "driver") if is_driver else None,
    ), status))
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@user_bp.route("/events/<int:event_id>/guests", methods=["GET", "POST"])
@login_required
def private_rental_guests(event_id):
    guard = require_user()
    if guard:
        return guard
    event = hosted_private_rental(event_id, current_user.id)
    if not event:
        abort(404)
    if request.method == "POST":
        try:
            driver_ids = [int(value) for value in request.form.getlist("driver_ids")]
            sent = send_private_rental_invitations(event_id, current_user.id, driver_ids)
        except RentalInviteError as error:
            db.session.rollback()
            flash(str(error), "error")
        except ValueError:
            flash("Choose drivers from the search results.", "error")
        else:
            flash(f"Sent {sent} private day invitation{'s' if sent != 1 else ''}." if sent else "Those drivers are already invited or registered.", "success")
        return redirect(url_for("user.private_rental_guests", event_id=event_id))

    query = (request.args.get("q") or "").strip()
    accepted, pending = private_rental_guest_list(event)
    return render_template(
        "user/private_rental_guests.html", event=event, accepted=accepted, pending=pending, query=query,
        choices=find_private_rental_guests(event, query), invite_url=private_rental_invite_url(event, current_user.id),
        availability=ticket_availability(event, "driver"),
    )


@user_bp.post("/events/<int:event_id>/private-details")
@login_required
def private_day_details_update(event_id):
    guard = require_user()
    if guard:
        return guard
    fields = {key: value for key, value in request.form.items() if key != "csrf_token"}
    try:
        update_private_day_details(event_id, current_user.id, fields)
    except RentalInviteError as error:
        db.session.rollback()
        if error.status == 404:
            return "Private day not found", 404
        flash(str(error), "error")
    else:
        flash("Private day updated.", "success")
    return redirect(url_for("user.event_hub", event_id=event_id, _anchor="private-day-details"))


@user_bp.route("/events/<int:event_id>/private-checkin-qr.png")
@login_required
def private_rental_checkin_qr(event_id):
    guard = require_user()
    if guard:
        return guard
    registration = EventRegistration.query.join(Event).filter(
        Event.id == event_id, Event.event_type == "private", EventRegistration.user_id == current_user.id,
    ).first_or_404()
    if not confirmed_private_rental(registration.event):
        return "Private day not found", 404
    return Response(
        code_qr_png(ticket_verification_url(registration.checkin_code)),
        mimetype="image/png", headers={"Cache-Control": "private, no-store"},
    )


@user_bp.route("/inspection-qr.png")
@login_required
def inspection_qr_image():
    guard = require_user()
    if guard:
        return guard
    if not current_user.static_qr_code:
        current_user.static_qr_code = _generate_user_qr_code()
        db.session.commit()
    return Response(
        code_qr_png(current_user.static_qr_code),
        mimetype="image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


def _event_purchase_context(event, *, is_driver_account=False, is_vendor_account=False):
    driver_cars = (
        Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
        if is_driver_account else []
    )
    return {
        "spectator_ticket_type": _get_or_create_default_ticket_type(event, "spectator"),
        "vendor_ticket_type": _get_or_create_default_ticket_type(event, "vendor") if is_vendor_account else None,
        "is_vendor_account": is_vendor_account,
        "is_driver_account": is_driver_account,
        "driver_cars": driver_cars,
        "has_driver_ticket": is_driver_account and driver_already_has_ticket(event.id, current_user.id),
        "availability": _event_ticket_availability(event),
        "cart_count": _cart_item_count(_get_or_create_spectator_cart()),
    }


def _event_vendors(event):
    vendor_items = (
        SpectatorOrderItem.query.join(SpectatorOrder, SpectatorOrder.id == SpectatorOrderItem.order_id)
        .filter(
            SpectatorOrderItem.event_id == event.id,
            SpectatorOrderItem.ticket_category == "vendor",
            SpectatorOrder.vendor_id.isnot(None),
        ).order_by(SpectatorOrder.created_at.asc()).all()
    )
    vendors = {}
    for item in vendor_items:
        order = item.order
        if order.vendor and payment_is_confirmed(
            order.payment_status, order.payment_method, order.total_cents, order.provider_transaction_id,
        ):
            vendors.setdefault(order.vendor.id, order.vendor)
    return list(vendors.values())


def _event_detail_response(event_id):
    event = Event.query.get_or_404(event_id)
    account_type = getattr(current_user, "account_type", None)
    if event.event_type == "private" and account_type != "user":
        flash("Sign in to view that private event.", "error")
        return redirect(url_for("auth.user_login", next=url_for("user.event_detail", event_id=event.id)))
    if account_type == "user" and _attendee_can_view_event(event, current_user.id):
        return redirect(url_for("user.event_hub", event_id=event.id))
    if event.event_type == "private":
        return "Event not found", 404
    if event.event_date < rental_today():
        flash("Spectator tickets are no longer available for this event.", "error")
        return redirect(url_for("user.spectator_events"))
    return render_template(
        "user/spectator_tickets.html",
        event=event,
        has_event_access=False,
        money=_money,
        onsite_vendors=_event_vendors(event),
        **_event_purchase_context(event, is_driver_account=account_type == "user", is_vendor_account=account_type == "vendor"),
    )


def _vehicle_change_locked(event, registration):
    return (
        event.event_date < date.today()
        or registration.checked_in_at is not None
        or Inspection.query.filter_by(event_registration_id=registration.id).first() is not None
    )


@user_bp.route("/events/<int:event_id>/vehicle", methods=["POST"])
@login_required
def change_event_vehicle(event_id):
    guard = require_user()
    if guard:
        return guard
    event = Event.query.get_or_404(event_id)
    registration = EventRegistration.query.filter_by(
        event_id=event.id, user_id=current_user.id,
    ).with_for_update().first_or_404()
    if event.event_type != "private" and not driver_already_has_ticket(event.id, current_user.id):
        return "A driver ticket is required.", 403
    if _vehicle_change_locked(event, registration):
        flash("Vehicle changes are closed after check-in, inspection, or the event date. Please contact track staff.", "error")
        return redirect(url_for("user.event_hub", event_id=event.id))
    cars = Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
    form = EventSignupForm()
    form.car_id.choices = [(car.id, f"{car.car_year} {car.make} {car.model}") for car in cars]
    if not form.validate_on_submit():
        flash("Please choose a vehicle from your garage.", "error")
        return redirect(url_for("user.event_hub", event_id=event.id))
    registration.car_id = form.car_id.data
    for order in DriverTicketOrder.query.filter_by(
        event_id=event.id, user_id=current_user.id, payment_status="paid",
    ).all():
        order.car_id = form.car_id.data
    db.session.commit()
    flash("Your vehicle for this event has been updated.", "success")
    return redirect(url_for("user.event_hub", event_id=event.id))


@user_bp.route("/events/<int:event_id>/my-event")
@login_required
def event_hub(event_id):
    guard = require_user()
    if guard:
        return guard
    event = db.session.get(Event, event_id)
    access = event_access_for_driver(current_user.id, event_id=event_id).get(event_id) if event else None
    if not access:
        return "Event access requires a paid ticket.", 403
    is_past = event.event_date < rental_today()
    can_buy_tickets = event.event_type == "public" and not is_past
    registration = (
        EventRegistration.query.filter_by(event_id=event.id, user_id=current_user.id).first()
        if access.driver or access.private_role else None
    )
    driver_event_status = None
    event_schedule_context = None
    if registration:
        waiver_state, waiver = event_waiver_status(event, current_user.id)
        if waiver_state == "missing" and not waiver:
            waiver_state, waiver = event_waiver_status(event, current_user.id, lock=True)
            template = required_waiver_template_for_event(event)
            if waiver_state == "missing" and not waiver and template:
                waiver = assign_event_waiver(event, current_user.id, template)
            db.session.commit()
        waiver_complete = waiver_state in {"signed", "not_required"}
        pending_waiver = waiver if not waiver_complete else None
        inspection = (
            Inspection.query.filter_by(event_registration_id=registration.id).first()
            if registration
            else None
        )
        driver_event_status = {
            "registration": registration,
            "waiver_complete": waiver_complete,
            "pending_waiver": pending_waiver,
            "checked_in": bool(registration and registration.checked_in_at),
            "inspection": inspection,
        }
        driver_class_record = TrackDriverClass.query.filter_by(
            track_id=event.track_id,
            user_id=current_user.id,
        ).first()
        driver_class = (
            driver_class_record.driver_class
            if driver_class_record else _default_track_class_name(event.track_id)
        )
        slots = (
            EventClassSlot.query.filter_by(event_id=event.id)
            .order_by(EventClassSlot.start_time.asc())
            .all()
        )
        my_slot = next((slot for slot in slots if slot.class_code == driver_class), None)
        schedule_notice = None
        if my_slot:
            now_dt = datetime.now()
            start_dt = datetime.combine(event.event_date, my_slot.start_time)
            end_dt = datetime.combine(event.event_date, my_slot.end_time)
            if start_dt - timedelta(minutes=15) <= now_dt < start_dt:
                schedule_notice = f"Your class starts at {my_slot.start_time.strftime('%I:%M %p').lstrip('0')}"
            elif start_dt <= now_dt <= end_dt:
                schedule_notice = f"Class {driver_class} is on track now"
        event_schedule_context = {
            "driver_class": driver_class,
            "slots": slots,
            "notice": schedule_notice,
        }
    private_booking = (
        confirmed_private_rental(event) if event.private_owner_user_id == current_user.id else None
    )
    purchase = _event_purchase_context(event, is_driver_account=True) if can_buy_tickets else {}
    purchase.setdefault("driver_cars", (
        Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
        if registration and not can_buy_tickets else []
    ))
    return render_template(
        "user/event_hub.html",
        event=event,
        driver_event_status=driver_event_status,
        event_schedule_context=event_schedule_context,
        event_live_context=_attendee_live_context(event),
        invite_url=private_rental_invite_url(event, current_user.id) if event.event_type == "private" else None,
        can_manage_invites=bool(private_booking),
        can_edit_private_day=bool(private_booking and rental_invite_open(event)),
        private_booking=private_booking,
        money=_money,
        vehicle_change_allowed=bool(registration and not _vehicle_change_locked(event, registration)),
        event_access=access,
        has_event_access=True,
        is_past=is_past,
        can_buy_tickets=can_buy_tickets,
        onsite_vendors=_event_vendors(event) if event.event_type == "public" else [],
        ticket_wallets={
            ticket.code: wallet_links_for_ticket(ticket.code) for ticket in access.tickets
        } if not is_past and event.event_type == "public" else {},
        lineup_lanes=(EventLineupLane.query.filter_by(event_id=event.id).order_by(
            EventLineupLane.sort_order.asc(), EventLineupLane.id.asc()
        ).all() if registration else []),
        **purchase,
    ), 200, {"Cache-Control": "private, no-store"}


@user_bp.get("/events/<int:event_id>/tickets/<code>/qr.png")
@login_required
def event_ticket_qr(event_id, code):
    guard = require_user()
    if guard:
        return guard
    access = event_access_for_driver(current_user.id, event_id=event_id, from_date=rental_today()).get(event_id)
    if not access or not any(ticket.code == code for ticket in access.tickets):
        return "Ticket not found", 404
    return Response(
        code_qr_png(ticket_verification_url(code)),
        mimetype="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@user_bp.route("/events/<int:event_id>")
def event_detail(event_id):
    return _event_detail_response(event_id)


@user_bp.route("/events/<int:event_id>/spectator-tickets")
def spectator_tickets(event_id):
    return redirect(url_for("user.event_detail", event_id=event_id))


@user_bp.route("/spectator/events")
def spectator_events():
    today = rental_today()
    is_driver = getattr(current_user, "account_type", None) == "user"
    my_events = is_driver and request.args.get("view") == "mine"
    admission = event_access_for_driver(current_user.id, from_date=None if my_events else today) if is_driver else {}
    if my_events:
        owned = Event.query.options(selectinload(Event.track)).filter(Event.id.in_(list(admission))).order_by(
            Event.event_date, Event.event_start_time, Event.id,
        ).all()
        return render_template(
            "user/my_events.html",
            upcoming=[event for event in owned if event.event_date >= today],
            past=[event for event in reversed(owned) if event.event_date < today],
            admission=admission,
        )
    q = (request.args.get("q") or "").strip()
    query = Event.query.join(Track, Track.id == Event.track_id).filter(
        Event.event_date >= today,
        Event.event_type == "public",
    )
    if q:
        like = f"%{q}%"
        query = query.filter(
            (Event.event_name.ilike(like))
            | (Track.name.ilike(like))
            | (Track.city.ilike(like))
            | (Track.state.ilike(like))
        )
    events = query.order_by(Event.event_date.asc()).limit(60).all()
    calendar = rental_month_context(request.args.get("month"))
    calendar_events_query = Event.query.join(Track, Track.id == Event.track_id).filter(
        Event.event_type == "public",
        Event.event_date >= calendar["range_start"],
        Event.event_date <= calendar["range_end"],
    )
    if q:
        calendar_events_query = calendar_events_query.filter(
            Event.event_name.ilike(like) | Track.name.ilike(like) |
            Track.city.ilike(like) | Track.state.ilike(like)
        )
    calendar_items_by_date = {}
    for event in calendar_events_query.order_by(Event.event_date, Event.event_start_time):
        calendar_items_by_date.setdefault(event.event_date, []).append({"kind": "event", "event": event})
    ticket_types_by_event = {}
    availability_by_event = {}
    for event in events:
        ticket_types_by_event[event.id] = {
            "spectator": _get_or_create_default_ticket_type(event, "spectator"),
        }
        if current_user.is_authenticated and getattr(current_user, "account_type", None) == "vendor":
            ticket_types_by_event[event.id]["vendor"] = _get_or_create_default_ticket_type(
                event,
                "vendor",
            )
        availability_by_event[event.id] = _event_ticket_availability(event)
    cart = _get_or_create_spectator_cart()
    return render_template(
        "user/spectator_events.html",
        events=events,
        q=q,
        ticket_types_by_event=ticket_types_by_event,
        availability_by_event=availability_by_event,
        money=_money,
        cart_count=_cart_item_count(cart),
        calendar=calendar,
        calendar_items_by_date=calendar_items_by_date,
        today=today,
        admission=admission,
    )


@user_bp.route("/spectator/cart/add", methods=["POST"])
def spectator_cart_add():
    event_id = request.form.get("event_id", type=int)
    ticket_type_id = request.form.get("ticket_type_id", type=int)
    quantity = request.form.get("quantity", type=int) or 1
    event = Event.query.get_or_404(event_id)
    if event.event_type == "private":
        flash("Private rentals do not offer public admission.", "error")
        return redirect(url_for("user.spectator_events"))
    if event.event_date < date.today():
        flash("Spectator tickets are no longer available for this event.", "error")
        return redirect(url_for("user.spectator_events"))
    if ticket_type_id:
        ticket_type = SpectatorTicketType.query.filter_by(
            id=ticket_type_id,
            event_id=event.id,
            is_active=True,
        ).first_or_404()
    else:
        ticket_type = _get_or_create_default_ticket_type(event, "spectator")
    if ticket_type.ticket_category == "vendor" and (
        not current_user.is_authenticated
        or getattr(current_user, "account_type", None) != "vendor"
    ):
        flash("Vendor admission requires a vendor account.", "error")
        if current_user.is_authenticated:
            return redirect(url_for("user.event_detail", event_id=event.id))
        return redirect(
            url_for(
                "auth.user_login",
                next=url_for("user.event_detail", event_id=event.id),
            )
        )
    purchase_limit, availability = _ticket_purchase_limit(event, ticket_type)
    if purchase_limit <= 0:
        flash(f"{ticket_type.name} is sold out for this event.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    quantity = max(1, min(quantity, purchase_limit))
    cart = _get_or_create_spectator_cart()
    existing_items = SpectatorCartItem.query.filter_by(cart_id=cart.id).all()
    if existing_items and any(item.event.track_id != event.track_id for item in existing_items):
        flash("Cart currently holds tickets for another track. Please checkout or clear cart first.", "error")
        return redirect(url_for("user.spectator_cart"))
    existing = SpectatorCartItem.query.filter_by(
        cart_id=cart.id, event_id=event.id, ticket_type_id=ticket_type.id
    ).first()
    if existing:
        existing.quantity = min((existing.quantity or 0) + quantity, purchase_limit)
    else:
        db.session.add(
            SpectatorCartItem(
                cart_id=cart.id,
                event_id=event.id,
                ticket_type_id=ticket_type.id,
                quantity=quantity,
            )
        )
    db.session.commit()
    flash(f"Added {ticket_type.name} tickets to cart.", "success")
    return redirect(url_for("user.spectator_cart"))


@user_bp.route("/spectator/cart")
def spectator_cart():
    cart = _get_or_create_spectator_cart()
    items = SpectatorCartItem.query.filter_by(cart_id=cart.id).all()
    tag_items = RfidTagCartItem.query.filter_by(cart_id=cart.id).all()
    tag_settings = RfidTagSettings.query.get(1)
    tag_unit_cents = max(0, tag_settings.price_cents or 0) if tag_settings else 0
    rows = []
    subtotal_cents = 0
    has_expired = False
    has_unavailable = False
    for item in items:
        unit = item.ticket_type.price_cents if item.ticket_type else 0
        line = unit * item.quantity
        subtotal_cents += line
        expired = item.event.event_date < date.today()
        has_expired = has_expired or expired
        max_qty, availability = _ticket_purchase_limit(item.event, item.ticket_type)
        has_unavailable = has_unavailable or max_qty <= 0 or item.quantity > max_qty
        rows.append(
            {
                "item": item,
                "unit": unit,
                "line": line,
                "expired": expired,
                "max_qty": max_qty,
                "availability": availability,
            }
        )
    return render_template(
        "user/spectator_cart.html",
        cart=cart,
        rows=rows,
        subtotal_cents=subtotal_cents,
        money=_money,
        cart_count=_cart_item_count(cart),
        has_expired=has_expired,
        has_unavailable=has_unavailable,
        tag_items=tag_items,
        tag_unit_cents=tag_unit_cents,
        tag_subtotal_cents=tag_unit_cents * len(tag_items),
    )


@user_bp.route("/spectator/cart/update/<int:item_id>", methods=["POST"])
def spectator_cart_update(item_id):
    cart = _get_or_create_spectator_cart()
    item = SpectatorCartItem.query.filter_by(id=item_id, cart_id=cart.id).first_or_404()
    max_qty, availability = _ticket_purchase_limit(item.event, item.ticket_type)
    if max_qty <= 0:
        flash(f"{item.ticket_type.name} is now sold out.", "error")
        return redirect(url_for("user.spectator_cart"))
    qty = request.form.get("quantity", type=int) or 1
    item.quantity = max(1, min(qty, max_qty))
    db.session.commit()
    flash("Cart updated.", "success")
    return redirect(url_for("user.spectator_cart"))


@user_bp.route("/spectator/cart/remove/<int:item_id>", methods=["POST"])
def spectator_cart_remove(item_id):
    cart = _get_or_create_spectator_cart()
    item = SpectatorCartItem.query.filter_by(id=item_id, cart_id=cart.id).first_or_404()
    db.session.delete(item)
    db.session.commit()
    flash("Removed item from cart.", "success")
    return redirect(url_for("user.spectator_cart"))


def _spectator_coupon_lines(items):
    return [
        CouponLine(
            item.ticket_type.ticket_category if item.ticket_type else "spectator",
            max(0, item.ticket_type.price_cents or 0) if item.ticket_type else 0,
            item.quantity, item.event_id,
        )
        for item in items
    ]


@user_bp.post("/checkout/coupon")
def checkout_coupon_preview():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        abort(400)
    kind = body.get("kind")
    account_type = getattr(current_user, "account_type", None)
    email = current_user.email if account_type in {"user", "vendor"} else body.get("email", "")
    if not isinstance(email, str):
        abort(400)
    track_id = None
    if kind == "spectator":
        cart = _get_or_create_spectator_cart()
        items = SpectatorCartItem.query.filter_by(cart_id=cart.id).all()
        if not items or any(item.event.event_date < rental_today() for item in items):
            return jsonify(error="The ticket cart is no longer available."), 400
        track_id = items[0].event.track_id
        lines = _spectator_coupon_lines(items)
        if any(item.event.track_id != track_id for item in items):
            return jsonify(error="Check out tickets for one track at a time."), 400
        if any(line.product == "vendor" for line in lines) and account_type != "vendor":
            abort(403)
    else:
        if account_type != "user":
            abort(403)
        if kind == "driver":
            event = db.session.get(Event, body.get("id")) if type(body.get("id")) is int else None
            if not event or event.event_type != "public" or event.event_date < rental_today():
                abort(404)
            track_id = event.track_id
            lines = [CouponLine("driver", max(0, event.driver_price_cents or 0), event_id=event.id)]
        elif kind == "rental":
            slot = db.session.get(PrivateRentalSlot, body.get("id")) if type(body.get("id")) is int else None
            if not slot or not slot.is_active or slot.slot_date < rental_today() or rental_day_is_unavailable(slot):
                abort(404)
            track_id = slot.track_id
            lines = [CouponLine("rental", slot.price_cents)]
        elif kind == "rfid":
            cart = _get_or_create_spectator_cart()
            count = RfidTagCartItem.query.filter_by(cart_id=cart.id).count()
            settings = db.session.get(RfidTagSettings, 1)
            lines = [CouponLine("rfid", max(0, settings.price_cents or 0) if settings else 0, count)]
        else:
            abort(404)

    try:
        quote = coupon_quote(track_id, lines, body.get("code", ""), email)
        response = jsonify(quote.payload())
    except CouponError as exc:
        response = jsonify(error=str(exc)), 400
    db.session.commit()
    return response


def _remember_guest_receipt(order):
    if order.user_id is None and order.vendor_id is None:
        receipt_ids = session.get("spectator_receipt_ids", [])
        session["spectator_receipt_ids"] = [*receipt_ids, order.id][-10:]


@user_bp.route("/spectator/checkout", methods=["GET", "POST"])
def spectator_checkout():
    cart = _get_or_create_spectator_cart()
    items = SpectatorCartItem.query.filter_by(cart_id=cart.id).all()
    if not items:
        flash("Your cart is empty.", "error")
        return redirect(url_for("user.spectator_events"))
    if any(item.event.event_date < date.today() for item in items):
        flash("Remove expired event tickets before checkout.", "error")
        return redirect(url_for("user.spectator_cart"))
    if request.method == "POST":
        event_ids = sorted({item.event_id for item in items})
        Event.query.filter(Event.id.in_(event_ids)).order_by(Event.id.asc()).with_for_update().all()
    subtotal_cents = 0
    rows = []
    for item in items:
        max_qty, availability = _ticket_purchase_limit(item.event, item.ticket_type)
        if max_qty <= 0 or item.quantity > max_qty:
            label = item.ticket_type.name if item.ticket_type else "Tickets"
            remaining_label = availability["remaining"] if availability["remaining"] is not None else max_qty
            flash(
                f"Only {remaining_label} {label} ticket{'s are' if remaining_label != 1 else ' is'} still available. Update your cart to continue.",
                "error",
            )
            return redirect(url_for("user.spectator_cart"))
        unit = item.ticket_type.price_cents if item.ticket_type else 0
        line = unit * item.quantity
        subtotal_cents += line
        rows.append({"item": item, "unit": unit, "line": line})
    has_vendor_tickets = any(
        item.ticket_type and item.ticket_type.ticket_category == "vendor"
        for item in items
    )
    if has_vendor_tickets and (
        not current_user.is_authenticated
        or getattr(current_user, "account_type", None) != "vendor"
    ):
        flash("Sign in with a vendor account to purchase vendor admission.", "error")
        if current_user.is_authenticated:
            return redirect(url_for("user.spectator_cart"))
        return redirect(url_for("auth.user_login", next=url_for("user.spectator_checkout")))
    payment_track = items[0].event.track
    if any(item.event.track_id != payment_track.id for item in items):
        flash("Check out tickets for one track at a time.", "error")
        return redirect(url_for("user.spectator_cart"))
    payment_choices = _configured_payment_choices(payment_track, subtotal_cents)

    form = SpectatorCheckoutForm()
    form.payment_method.choices = payment_choices or [("other", "Coupon required")]
    account_type = getattr(current_user, "account_type", None) if current_user.is_authenticated else None
    if account_type in {"user", "vendor"} and request.method == "GET":
        form.full_name.data = (
            f"{current_user.first_name} {current_user.last_name}".strip()
            if account_type == "user"
            else current_user.full_name
        )
        form.email.data = current_user.email
        form.phone.data = current_user.phone
        if account_type == "vendor":
            form.vendor_business_name.data = current_user.business_name
    if request.method == "GET":
        form.payment_method.data = form.payment_method.choices[0][0]

    form_is_valid = form.validate_on_submit()
    vendor_business_name = (form.vendor_business_name.data or "").strip()
    if request.method == "POST" and form_is_valid and has_vendor_tickets and not vendor_business_name:
        flash("Business name is required for vendor admission.", "error")
        form_is_valid = False

    if form_is_valid:
        user_id = current_user.id if account_type == "user" else None
        vendor_id = current_user.id if account_type == "vendor" else None
        buyer_name = form.full_name.data.strip()
        buyer_email = form.email.data.strip().lower()
        buyer_phone = form.phone.data.strip()
        if user_id:
            buyer_name = f"{current_user.first_name} {current_user.last_name}".strip()
            buyer_email = current_user.email
            buyer_phone = current_user.phone
        elif vendor_id:
            buyer_name = current_user.full_name
            buyer_email = current_user.email
            buyer_phone = current_user.phone
            vendor_business_name = current_user.business_name

        try:
            quote = checkout_discount(
                payment_track.id, _spectator_coupon_lines(items), request.form, buyer_email,
            )
        except CouponError as exc:
            flash(str(exc), "error")
            return redirect(url_for("user.spectator_checkout"))
        subtotal_cents = quote.total_cents
        provider = "other" if quote.coupon and subtotal_cents == 0 else form.payment_method.data
        payment_credentials = _payment_credentials(payment_track, provider)

        order = SpectatorOrder(
            order_number=f"SP-{secrets.token_hex(4).upper()}",
            user_id=user_id,
            vendor_id=vendor_id,
            guest_full_name=buyer_name,
            guest_email=buyer_email,
            guest_phone=buyer_phone,
            vendor_business_name=vendor_business_name if has_vendor_tickets else None,
            payment_method=provider,
            payment_mode=payment_credentials["mode"],
            payment_status="pending",
            status="pending",
            total_cents=subtotal_cents,
        )
        db.session.add(order)
        db.session.flush()
        reserve_coupon(quote, "spectator", order)
        for row, unit in zip(rows, quote.units):
            item = row["item"]
            row["unit"] = unit
            for _ in range(item.quantity):
                db.session.add(
                    SpectatorOrderItem(
                        order_id=order.id,
                        event_id=item.event_id,
                        ticket_type_name=item.ticket_type.name if item.ticket_type else "General Admission",
                        ticket_category=(
                            item.ticket_type.ticket_category
                            if item.ticket_type
                            else "spectator"
                        ),
                        unit_price_cents=row["unit"],
                        quantity=1,
                        line_total_cents=row["unit"],
                        qr_code=generate_ticket_code(),
                    )
                )
        db.session.flush()

        if provider == "stripe" and subtotal_cents > 0 and stripe and payment_credentials["secret_key"] and payment_credentials["webhook_secret"]:
            success_url = url_for("user.spectator_order_success", order_id=order.id, _external=True)
            cancel_url = url_for("user.spectator_checkout", _external=True)
            checkout_session = create_stripe_checkout_session(
                stripe,
                order,
                rows,
                success_url=success_url,
                cancel_url=cancel_url,
                api_key=payment_credentials["secret_key"],
            )
            order.provider_session_id = checkout_session.id
            db.session.commit()
            _remember_guest_receipt(order)
            return redirect(checkout_session.url)

        if provider == "stripe" and subtotal_cents > 0:
            db.session.rollback()
            flash("Stripe payments are not configured for this track yet.", "error")
            return redirect(url_for("user.spectator_checkout"))

        if provider == "paypal" and subtotal_cents > 0:
            if not (
                payment_credentials["public_key"]
                and payment_credentials["secret_key"]
                and payment_credentials["webhook_secret"]
            ):
                db.session.rollback()
                flash("PayPal payments are not configured for this track yet.", "error")
                return redirect(url_for("user.spectator_checkout"))
            try:
                paypal_order, approve_url = create_paypal_order(
                    payment_credentials,
                    subtotal_cents,
                    f"Event tickets - {payment_track.name}",
                    f"spectator:{order.id}",
                    url_for("user.spectator_paypal_return", order_id=order.id, _external=True),
                    url_for("user.spectator_checkout", _external=True),
                    f"spectator-create-{order.id}",
                )
                order.provider_session_id = paypal_order["id"]
                db.session.commit()
                _remember_guest_receipt(order)
                return redirect(approve_url)
            except PayPalError:
                current_app.logger.exception("PayPal spectator checkout creation failed")
                db.session.rollback()
                flash("PayPal could not start checkout. Please try again.", "error")
                return redirect(url_for("user.spectator_checkout"))

        if subtotal_cents > 0:
            db.session.rollback()
            flash("That payment provider cannot confirm online payments yet.", "error")
            return redirect(url_for("user.spectator_checkout"))

        # Free orders do not require an online gateway confirmation.
        order.payment_status = "paid"
        order.status = "recorded"
        mark_order_paid(order)
        use_coupon("spectator", order)
        for row in rows:
            item = row["item"]
            db.session.add(
                SpectatorTicketOrder(
                    event_id=item.event_id,
                    user_id=user_id,
                    vendor_id=vendor_id,
                    buyer_type="vendor" if vendor_id else ("user" if user_id else "guest"),
                    guest_full_name=buyer_name,
                    guest_email=buyer_email,
                    guest_phone=buyer_phone,
                    quantity=item.quantity,
                    payment_method=provider,
                    ticket_category=(
                        item.ticket_type.ticket_category
                        if item.ticket_type
                        else "spectator"
                    ),
                    status="recorded",
                )
            )
            db.session.delete(item)
        db.session.commit()
        _remember_guest_receipt(order)
        _safe_send_email(send_spectator_order_receipt, order)
        flash(f"Order {order.order_number} recorded successfully.", "success")
        return redirect(url_for("user.spectator_order_success", order_id=order.id))

    return render_template(
        "user/spectator_checkout.html",
        form=form,
        rows=rows,
        subtotal_cents=subtotal_cents,
        payment_choices=payment_choices,
        money=_money,
        cart_count=_cart_item_count(cart),
        has_vendor_tickets=has_vendor_tickets,
    )


@user_bp.route("/spectator/order/<int:order_id>")
def spectator_order_success(order_id):
    order = SpectatorOrder.query.get_or_404(order_id)
    account_type = getattr(current_user, "account_type", None)
    if order.vendor_id is not None:
        can_view = account_type == "vendor" and current_user.id == order.vendor_id
    elif order.user_id is not None:
        can_view = account_type == "user" and current_user.id == order.user_id
    else:
        can_view = order.id in session.get("spectator_receipt_ids", [])
    if not can_view:
        abort(404)

    items = SpectatorOrderItem.query.filter_by(order_id=order.id).all()
    response = make_response(render_template("user/spectator_order_success.html", order=order, items=items, money=_money))
    response.cache_control.private = True
    response.cache_control.no_store = True
    return response


@user_bp.route("/payments/stripe/webhook", methods=["POST"])
def stripe_webhook():
    if not stripe:
        return "ignored", 200
    payload = request.data
    sig_header = request.headers.get("Stripe-Signature", "")
    try:
        payload_data = json.loads(payload.decode("utf-8"))
        session_id = ((payload_data.get("data") or {}).get("object") or {}).get("id")
    except Exception:
        session_id = None
    if not session_id:
        return "invalid", 400
    order = SpectatorOrder.query.filter_by(provider_session_id=session_id).first()
    rfid_order = RfidTagOrder.query.filter_by(provider_session_id=session_id).first()
    driver_ticket_order = None
    private_rental_booking = None
    if not order:
        driver_ticket_order = DriverTicketOrder.query.filter_by(provider_session_id=session_id).first()
    if not order and not driver_ticket_order:
        private_rental_booking = PrivateRentalBooking.query.filter_by(
            provider_session_id=session_id, payment_method="stripe",
        ).first()
    if not order and not driver_ticket_order and not private_rental_booking and not rfid_order:
        return "ok", 200
    if rfid_order:
        webhook_secret = _enterprise_payment_credentials(
            "stripe",
            mode=rfid_order.payment_mode,
        )["webhook_secret"]
    elif order:
        payment_track = order.items[0].event.track if order.items else None
        webhook_secret = (
            _payment_credentials(payment_track, "stripe", mode=order.payment_mode)["webhook_secret"]
            if payment_track
            else None
        )
    elif driver_ticket_order:
        webhook_secret = _payment_credentials(
            driver_ticket_order.event.track,
            "stripe",
            mode=driver_ticket_order.payment_mode,
        )["webhook_secret"]
    else:
        webhook_secret = _payment_credentials(
            private_rental_booking.slot.track,
            "stripe",
            mode=private_rental_booking.payment_mode,
        )["webhook_secret"]
    if not webhook_secret:
        return "ignored", 200
    try:
        event = stripe.Webhook.construct_event(
            payload=payload,
            sig_header=sig_header,
            secret=webhook_secret,
        )
    except Exception:
        return "invalid", 400

    if private_rental_booking:
        lock_rental_booking(private_rental_booking)
        if private_rental_booking.payment_status == "canceled":
            return "ok", 200

    if event.get("type") in {"checkout.session.async_payment_failed", "checkout.session.expired"}:
        target = rfid_order or order or driver_ticket_order or private_rental_booking
        if target.payment_status != "paid":
            target.payment_status = "failed"
            if hasattr(target, "status"):
                target.status = "failed"
            release_coupon("rfid" if rfid_order else "spectator" if order else "driver" if driver_ticket_order else "rental", target)
            target.failure_reason = (
                "Stripe payment failed."
                if event.get("type") == "checkout.session.async_payment_failed"
                else "Stripe checkout expired before payment."
            )
            db.session.commit()
        return "ok", 200

    if event.get("type") in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
        session_obj = event["data"]["object"]
        session_id = session_obj.get("id")
        target = rfid_order or order or driver_ticket_order or private_rental_booking
        if target.payment_status == "paid":
            return "ok", 200
        expected_cents = target.total_cents if (order or rfid_order) else target.amount_cents
        if (
            session_obj.get("payment_status") != "paid"
            or session_obj.get("currency", "").lower() != "usd"
            or int(session_obj.get("amount_total") or -1) != int(expected_cents or 0)
        ):
            current_app.logger.warning(
                "Ignored unconfirmed or mismatched Stripe checkout session %s for %s order %s",
                session_id,
                "rfid" if rfid_order else ("spectator" if order else ("driver" if driver_ticket_order else "private rental")),
                target.id,
            )
            return "ok", 200
        if target.payment_status == "canceled":
            current_app.logger.info("Ignored completed checkout for replaced order %s", target.id)
            return "ok", 200
        if order:
            event_ids = sorted({item.event_id for item in order.items})
            Event.query.filter(Event.id.in_(event_ids)).order_by(Event.id.asc()).with_for_update().all()
            db.session.refresh(order, with_for_update=True)
            if order.payment_status == "paid":
                return "ok", 200
            if not spectator_order_fits_capacity(order):
                order.payment_status = "failed"
                order.status = "failed"
                order.failure_reason = "Ticket capacity was reached before payment confirmation."
                db.session.commit()
                return "ok", 200
        elif driver_ticket_order:
            Event.query.filter_by(id=driver_ticket_order.event_id).with_for_update().one()
            db.session.refresh(driver_ticket_order, with_for_update=True)
            if driver_ticket_order.payment_status == "paid":
                return "ok", 200
            if not driver_order_fits_capacity(driver_ticket_order):
                driver_ticket_order.payment_status = "failed"
                driver_ticket_order.status = "failed"
                driver_ticket_order.failure_reason = "Driver capacity was reached before payment confirmation."
                db.session.commit()
                return "ok", 200
        if rfid_order and rfid_order.payment_status != "paid":
            _mark_rfid_tag_order_paid(rfid_order, session_obj.get("payment_intent"))
        elif order and order.payment_status != "paid":
            _finalize_spectator_order(order, transaction_id=session_obj.get("payment_intent"))
        elif driver_ticket_order and driver_ticket_order.payment_status != "paid":
            _finalize_driver_ticket_order(
                driver_ticket_order,
                transaction_id=session_obj.get("payment_intent"),
            )
        elif private_rental_booking and private_rental_booking.payment_status != "paid":
            _finalize_private_rental_booking(
                private_rental_booking,
                transaction_id=session_obj.get("payment_intent"),
            )
    return "ok", 200


@user_bp.route("/payments/paypal/spectator/<int:order_id>/return")
def spectator_paypal_return(order_id):
    order = SpectatorOrder.query.get_or_404(order_id)
    paypal_order_id = request.args.get("token", "").strip()
    if order.payment_method != "paypal" or not paypal_order_id or paypal_order_id != order.provider_session_id:
        flash("PayPal could not confirm this order.", "error")
        return redirect(url_for("user.spectator_checkout"))
    if order.payment_status == "paid":
        return redirect(url_for("user.spectator_order_success", order_id=order.id))
    event_ids = sorted({item.event_id for item in order.items})
    Event.query.filter(Event.id.in_(event_ids)).order_by(Event.id.asc()).with_for_update().all()
    db.session.refresh(order, with_for_update=True)
    if order.payment_status == "paid":
        return redirect(url_for("user.spectator_order_success", order_id=order.id))
    if not spectator_order_fits_capacity(order):
        order.payment_status = "failed"
        order.status = "failed"
        order.failure_reason = "Ticket capacity was reached before PayPal payment approval."
        db.session.commit()
        flash("Those tickets sold out before PayPal approval. Your payment was not captured.", "error")
        return redirect(url_for("user.spectator_order_success", order_id=order.id))
    credentials = _paypal_credentials_for_order(spectator_order=order)
    try:
        guard_coupon_capture("spectator", order)
        captured = capture_paypal_order(
            credentials,
            paypal_order_id,
            f"spectator-capture-{order.id}",
        )
        transaction_id = _validated_paypal_capture(
            paypal_capture_details(captured),
            order.total_cents,
        )
        _finalize_spectator_order(order, transaction_id=transaction_id)
    except CouponError as exc:
        flash(str(exc), "error")
        return redirect(url_for("user.spectator_checkout"))
    except (PayPalError, TypeError, KeyError):
        current_app.logger.exception("PayPal spectator capture failed for order %s", order.id)
        flash("PayPal is still processing this payment. Please check again shortly.", "error")
        return redirect(url_for("user.spectator_order_success", order_id=order.id))
    flash(f"Order {order.order_number} paid successfully.", "success")
    return redirect(url_for("user.spectator_order_success", order_id=order.id))


@user_bp.route("/payments/paypal/driver/<int:order_id>/return")
@login_required
def driver_paypal_return(order_id):
    guard = require_user()
    if guard:
        return guard
    order = DriverTicketOrder.query.filter_by(id=order_id, user_id=current_user.id).first_or_404()
    paypal_order_id = request.args.get("token", "").strip()
    if order.payment_method != "paypal" or not paypal_order_id or paypal_order_id != order.provider_session_id:
        flash("PayPal could not confirm this order.", "error")
        return redirect(url_for("user.driver_event_checkout", event_id=order.event_id))
    if order.payment_status == "canceled":
        flash("That checkout was replaced. Start a new checkout to purchase your ticket.", "error")
        return redirect(url_for("user.event_detail", event_id=order.event_id))
    if order.payment_status != "paid":
        Event.query.filter_by(id=order.event_id).with_for_update().one()
        db.session.refresh(order, with_for_update=True)
        if order.payment_status == "paid":
            flash("Driver ticket paid successfully.", "success")
            return redirect(url_for("user.event_hub", event_id=order.event_id))
        if not driver_order_fits_capacity(order):
            order.payment_status = "failed"
            order.status = "failed"
            order.failure_reason = "Driver capacity was reached before PayPal payment approval."
            db.session.commit()
            flash("Driver tickets sold out before PayPal approval. Your payment was not captured.", "error")
            return redirect(url_for("user.dashboard"))
        credentials = _paypal_credentials_for_order(driver_ticket_order=order)
        try:
            guard_coupon_capture("driver", order)
            captured = capture_paypal_order(
                credentials,
                paypal_order_id,
                f"driver-capture-{order.id}",
            )
            transaction_id = _validated_paypal_capture(
                paypal_capture_details(captured),
                order.amount_cents,
            )
            _finalize_driver_ticket_order(order, transaction_id=transaction_id)
        except CouponError as exc:
            flash(str(exc), "error")
            return redirect(url_for("user.driver_event_checkout", event_id=order.event_id))
        except (PayPalError, TypeError, KeyError):
            current_app.logger.exception("PayPal driver capture failed for order %s", order.id)
            flash("PayPal is still processing this payment. Please check again shortly.", "error")
            return redirect(url_for("user.driver_event_checkout_success", order_id=order.id))
    return redirect(url_for("user.driver_event_checkout_success", order_id=order.id))


@user_bp.route("/payments/paypal/private-rental/<int:booking_id>/return")
@login_required
def private_rental_paypal_return(booking_id):
    guard = require_user()
    if guard:
        return guard
    booking = PrivateRentalBooking.query.filter_by(
        id=booking_id,
        user_id=current_user.id,
    ).first_or_404()
    paypal_order_id = request.args.get("token", "").strip()
    calendar_url = url_for(
        "user.private_rental_calendar",
        track_id=booking.slot.track_id,
        month=booking.slot.slot_date.strftime("%Y-%m"),
        slot=booking.slot_id,
    )
    if (
        booking.payment_method != "paypal"
        or not paypal_order_id
        or paypal_order_id != booking.provider_session_id
    ):
        flash("PayPal could not confirm this private rental.", "error")
        return redirect(calendar_url)
    try:
        if not _capture_private_rental_paypal(booking, paypal_order_id):
            flash(booking.failure_reason or "This rental has not been confirmed.", "error")
            return redirect(calendar_url)
    except CouponError as exc:
        flash(str(exc), "error")
        return redirect(calendar_url)
    except (PayPalError, TypeError, KeyError, ValueError):
        db.session.rollback()
        current_app.logger.exception("PayPal private rental capture failed for booking %s", booking.id)
        flash("PayPal is still processing this private rental payment.", "error")
        return redirect(calendar_url)
    return redirect(url_for("user.private_rental_booking_success", booking_id=booking.id))


@user_bp.route("/payments/paypal/webhook", methods=["POST"])
def paypal_webhook():
    event = request.get_json(silent=True) or {}
    event_type = event.get("event_type", "")
    resource = event.get("resource") or {}
    if event_type == "CHECKOUT.ORDER.APPROVED":
        paypal_order_id = resource.get("id")
    else:
        paypal_order_id = (
            ((resource.get("supplementary_data") or {}).get("related_ids") or {}).get("order_id")
        )
    if not paypal_order_id:
        return "ok", 200

    spectator_order = SpectatorOrder.query.filter_by(
        provider_session_id=paypal_order_id,
        payment_method="paypal",
    ).first()
    driver_ticket_order = None
    private_rental_booking = None
    rfid_order = None
    if not spectator_order:
        driver_ticket_order = DriverTicketOrder.query.filter_by(
            provider_session_id=paypal_order_id,
            payment_method="paypal",
        ).first()
    if not spectator_order and not driver_ticket_order:
        private_rental_booking = PrivateRentalBooking.query.filter_by(
            provider_session_id=paypal_order_id,
            payment_method="paypal",
        ).first()
    if not spectator_order and not driver_ticket_order and not private_rental_booking:
        rfid_order = RfidTagOrder.query.filter_by(
            provider_session_id=paypal_order_id,
            payment_method="paypal",
        ).first()
    if not spectator_order and not driver_ticket_order and not private_rental_booking and not rfid_order:
        return "ok", 200

    if rfid_order:
        credentials = _enterprise_payment_credentials(
            "paypal",
            mode=rfid_order.payment_mode,
        )
    else:
        credentials = _paypal_credentials_for_order(
            spectator_order=spectator_order,
            driver_ticket_order=driver_ticket_order,
            private_rental_booking=private_rental_booking,
        )
    if not credentials or not credentials.get("webhook_secret"):
        return "ignored", 200
    try:
        verified = verify_paypal_webhook_signature(
            credentials,
            credentials["webhook_secret"],
            request.headers,
            event,
        )
    except PayPalError:
        current_app.logger.exception("PayPal webhook verification request failed")
        return "retry", 500
    if not verified:
        return "invalid", 400

    if private_rental_booking:
        lock_rental_booking(private_rental_booking)

    webhook_target = spectator_order or driver_ticket_order or private_rental_booking or rfid_order
    if webhook_target.payment_status == "canceled":
        return "ok", 200
    if webhook_target.payment_status == "paid":
        return "ok", 200

    try:
        if event_type == "CHECKOUT.ORDER.APPROVED":
            if private_rental_booking:
                _capture_private_rental_paypal(private_rental_booking, paypal_order_id)
                return "ok", 200
            target = spectator_order or driver_ticket_order or private_rental_booking or rfid_order
            if target.payment_status == "canceled":
                return "ok", 200
            if spectator_order or driver_ticket_order:
                if spectator_order:
                    event_ids = sorted({item.event_id for item in spectator_order.items})
                    Event.query.filter(Event.id.in_(event_ids)).order_by(Event.id.asc()).with_for_update().all()
                    db.session.refresh(spectator_order, with_for_update=True)
                    if spectator_order.payment_status == "paid":
                        return "ok", 200
                    capacity_available = spectator_order_fits_capacity(spectator_order)
                elif driver_ticket_order:
                    Event.query.filter_by(id=driver_ticket_order.event_id).with_for_update().one()
                    db.session.refresh(driver_ticket_order, with_for_update=True)
                    if driver_ticket_order.payment_status == "paid":
                        return "ok", 200
                    capacity_available = driver_order_fits_capacity(driver_ticket_order)
                if not capacity_available:
                    target.payment_status = "failed"
                    target.status = "failed"
                    target.failure_reason = "Ticket capacity was reached before PayPal payment approval."
                    db.session.commit()
                    return "ok", 200
            guard_coupon_capture(
                "spectator" if spectator_order else "driver" if driver_ticket_order else "rfid",
                spectator_order or driver_ticket_order or rfid_order,
            )
            captured = capture_paypal_order(
                credentials,
                paypal_order_id,
                (
                    f"spectator-capture-{spectator_order.id}"
                    if spectator_order
                    else f"driver-capture-{driver_ticket_order.id}"
                    if driver_ticket_order
                    else f"rfid-capture-{rfid_order.id}"
                ),
            )
            details = paypal_capture_details(captured)
        elif event_type == "PAYMENT.CAPTURE.COMPLETED":
            amount = resource.get("amount") or {}
            details = {
                "status": resource.get("status"),
                "transaction_id": resource.get("id"),
                "currency": amount.get("currency_code"),
                "value": amount.get("value"),
            }
        elif event_type == "PAYMENT.CAPTURE.DENIED":
            target = spectator_order or driver_ticket_order or private_rental_booking or rfid_order
            if target.payment_status != "paid":
                target.payment_status = "failed"
                release_coupon("spectator" if spectator_order else "driver" if driver_ticket_order else "rental" if private_rental_booking else "rfid", target)
                if hasattr(target, "failure_reason"):
                    target.failure_reason = "PayPal declined the payment capture."
                db.session.commit()
            return "ok", 200
        else:
            return "ok", 200

        target = spectator_order or driver_ticket_order or private_rental_booking or rfid_order
        # The browser return and PayPal webhook may capture the same checkout at
        # nearly the same time. Reload before fulfillment so a completed sibling
        # request is treated as success instead of a capacity conflict.
        db.session.refresh(target, with_for_update=True)
        if target.payment_status == "paid":
            return "ok", 200
        if spectator_order:
            event_ids = sorted({item.event_id for item in spectator_order.items})
            Event.query.filter(Event.id.in_(event_ids)).order_by(Event.id.asc()).with_for_update().all()
            if not spectator_order_fits_capacity(spectator_order):
                target.payment_status = "failed"
                target.status = "failed"
                target.failure_reason = "Ticket capacity was reached before payment confirmation."
                db.session.commit()
                return "ok", 200
        elif driver_ticket_order:
            Event.query.filter_by(id=driver_ticket_order.event_id).with_for_update().one()
            if not driver_order_fits_capacity(driver_ticket_order):
                target.payment_status = "failed"
                target.status = "failed"
                target.failure_reason = "Driver capacity was reached before payment confirmation."
                db.session.commit()
                return "ok", 200
        expected_cents = target.total_cents if (spectator_order or rfid_order) else target.amount_cents
        transaction_id = _validated_paypal_capture(details, expected_cents)
        if spectator_order:
            _finalize_spectator_order(spectator_order, transaction_id=transaction_id)
        elif driver_ticket_order:
            _finalize_driver_ticket_order(driver_ticket_order, transaction_id=transaction_id)
        elif private_rental_booking:
            _finalize_private_rental_booking(
                private_rental_booking,
                transaction_id=transaction_id,
            )
        else:
            _mark_rfid_tag_order_paid(rfid_order, transaction_id=transaction_id)
    except CouponError:
        return "ok", 200
    except PayPalError:
        current_app.logger.exception("PayPal webhook processing failed for order %s", paypal_order_id)
        return "retry", 500
    return "ok", 200


@user_bp.route("/events/<int:event_id>/schedule")
@login_required
def event_schedule(event_id):
    guard = require_user()
    if guard:
        return guard
    EventRegistration.query.filter_by(event_id=event_id, user_id=current_user.id).first_or_404()
    return redirect(url_for("user.event_hub", event_id=event_id, _anchor="run-schedule"))


@user_bp.route("/profile")
@login_required
def profile_settings():
    guard = require_user()
    if guard:
        return guard
    waivers = DriverWaiver.query.filter_by(driver_id=current_user.id).all()
    return render_template(
        "user/profile_settings.html",
        waiver_count=len(waivers),
        pending_waiver_count=sum(1 for waiver in waivers if waiver.status not in {"signed", VOIDED_WAIVER}),
        car_count=Car.query.filter_by(user_id=current_user.id).count(),
    )


@user_bp.route("/profile-photo", methods=["POST"])
@login_required
def update_profile_photo():
    guard = require_user()
    if guard:
        return guard

    upload = request.files.get("profile_image")
    if not upload or not getattr(upload, "filename", ""):
        flash("Please select an image to upload.", "error")
        return redirect(url_for("user.profile_settings"))

    ext = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
    if ext not in {"jpg", "jpeg", "png", "webp"}:
        flash("Profile image must be jpg, jpeg, png, or webp.", "error")
        return redirect(url_for("user.profile_settings"))

    upload.filename = secure_filename(upload.filename)
    current_user.profile_image_url = upload_public_image(
        upload,
        bucket=current_app.config["S3_BUCKET"],
        endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
        access_key=current_app.config["S3_ACCESS_KEY"],
        secret_key=current_app.config["S3_SECRET_KEY"],
        key_prefix=f"profiles/{current_user.id}",
    )
    db.session.commit()
    flash("Profile photo updated.", "success")
    return redirect(url_for("user.profile_settings"))


@user_bp.route("/discover")
@login_required
def discover():
    guard = require_user()
    if guard:
        return guard
    q = (request.args.get("q") or "").strip()
    timing = (request.args.get("when") or "all").strip().lower()
    today = date.today()
    subscribed_track_ids = {
        item.track_id
        for item in TrackSubscription.query.filter_by(user_id=current_user.id).all()
    }
    event_query = Event.query.join(Track, Track.id == Event.track_id).filter(
        Event.event_type == "public", Event.event_date >= today
    )
    if timing == "weekend":
        days_until_saturday = (5 - today.weekday()) % 7
        weekend_start = today + timedelta(days=days_until_saturday)
        event_query = event_query.filter(
            Event.event_date >= weekend_start,
            Event.event_date <= weekend_start + timedelta(days=1),
        )
    elif timing == "month":
        event_query = event_query.filter(Event.event_date <= today + timedelta(days=30))
    if q:
        like = f"%{q}%"
        event_query = event_query.filter(
            Event.event_name.ilike(like) | Track.name.ilike(like)
            | Track.city.ilike(like) | Track.state.ilike(like)
        )
    events = event_query.order_by(Event.event_date.asc()).limit(60).all()
    track_query = Track.query
    if q:
        like = f"%{q}%"
        track_query = track_query.filter(
            Track.name.ilike(like) | Track.city.ilike(like) | Track.state.ilike(like)
        )
    tracks = track_query.order_by(Track.name.asc()).limit(40).all()
    upcoming_event_counts = {}
    if tracks:
        upcoming_event_counts = dict(
            db.session.query(Event.track_id, func.count(Event.id)).filter(
                Event.track_id.in_([track.id for track in tracks]),
                Event.event_type == "public",
                Event.event_date >= today,
            ).group_by(Event.track_id).all()
        )
    followed_events = [event for event in events if event.track_id in subscribed_track_ids][:6]
    suggested_events = followed_events or events[:6]
    registrations = {
        registration.event_id
        for registration in EventRegistration.query.filter_by(user_id=current_user.id).all()
    }
    signup_counts = (
        {
            event.id: EventRegistration.query.filter_by(event_id=event.id).count()
            for event in events
        }
        if q else {}
    )
    return render_template(
        "user/discover.html",
        q=q,
        timing=timing,
        events=events,
        tracks=tracks,
        suggested_events=suggested_events,
        subscribed_track_ids=subscribed_track_ids,
        upcoming_event_counts=upcoming_event_counts,
        registrations=registrations,
        signup_counts=signup_counts,
        money=_money,
    )


def _attendee_can_view_event(event, user_id):
    return event.id in event_access_for_driver(user_id, event_id=event.id)


@user_bp.route("/live")
@login_required
def attendee_live_events():
    guard = require_user()
    if guard:
        return guard
    return redirect(url_for("user.dashboard"))


def _attendee_event(event_id):
    event = db.session.get(Event, event_id)
    return event if event and _attendee_can_view_event(event, current_user.id) else None


def _attendee_run_signature(runs):
    return [
        [
            run.id,
            run.status,
            [[participant.id, participant.driver.public_username] for participant in run.participants],
            sum(1 for vote in run.votes if vote.vote == 1),
            sum(1 for vote in run.votes if vote.vote == -1),
            [[video.id, video.status, video.object_key] for video in run.videos],
        ]
        for run in runs
    ]


def _attendee_run_version(runs, voting_enabled):
    # Invalidate fragments already open in browsers from before the username-only display.
    payload = ["public-usernames", bool(voting_enabled), _attendee_run_signature(runs)]
    serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:20]


def _attendee_live_context(event):
    expire_stale_track_states(event.track_id)
    runs = (
        TrackRun.query.options(
            selectinload(TrackRun.participants).selectinload(TrackRunParticipant.car),
            selectinload(TrackRun.participants).selectinload(TrackRunParticipant.driver),
            selectinload(TrackRun.votes),
            selectinload(TrackRun.videos),
        )
        .filter_by(event_id=event.id)
        .order_by(TrackRun.started_at.desc())
        .limit(31)
        .all()
    )
    active_run = next((run for run in runs if run.status == "active"), None)
    completed_runs = [run for run in runs if run.status == "completed"][:30]
    completed_run_ids = [run.id for run in completed_runs]
    shared_run_ids = {
        run_id
        for (run_id,) in db.session.query(SocialPost.track_run_id)
        .filter(
            SocialPost.user_id == current_user.id,
            SocialPost.track_run_id.in_(completed_run_ids),
        )
        .all()
    } if completed_run_ids else set()
    displayed_runs = ([active_run] if active_run else []) + completed_runs
    vote_summary = {
        run.id: {
            "up": sum(1 for vote in run.votes if vote.vote == 1),
            "down": sum(1 for vote in run.votes if vote.vote == -1),
            "mine": next(
                (vote.vote for vote in run.votes if vote.user_id == current_user.id),
                None,
            ),
        }
        for run in displayed_runs
    }
    return {
        "active_run": active_run,
        "completed_runs": completed_runs,
        "shared_run_ids": shared_run_ids,
        "vote_summary": vote_summary,
        "current_version": _attendee_run_version(
            [active_run] if active_run else [], event.run_voting_enabled
        ),
        "history_version": _attendee_run_version(
            completed_runs, event.run_voting_enabled
        ),
        "voting_version": "1" if event.run_voting_enabled else "0",
    }


@user_bp.route("/events/<int:event_id>/live")
@login_required
def attendee_live_track(event_id):
    guard = require_user()
    if guard:
        return guard
    event = _attendee_event(event_id)
    if not event:
        return "Event access requires a paid ticket.", 403
    return redirect(url_for("user.event_hub", event_id=event.id, _anchor="live-track"))


@user_bp.route("/events/<int:event_id>/runs/<int:run_id>/vote", methods=["POST"])
@login_required
def attendee_run_vote(event_id, run_id):
    guard = require_user()
    if guard:
        return guard
    event = _attendee_event(event_id)
    if not event:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"ok": False, "message": "Event access requires a paid ticket."}), 403
        return "Event access requires a paid ticket.", 403
    run = TrackRun.query.filter_by(id=run_id, event_id=event_id).first_or_404()
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    message = ""
    category = "error"
    if not event.run_voting_enabled:
        message = "Run voting is currently disabled for this event."
    elif TrackRunVote.query.filter_by(run_id=run.id, user_id=current_user.id).first():
        message = "You already rated this run."
    else:
        vote_value = request.form.get("vote", type=int)
        if vote_value not in {-1, 1}:
            message = "Choose thumbs up or thumbs down."
        else:
            db.session.add(TrackRunVote(run_id=run.id, user_id=current_user.id, vote=vote_value))
            try:
                db.session.commit()
                message = "Your run rating was recorded."
                category = "success"
            except IntegrityError:
                db.session.rollback()
                message = "You already rated this run."

    if wants_json:
        live_context = _attendee_live_context(event)
        score = live_context["vote_summary"].get(
            run.id,
            {"up": 0, "down": 0, "mine": None},
        )
        return jsonify(
            {
                "ok": category == "success",
                "message": message,
                "run_id": run.id,
                "vote_total": (score.get("up") or 0) + (score.get("down") or 0),
                "controls_html": render_template(
                    "user/_run_vote_controls.html",
                    event=event,
                    rating_run=run,
                    score=score,
                ),
            }
        )

    flash(message, category)
    return redirect(url_for("user.event_hub", event_id=event_id, _anchor="live-track"))


@user_bp.route("/events/<int:event_id>/runs/<int:run_id>/share", methods=["POST"])
@login_required
def attendee_run_share(event_id, run_id):
    guard = require_user()
    if guard:
        return guard
    event = _attendee_event(event_id)
    if not event:
        return "Event access requires a paid ticket.", 403
    if event.event_type == "private":
        return "Private day runs are available to registered attendees.", 403
    run = TrackRun.query.filter_by(
        id=run_id,
        event_id=event.id,
        status="completed",
    ).first_or_404()
    existing = SocialPost.query.filter_by(
        user_id=current_user.id,
        track_run_id=run.id,
    ).first()
    if existing:
        flash("This run is already on your feed.", "info")
    else:
        db.session.add(
            SocialPost(
                user_id=current_user.id,
                event_id=event.id,
                track_run_id=run.id,
                post_type="run_share",
                title=f"Shared Run #{run.id}",
                body=f"{event.event_name} at {event.track.name}",
            )
        )
        try:
            db.session.commit()
            flash("Run shared to My feed.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("This run is already on your feed.", "info")
    return redirect(
        url_for("user.event_hub", event_id=event.id, _anchor="live-track")
    )


@user_bp.route("/events/<int:event_id>/live/state")
@login_required
def attendee_live_state(event_id):
    guard = require_user()
    if guard:
        return guard
    event = _attendee_event(event_id)
    if not event:
        return {"error": "forbidden"}, 403
    live_context = _attendee_live_context(event)
    payload = {
        "current_version": live_context["current_version"],
        "history_version": live_context["history_version"],
        "voting_version": live_context["voting_version"],
    }
    if request.args.get("current") != live_context["current_version"]:
        payload["current_html"] = render_template(
            "user/_live_current_section.html",
            event=event,
            **live_context,
        )
    if request.args.get("history") != live_context["history_version"]:
        payload["history_html"] = render_template(
            "user/_live_history_section.html",
            event=event,
            **live_context,
        )
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


@user_bp.route("/tracks")
@login_required
def tracks_directory():
    guard = require_user()
    if guard:
        return guard
    return redirect(url_for("user.discover", q=(request.args.get("q") or "").strip()))


@user_bp.route("/tracks/<int:track_id>/subscribe", methods=["POST"])
@login_required
def subscribe_track(track_id):
    guard = require_user()
    if guard:
        return guard
    Track.query.get_or_404(track_id)
    existing = TrackSubscription.query.filter_by(track_id=track_id, user_id=current_user.id).first()
    if not existing:
        db.session.add(TrackSubscription(track_id=track_id, user_id=current_user.id))
        track_class = TrackDriverClass.query.filter_by(track_id=track_id, user_id=current_user.id).first()
        if not track_class:
            db.session.add(TrackDriverClass(
                track_id=track_id, user_id=current_user.id,
                driver_class=_default_track_class_name(track_id),
            ))
        db.session.commit()
        flash("Track subscribed.", "success")
    return redirect(url_for("user.discover"))


@user_bp.route("/tracks/<int:track_id>/unsubscribe", methods=["POST"])
@login_required
def unsubscribe_track(track_id):
    guard = require_user()
    if guard:
        return guard
    existing = TrackSubscription.query.filter_by(track_id=track_id, user_id=current_user.id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        flash("Track unsubscribed.", "success")
    return redirect(url_for("user.discover"))


@user_bp.route("/community")
@login_required
def community():
    guard = require_user()
    if guard:
        return guard
    if current_user.community_suspended_at:
        flash(
            "Community access has been restricted. Contact support if you believe this is a mistake.",
            "error",
        )
        return redirect(url_for("user.dashboard"))
    block_rows = UserBlock.query.filter(
        or_(
            UserBlock.blocker_user_id == current_user.id,
            UserBlock.blocked_user_id == current_user.id,
        )
    ).all()
    blocked_user_ids = {
        row.blocked_user_id
        if row.blocker_user_id == current_user.id
        else row.blocker_user_id
        for row in block_rows
    }
    connection_rows = (
        DriverConnection.query.filter(
            or_(
                DriverConnection.user_one_id == current_user.id,
                DriverConnection.user_two_id == current_user.id,
            )
        )
        .order_by(DriverConnection.updated_at.desc())
        .all()
    )
    connection_rows = [
        row
        for row in connection_rows
        if (
            row.user_two_id if row.user_one_id == current_user.id else row.user_one_id
        ) not in blocked_user_ids
    ]
    connection_counterpart_ids = {
        row.user_two_id if row.user_one_id == current_user.id else row.user_one_id
        for row in connection_rows
    }
    connection_user_ids = {
        row.user_two_id if row.user_one_id == current_user.id else row.user_one_id
        for row in connection_rows
        if row.status == "accepted"
    }
    circle_user_ids = connection_user_ids | {current_user.id}
    circle_users = {
        user.id: user
        for user in User.query.filter(
            User.id.in_(circle_user_ids | connection_counterpart_ids),
            User.deleted_at.is_(None),
            User.community_suspended_at.is_(None),
        ).all()
    }
    connections = [
        {
            "connection": row,
            "user": circle_users.get(
                row.user_two_id if row.user_one_id == current_user.id else row.user_one_id
            ),
        }
        for row in connection_rows
        if row.status == "accepted"
    ]
    received_requests = [
        {
            "connection": row,
            "user": circle_users.get(row.requested_by_user_id),
        }
        for row in connection_rows
        if row.status == "pending" and row.requested_by_user_id != current_user.id
    ]
    sent_requests = [
        {
            "connection": row,
            "user": circle_users.get(
                row.user_two_id if row.user_one_id == current_user.id else row.user_one_id
            ),
        }
        for row in connection_rows
        if row.status == "pending" and row.requested_by_user_id == current_user.id
    ]

    visible_author_ids = circle_user_ids & circle_users.keys()
    post_query = SocialPost.query.filter(SocialPost.user_id.in_(visible_author_ids), visible_community_run_posts())
    before_id = request.args.get("before", type=int)
    if before_id is not None:
        boundary = post_query.filter(SocialPost.id == before_id).first()
        if boundary is None:
            return redirect(url_for("user.community"))
        # A stable boundary keeps new arrivals from duplicating older-page posts.
        post_query = post_query.filter(or_(
            SocialPost.created_at < boundary.created_at,
            (SocialPost.created_at == boundary.created_at) & (SocialPost.id < boundary.id),
        ))
    page_posts = post_query.order_by(SocialPost.created_at.desc(), SocialPost.id.desc()).limit(21).all()
    posts = page_posts[:20]
    older_before_id = posts[-1].id if len(page_posts) > 20 else None
    visible_comments_by_post = {
        post.id: sorted(
            (comment for comment in post.comments if comment.user_id in visible_author_ids),
            key=lambda comment: (comment.created_at, comment.id),
        )
        for post in posts
    }
    events = (
        Event.query.filter(
            Event.event_type == "public",
            Event.event_date >= date.today(),
        )
        .order_by(Event.event_date.asc())
        .limit(24)
        .all()
    )
    event_signup_counts = {
        event.id: EventRegistration.query.filter_by(event_id=event.id).count() for event in events
    }
    driver_availability_by_event = {
        event.id: ticket_availability(event, "driver") for event in events
    }
    connected_or_pending_ids = connection_counterpart_ids
    suggestion_reasons = {}
    my_event_ids = {
        event_id
        for (event_id,) in db.session.query(EventRegistration.event_id)
        .filter(EventRegistration.user_id == current_user.id)
        .all()
    }
    if my_event_ids:
        shared_event_rows = (
            db.session.query(EventRegistration.user_id, Event.event_name)
            .join(Event, Event.id == EventRegistration.event_id)
            .filter(
                EventRegistration.event_id.in_(my_event_ids),
                EventRegistration.user_id != current_user.id,
            )
            .order_by(Event.event_date.desc())
            .all()
        )
        for user_id, event_name in shared_event_rows:
            suggestion_reasons.setdefault(user_id, f"Shared event: {event_name}")
    my_track_ids = {
        track_id
        for (track_id,) in db.session.query(TrackSubscription.track_id)
        .filter(TrackSubscription.user_id == current_user.id)
        .all()
    }
    if my_track_ids:
        shared_track_rows = (
            db.session.query(TrackSubscription.user_id, Track.name)
            .join(Track, Track.id == TrackSubscription.track_id)
            .filter(
                TrackSubscription.track_id.in_(my_track_ids),
                TrackSubscription.user_id != current_user.id,
            )
            .order_by(Track.name.asc())
            .all()
        )
        for user_id, track_name in shared_track_rows:
            suggestion_reasons.setdefault(user_id, f"Also follows {track_name}")
    people_query = (request.args.get("people") or "").strip()[:50]
    if people_query:
        suggestion_users = (
            User.query.filter(
                User.username.ilike(f"%{people_query}%"),
                User.id.notin_(connected_or_pending_ids | {current_user.id}),
                User.id.notin_(blocked_user_ids or {-1}),
                User.deleted_at.is_(None),
            )
            .order_by(User.username.asc())
            .limit(6)
            .all()
        )
        connection_suggestions = [
            {"user": user, "reason": "Username match"} for user in suggestion_users
        ]
    else:
        suggestion_ids = (
            set(suggestion_reasons)
            - connected_or_pending_ids
            - blocked_user_ids
            - {current_user.id}
        )
        suggestion_users = (
            User.query.filter(User.id.in_(suggestion_ids))
            .order_by(User.username.asc(), User.first_name.asc())
            .limit(6)
            .all()
            if suggestion_ids
            else []
        )
        connection_suggestions = [
            {"user": user, "reason": suggestion_reasons.get(user.id, "Shared track activity")}
            for user in suggestion_users
        ]
    comment_form = SocialCommentForm()
    return render_template(
        "user/community.html",
        posts=posts,
        older_before_id=older_before_id,
        viewing_older=before_id is not None,
        connections=connections,
        received_requests=received_requests,
        sent_requests=sent_requests,
        connection_suggestions=connection_suggestions,
        people_query=people_query,
        visible_comments_by_post=visible_comments_by_post,
        events=events,
        event_signup_counts=event_signup_counts,
        driver_availability_by_event=driver_availability_by_event,
        comment_form=comment_form,
    )


def _driver_connection_pair(first_user_id, second_user_id):
    return min(first_user_id, second_user_id), max(first_user_id, second_user_id)


@user_bp.route("/community/connections/<int:user_id>", methods=["POST"])
@login_required
def community_connection_request(user_id):
    guard = require_user()
    if guard:
        return guard
    other_user = User.query.get_or_404(user_id)
    if other_user.id == current_user.id:
        flash("You cannot connect with yourself.", "error")
        return redirect(url_for("user.community"))
    if UserBlock.query.filter(
        or_(
            (UserBlock.blocker_user_id == current_user.id)
            & (UserBlock.blocked_user_id == other_user.id),
            (UserBlock.blocker_user_id == other_user.id)
            & (UserBlock.blocked_user_id == current_user.id),
        )
    ).first():
        flash("This driver is not available for connections.", "error")
        return redirect(url_for("user.community"))
    user_one_id, user_two_id = _driver_connection_pair(current_user.id, other_user.id)
    existing = DriverConnection.query.filter_by(
        user_one_id=user_one_id,
        user_two_id=user_two_id,
    ).first()
    if existing:
        if existing.status == "accepted":
            flash("You are already connected.", "info")
        elif existing.requested_by_user_id == current_user.id:
            flash("Your connection request is already pending.", "info")
        else:
            existing.status = "accepted"
            existing.updated_at = datetime.utcnow()
            db.session.commit()
            other_handle = other_user.username or f"driver{other_user.id}"
            flash(f"You are now connected with @{other_handle}.", "success")
        return redirect(url_for("user.community"))
    db.session.add(
        DriverConnection(
            user_one_id=user_one_id,
            user_two_id=user_two_id,
            requested_by_user_id=current_user.id,
            status="pending",
        )
    )
    db.session.commit()
    flash("Connection request sent.", "success")
    return redirect(url_for("user.community"))


@user_bp.route("/community/connections/<int:connection_id>/accept", methods=["POST"])
@login_required
def community_connection_accept(connection_id):
    guard = require_user()
    if guard:
        return guard
    connection = DriverConnection.query.get_or_404(connection_id)
    participant_ids = {connection.user_one_id, connection.user_two_id}
    if (
        current_user.id not in participant_ids
        or connection.status != "pending"
        or connection.requested_by_user_id == current_user.id
    ):
        return "Connection not found", 404
    connection.status = "accepted"
    connection.updated_at = datetime.utcnow()
    db.session.commit()
    flash("Connection accepted.", "success")
    return redirect(url_for("user.community"))


@user_bp.route("/community/connections/<int:connection_id>/remove", methods=["POST"])
@login_required
def community_connection_remove(connection_id):
    guard = require_user()
    if guard:
        return guard
    connection = DriverConnection.query.get_or_404(connection_id)
    if current_user.id not in {connection.user_one_id, connection.user_two_id}:
        return "Connection not found", 404
    was_connected = connection.status == "accepted"
    db.session.delete(connection)
    db.session.commit()
    flash("Connection removed." if was_connected else "Connection request removed.", "success")
    return redirect(url_for("user.community"))


@user_bp.route("/community/posts", methods=["POST"])
@login_required
def community_post_create():
    guard = require_user()
    if guard:
        return guard
    if current_user.community_suspended_at:
        return "Community access is restricted", 403
    body = (request.form.get("body") or "").strip()
    upload = request.files.get("image")
    has_upload = bool(upload and getattr(upload, "filename", ""))
    if not body and not has_upload:
        flash("Write something or add a photo before posting.", "error")
    elif len(body) > 600:
        flash("Community posts must be 600 characters or fewer.", "error")
    elif community_text_error(body):
        flash(community_text_error(body), "error")
    else:
        image_url = None
        if has_upload:
            ext = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
            if ext not in {"jpg", "jpeg", "png", "webp"}:
                flash("Community photos must be jpg, jpeg, png, or webp.", "error")
                return redirect(url_for("user.community"))
            upload.filename = secure_filename(upload.filename)
            image_url = upload_public_image(
                upload,
                bucket=current_app.config["S3_BUCKET"],
                endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
                access_key=current_app.config["S3_ACCESS_KEY"],
                secret_key=current_app.config["S3_SECRET_KEY"],
                key_prefix=f"community/{current_user.id}",
            )
        post = SocialPost(
            user_id=current_user.id,
            post_type="driver_update",
            title="Shared a photo" if image_url else "Shared an update",
            body=body or None,
            image_url=image_url,
        )
        db.session.add(post)
        db.session.commit()
        flash("Your update is live.", "success")
        return redirect(url_for("user.community", _anchor=f"post-{post.id}"))
    return redirect(url_for("user.community"))


@user_bp.route("/cars/new", methods=["GET", "POST"])
@login_required
def car_new():
    guard = require_user()
    if guard:
        return guard
    form = CarForm()
    if form.validate_on_submit():
        if not form.car_year.data.isdigit():
            flash("Car year must be numeric.", "error")
            return render_template("user/car_form.html", form=form, title="Add Car", car=None)
        car = Car(
            user_id=current_user.id,
            make=form.make.data.strip(),
            model=form.model.data.strip(),
            car_year=int(form.car_year.data),
            color=form.color.data.strip() if form.color.data else None,
            static_qr_code=_generate_car_qr_code(),
        )
        upload = form.image.data
        if upload and getattr(upload, "filename", ""):
            upload.filename = secure_filename(upload.filename)
            car.image_url = upload_public_image(
            upload,
            bucket=current_app.config["S3_BUCKET"],
                endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
                access_key=current_app.config["S3_ACCESS_KEY"],
                secret_key=current_app.config["S3_SECRET_KEY"],
                key_prefix=f"cars/{current_user.id}",
            )
        db.session.add(car)
        db.session.commit()
        post = SocialPost(
            user_id=current_user.id,
            post_type="car_spotlight",
            title=f"@{current_user.username} added a car",
            body=f"{car.car_year} {car.make} {car.model}" + (f" ({car.color})" if car.color else ""),
        )
        db.session.add(post)
        db.session.commit()
        flash("Car added.", "success")
        invitation_id = request.args.get("invitation", type=int)
        if invitation_id and private_rental_for_invited_driver(invitation_id, current_user.id):
            return redirect(url_for("user.private_rental_account_invite", event_id=invitation_id))
        invite_token = request.args.get("invite", "")
        if invite_token and private_rental_event_for_invite(invite_token):
            return redirect(url_for("user.private_rental_invite", token=invite_token))
        rental_slot_id = request.args.get("rental_slot", type=int)
        slot = db.session.get(PrivateRentalSlot, rental_slot_id) if rental_slot_id else None
        if slot and slot.is_active and slot.slot_date >= rental_today():
            return redirect(url_for("user.private_rental_calendar", track_id=slot.track_id,
                                    month=slot.slot_date.strftime("%Y-%m"), slot=slot.id))
        return redirect(url_for("user.dashboard"))
    return render_template("user/car_form.html", form=form, title="Add Car", car=None)


@user_bp.route("/cars/<int:car_id>/edit", methods=["GET", "POST"])
@login_required
def car_edit(car_id):
    guard = require_user()
    if guard:
        return guard
    car = Car.query.filter_by(id=car_id, user_id=current_user.id).first_or_404()
    form = CarForm(obj=car)
    if form.validate_on_submit():
        if not form.car_year.data.isdigit():
            flash("Car year must be numeric.", "error")
            return render_template("user/car_form.html", form=form, title="Edit Car", car=car)
        car.make = form.make.data.strip()
        car.model = form.model.data.strip()
        car.car_year = int(form.car_year.data)
        car.color = form.color.data.strip() if form.color.data else None
        upload = form.image.data
        if upload and getattr(upload, "filename", ""):
            upload.filename = secure_filename(upload.filename)
            car.image_url = upload_public_image(
            upload,
            bucket=current_app.config["S3_BUCKET"],
                endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
                access_key=current_app.config["S3_ACCESS_KEY"],
                secret_key=current_app.config["S3_SECRET_KEY"],
                key_prefix=f"cars/{current_user.id}",
            )
        db.session.commit()
        flash("Car updated.", "success")
        return redirect(url_for("user.dashboard"))
    return render_template("user/car_form.html", form=form, title="Edit Car", car=car)


@user_bp.route("/cars/<int:car_id>/delete", methods=["POST"])
@login_required
def car_delete(car_id):
    guard = require_user()
    if guard:
        return guard
    car = Car.query.filter_by(id=car_id, user_id=current_user.id).first_or_404()
    in_use = EventRegistration.query.filter_by(car_id=car.id).first()
    rental_in_use = PrivateRentalBooking.query.filter(
        PrivateRentalBooking.car_id == car.id,
        PrivateRentalBooking.status.in_(("pending", "confirmed")),
    ).first()
    if in_use or rental_in_use:
        flash("Car cannot be deleted while used in an event signup or private rental.", "error")
        return redirect(url_for("user.dashboard"))
    db.session.delete(car)
    db.session.commit()
    flash("Car deleted.", "success")
    return redirect(url_for("user.dashboard"))


@user_bp.route("/events/<int:event_id>/signup", methods=["POST"])
@login_required
def signup_event(event_id):
    guard = require_user()
    if guard:
        return guard
    event = Event.query.get_or_404(event_id)
    if event.event_type == "private":
        flash("Private rental attendance is managed by the renter and track office.", "error")
        return redirect(url_for("user.dashboard"))
    if event.event_date < date.today():
        flash("Cannot sign up for past events.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    if driver_already_has_ticket(event.id, current_user.id):
        flash("You already have a driver ticket for this event. Each driver may purchase only one.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    availability = ticket_availability(event, "driver")
    if availability["sold_out"]:
        flash("Driver tickets are sold out for this event.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))

    form = EventSignupForm()
    cars = Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
    form.car_id.choices = [(car.id, f"{car.car_year} {car.make} {car.model}") for car in cars]
    if not cars:
        flash("Add a car before signing up.", "error")
        return redirect(url_for("user.car_new"))
    if form.validate_on_submit():
        selected_car = Car.query.filter_by(id=form.car_id.data, user_id=current_user.id).first()
        if not selected_car:
            flash("Invalid car selected.", "error")
            return redirect(url_for("user.event_detail", event_id=event.id))
        session[f"driver_checkout_car_{event.id}"] = selected_car.id
        return redirect(url_for("user.driver_event_checkout", event_id=event.id))
    else:
        flash("Please choose a valid car.", "error")
    return redirect(url_for("user.event_detail", event_id=event.id))


@user_bp.route("/events/<int:event_id>/driver-checkout", methods=["GET", "POST"])
@login_required
def driver_event_checkout(event_id):
    guard = require_user()
    if guard:
        return guard
    event = Event.query.get_or_404(event_id)
    if event.event_type == "private":
        flash("Private rentals do not use individual driver checkout.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    if event.event_date < date.today():
        flash("Cannot sign up for past events.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    if request.method == "POST":
        event = Event.query.filter_by(id=event.id).with_for_update().one()
    if driver_already_has_ticket(event.id, current_user.id):
        flash("You already have a driver ticket for this event. Each driver may purchase only one.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    availability = ticket_availability(event, "driver")
    if availability["sold_out"]:
        flash("Driver tickets are sold out for this event.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))

    cars = Car.query.filter_by(user_id=current_user.id).order_by(Car.created_at.desc()).all()
    if not cars:
        flash("Add a vehicle before purchasing a driver ticket.", "error")
        return redirect(url_for("user.car_new"))

    driver_amount_cents = max(0, event.driver_price_cents or 0)
    payment_choices = _configured_payment_choices(event.track, driver_amount_cents)

    form = DriverCheckoutForm()
    form.car_id.choices = [(car.id, f"{car.car_year} {car.make} {car.model}") for car in cars]
    form.payment_method.choices = payment_choices or [("other", "Coupon required")]
    if request.method == "GET":
        form.full_name.data = f"{current_user.first_name} {current_user.last_name}".strip()
        form.email.data = current_user.email
        form.phone.data = current_user.phone
        form.payment_method.data = form.payment_method.choices[0][0]
        saved_car_id = session.get(f"driver_checkout_car_{event.id}")
        form.car_id.data = saved_car_id if saved_car_id in {car.id for car in cars} else cars[0].id

    if form.validate_on_submit():
        selected_car = Car.query.filter_by(id=form.car_id.data, user_id=current_user.id).first()
        if not selected_car:
            flash("Please choose a vehicle from your garage.", "error")
            return redirect(url_for("user.driver_event_checkout", event_id=event.id))
        session[f"driver_checkout_car_{event.id}"] = selected_car.id
        if driver_already_has_ticket(event.id, current_user.id):
            flash("You already have a driver ticket for this event. Each driver may purchase only one.", "error")
            return redirect(url_for("user.event_detail", event_id=event.id))
        availability = ticket_availability(event, "driver")
        if availability["sold_out"]:
            flash("The final driver ticket was just purchased. This event is now sold out for drivers.", "error")
            return redirect(url_for("user.event_detail", event_id=event.id))
        stale_orders = DriverTicketOrder.query.filter_by(
            event_id=event.id,
            user_id=current_user.id,
            payment_status="pending",
        ).all()
        try:
            for stale_order in stale_orders:
                cancel_coupon_checkout("driver", stale_order)
            quote = checkout_discount(
                event.track_id, [CouponLine("driver", driver_amount_cents, event_id=event.id)],
                request.form, current_user.email,
            )
        except CouponError as exc:
            db.session.rollback()
            flash(str(exc), "error")
            return redirect(url_for("user.driver_event_checkout", event_id=event.id))
        driver_amount_cents = quote.total_cents
        if quote.coupon and driver_amount_cents == 0:
            form.payment_method.data = "other"
        payment_credentials = _payment_credentials(event.track, form.payment_method.data)
        for stale_order in stale_orders:
            stale_order.payment_status = "canceled"
            stale_order.status = "canceled"
            stale_order.failure_reason = "Replaced by a new checkout attempt."
        driver_ticket_order = DriverTicketOrder(
            event_id=event.id,
            user_id=current_user.id,
            car_id=selected_car.id,
            amount_cents=driver_amount_cents,
            payment_method=form.payment_method.data,
            payment_mode=payment_credentials["mode"],
            payment_status="pending",
            status="pending",
        )
        db.session.add(driver_ticket_order)
        db.session.flush()
        reserve_coupon(quote, "driver", driver_ticket_order)

        if form.payment_method.data == "stripe" and driver_amount_cents > 0 and stripe and payment_credentials["secret_key"] and payment_credentials["webhook_secret"]:
            checkout_session = create_driver_stripe_checkout_session(
                stripe,
                driver_ticket_order,
                success_url=url_for(
                    "user.driver_event_checkout_success",
                    order_id=driver_ticket_order.id,
                    _external=True,
                ),
                cancel_url=url_for("user.driver_event_checkout", event_id=event.id, _external=True),
                api_key=payment_credentials["secret_key"],
            )
            driver_ticket_order.provider_session_id = checkout_session.id
            db.session.commit()
            return redirect(checkout_session.url)

        if form.payment_method.data == "stripe" and driver_amount_cents > 0:
            db.session.rollback()
            flash("Stripe payments are not configured for this track yet.", "error")
            return redirect(url_for("user.driver_event_checkout", event_id=event.id))

        if form.payment_method.data == "paypal" and driver_amount_cents > 0:
            if not (
                payment_credentials["public_key"]
                and payment_credentials["secret_key"]
                and payment_credentials["webhook_secret"]
            ):
                db.session.rollback()
                flash("PayPal payments are not configured for this track yet.", "error")
                return redirect(url_for("user.driver_event_checkout", event_id=event.id))
            try:
                paypal_order, approve_url = create_paypal_order(
                    payment_credentials,
                    driver_amount_cents,
                    f"Driver ticket - {event.event_name}",
                    f"driver:{driver_ticket_order.id}",
                    url_for(
                        "user.driver_paypal_return",
                        order_id=driver_ticket_order.id,
                        _external=True,
                    ),
                    url_for("user.driver_event_checkout", event_id=event.id, _external=True),
                    f"driver-create-{driver_ticket_order.id}",
                )
                driver_ticket_order.provider_session_id = paypal_order["id"]
                db.session.commit()
                return redirect(approve_url)
            except PayPalError:
                current_app.logger.exception("PayPal driver checkout creation failed")
                db.session.rollback()
                flash("PayPal could not start checkout. Please try again.", "error")
                return redirect(url_for("user.driver_event_checkout", event_id=event.id))

        if driver_amount_cents > 0:
            db.session.rollback()
            flash("That payment provider cannot confirm online payments yet.", "error")
            return redirect(url_for("user.driver_event_checkout", event_id=event.id))

        needs_waiver_action, created_waiver_id = _finalize_driver_ticket_order(driver_ticket_order)
        session.pop(f"driver_checkout_car_{event.id}", None)
        if needs_waiver_action and created_waiver_id:
            flash("Ticket purchased. You can sign the waiver now or come back to it later.", "success")
        else:
            flash("Ticket purchased. Waiver on file. Next step: check-in.", "success")
        return redirect(url_for("user.event_hub", event_id=event.id))

    return render_template(
        "user/driver_event_checkout.html",
        form=form,
        event=event,
        amount_cents=driver_amount_cents,
        payment_choices=payment_choices,
        availability=availability,
    )


@user_bp.route("/driver/orders/<int:order_id>/success")
@login_required
def driver_event_checkout_success(order_id):
    guard = require_user()
    if guard:
        return guard
    driver_ticket_order = DriverTicketOrder.query.filter_by(
        id=order_id,
        user_id=current_user.id,
    ).first_or_404()
    session.pop(f"driver_checkout_car_{driver_ticket_order.event_id}", None)
    if driver_ticket_order.payment_status != "paid":
        flash("Payment is processing. Your signup will unlock as soon as payment is confirmed.", "success")
        return redirect(url_for("user.event_detail", event_id=driver_ticket_order.event_id))

    needs_waiver_action, created_waiver_id = _create_driver_post_purchase_steps(driver_ticket_order)
    db.session.commit()
    if needs_waiver_action and created_waiver_id:
        flash("Ticket purchased. You can sign the waiver now or come back to it later.", "success")
    else:
        flash("Ticket purchased. Waiver on file. Next step: check-in.", "success")
    return redirect(url_for("user.event_hub", event_id=driver_ticket_order.event_id))


@user_bp.route("/events/<int:event_id>/cancel", methods=["POST"])
@login_required
def cancel_signup(event_id):
    guard = require_user()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id).with_for_update().first_or_404()
    reg = EventRegistration.query.filter_by(event_id=event_id, user_id=current_user.id).with_for_update().first_or_404()
    if event.event_type == "private" and (event.private_owner_user_id == current_user.id or reg.checked_in_at):
        flash("Contact the track office to change this private day registration.", "error")
        return redirect(url_for("user.event_detail", event_id=event.id))
    post = SocialPost.query.filter_by(event_registration_id=reg.id).first()
    if post:
        db.session.delete(post)
    db.session.delete(reg)
    db.session.commit()
    flash("Signup canceled.", "success")
    return redirect(url_for("user.dashboard"))


@user_bp.route("/community/posts/<int:post_id>/comment", methods=["POST"])
@login_required
def add_comment(post_id):
    guard = require_user()
    if guard:
        return guard
    if current_user.community_suspended_at:
        return "Community access is restricted", 403
    post = SocialPost.query.filter(SocialPost.id == post_id, visible_community_run_posts()).first_or_404()
    if post.author.deleted_at or post.author.community_suspended_at:
        return "Post not found", 404
    if post.user_id != current_user.id:
        if UserBlock.query.filter(or_(
            (UserBlock.blocker_user_id == current_user.id) & (UserBlock.blocked_user_id == post.user_id),
            (UserBlock.blocker_user_id == post.user_id) & (UserBlock.blocked_user_id == current_user.id),
        )).first():
            return "Post not found", 404
        user_one_id, user_two_id = _driver_connection_pair(current_user.id, post.user_id)
        connection = DriverConnection.query.filter_by(
            user_one_id=user_one_id,
            user_two_id=user_two_id,
            status="accepted",
        ).first()
        if not connection:
            return "Post not found", 404
    form = SocialCommentForm()
    if form.validate_on_submit():
        moderation_error = community_text_error(form.body.data)
        if moderation_error:
            flash(moderation_error, "error")
            return redirect(url_for("user.community"))
        comment = SocialComment(
            post_id=post.id,
            user_id=current_user.id,
            body=form.body.data.strip(),
        )
        db.session.add(comment)
        db.session.commit()
        flash("Comment added.", "success")
    else:
        flash("Comment is required.", "error")
    return redirect(url_for("user.community"))
