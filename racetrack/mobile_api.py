"""Versioned JSON API for the Track Ops iOS and Android applications."""

import base64
import binascii
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
import hashlib
from io import BytesIO
import json
import re
import requests
import secrets
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, current_app, g, jsonify, make_response, redirect, request, url_for
from flask_login import login_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import selectinload
from urllib.parse import urlencode, urlsplit
from werkzeug.datastructures import FileStorage
from werkzeug.security import check_password_hash, generate_password_hash

from .models import (
    Car,
    CameraDevice,
    CommunityGroupMember,
    CommunityReport,
    DriverClassChange,
    DriverConnection,
    DriverNote,
    DriverTicketOrder,
    Employee,
    EnterpriseAdmin,
    Event,
    EventClassSlot,
    EventLineupLane,
    EventRegistration,
    Inspection,
    InspectionItem,
    InspectionRule,
    MobileRefreshToken,
    MobileSocialAuthCode,
    PasswordResetRequest,
    PrivateRentalBooking,
    PrivateRentalSlot,
    RfidTag,
    RfidTagOrder,
    RfidTagOrderItem,
    RfidTagSettings,
    ScannerDevice,
    ScannerObservation,
    SocialComment,
    SocialPost,
    SocialReaction,
    SocialShare,
    SocialLoginIdentity,
    SpectatorOrder,
    SpectatorOrderItem,
    SpectatorTicketType,
    Track,
    TrackCarStatus,
    TrackDriverClass,
    TrackDriverClassOption,
    TrackEmailTemplate,
    TrackPaymentMethod,
    TrackWaiverTemplate,
    TrackLayout,
    TrackRun,
    TrackRunParticipant,
    TrackSubscription,
    User,
    UserBlock,
    VendorAccount,
    db,
)
from .services.capacity_service import (
    driver_already_has_ticket,
    driver_order_fits_capacity,
    spectator_order_fits_capacity,
    ticket_availability,
)
from .services.email_service import (
    decrypt_secret,
    encrypt_secret,
    send_admin_login_email,
    send_driver_purchase_receipt,
    send_employee_login_email,
    send_private_rental_confirmation,
    send_email,
    send_spectator_order_receipt,
    send_user_login_email,
    send_vendor_login_email,
)
from .services.order_service import load_order_rows, summarize_orders
from .services.coupon_service import (
    CouponError, CouponLine, cancel_coupon_checkout, checkout_discount, coupon_dashboard,
    coupon_quote, create_coupon, guard_coupon_capture, reserve_coupon, revoke_coupon,
    save_coupon_checkout_url, use_coupon,
)
from .services.payment_service import (
    PayPalError,
    capture_paypal_order,
    create_driver_stripe_checkout_session,
    create_paypal_order,
    create_rfid_stripe_checkout_session,
    create_spectator_order_stripe_checkout_session,
    effective_payment_status,
    get_paypal_order,
    payment_is_confirmed,
    paypal_capture_details,
)
from .services.ticket_service import (
    ensure_order_ticket_codes,
    generate_ticket_code,
    normalize_ticket_code,
    ticket_verification_url,
)
from .services.event_access_service import (
    EventAccess, driver_event_checklist, event_access_for_driver, registration_inspection_status,
)
from .services.wallet_service import wallet_links_for_ticket
from .services.run_service import active_run_ids, expire_stale_track_states, visible_community_run_posts
from .services.track_time import event_has_ended
from .services.run_vote_service import record_run_vote, run_vote_summary
from .services.rental_calendar_service import (
    RentalScheduleApprovalRequired, create_private_opening, customer_rental_slots, lock_rental_track,
    office_rental_booking, prepare_public_event_date, refresh_rental_calendar, rental_date, reopen_rental_dates,
    rental_day_is_unavailable, rental_policy_payload, rental_today, reschedule_private_day, save_rental_override, save_rental_policy,
    save_rental_schedule,
)
from .services.rental_operations_service import (
    can_refund_rental, notify_private_day_move, refund_private_day, rental_refund_payload,
)
from .services.rental_service import (
    MAX_RENTAL_BATCH_DAYS,
    RentalInviteError,
    active_bookings_by_slot,
    booking_is_active,
    confirmed_private_rental,
    create_rental_hold,
    event_conflicts_with_rental_slot,
    lock_rental_booking,
    private_rental_event_for_invite,
    private_rental_invite_url,
    publish_rental_availability,
    rental_invite_open,
    rental_month_context,
)
from .services.rental_invite_service import (
    find_private_rental_guests,
    hosted_private_rental,
    mark_private_invite_read,
    private_invite_notifications,
    private_rental_for_invited_driver,
    private_rental_guest_list,
    update_private_day_details,
    received_private_rental_invites,
    send_private_rental_invitations,
    unread_private_invites,
)
from .services.gate_service import (
    GateError, driver_gate_order, driver_gate_state, driver_gate_ticket, gate_event, gate_events,
    gate_history_date, gate_ticket_lookup, spectator_gate_state, spectator_gate_ticket,
)
from .services.waiver_service import (
    WAIVER_REPLACEMENT_WARNING, EventWaiverChangeError, assign_event_waiver,
    event_waiver_options, event_waiver_status, replace_event_waiver, required_waiver_template_for_event,
)
from .services.storage_service import build_presigned_read_url, upload_public_image
from .services.track_logo_service import InvalidTrackLogo, TrackLogoStorageError, store_track_logo
from .services.social_auth_service import (
    SocialAuthError,
    exchange_apple_authorization_code,
    revoke_apple_refresh_token,
    verify_apple_identity_token,
    verify_google_identity_token,
)
from .services.community_moderation import community_text_error
from .security import credential_fingerprint, credentials_match, generate_random_password

try:
    import stripe
except Exception:  # pragma: no cover
    stripe = None


mobile_api_bp = Blueprint("mobile_api", __name__, url_prefix="/api/v1/mobile")
ACCESS_TOKEN_SECONDS = 60 * 60
REFRESH_TOKEN_DAYS = 30
WEB_HANDOFF_SECONDS = 90
MOBILE_CHECKOUT_SECONDS = 60 * 60
MOBILE_SOCIAL_CODE_SECONDS = 2 * 60
PASSWORD_RESET_THROTTLE_MINUTES = 10
COMMUNITY_PAGE_SIZE = 20
COMMUNITY_FEED_KIND_ORDER = {"share": 0, "post": 1}
ACCOUNT_MODELS = {
    "user": User,
    "employee": Employee,
    "admin": EnterpriseAdmin,
    "vendor": VendorAccount,
}
MOBILE_PAYMENT_PROVIDERS = {
    "stripe": "Stripe",
    "paypal": "PayPal",
    "toast": "Toast",
    "quickbooks": "QuickBooks Payments",
    "other": "Other / Manual",
}
MOBILE_EMAIL_TEMPLATES = {
    "spectator_purchase_receipt": "Event ticket purchase receipt",
    "driver_purchase_receipt": "Driver purchase receipt",
}
COMMUNITY_REPORT_REASONS = {
    "spam",
    "harassment",
    "hate_speech",
    "sexual_content",
    "violence",
    "privacy",
    "other",
}


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="trackops-mobile-v1")


def _web_serializer():
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"], salt="trackops-mobile-web-handoff-v1"
    )


def _checkout_serializer():
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"], salt="trackops-mobile-checkout-v1"
    )


def _mobile_coupon_preview(track_id, lines, body, email):
    try:
        quote = coupon_quote(track_id, lines, body.get("coupon_code", ""), email)
        response = jsonify({"coupon": quote.payload()})
    except CouponError as exc:
        response = _json_error(str(exc), 400, "invalid_coupon")
    db.session.commit()
    return response


def _mobile_paypal_session(kind, order, credentials, checkout_token, paypal_order=None):
    units = (paypal_order or {}).get("purchase_units") or []
    payee = (units[0].get("payee") or {}) if units else {}
    merchant_id = payee.get("merchant_id") or credentials.get("merchant_id")
    if not merchant_id or not credentials["public_key"] or not order.provider_session_id:
        return None
    path = url_for(
        "mobile_api.paypal_app_callback",
        kind=kind,
        order_id=order.id,
        checkout_token=checkout_token,
        action="return",
    )
    return {
        "client_id": credentials["public_key"],
        "merchant_id": merchant_id,
        "mode": credentials["mode"],
        "order_id": order.provider_session_id,
        "return_url": f"https://www.trackops.tech{path}",
    }


@mobile_api_bp.get("/paypal-app/<kind>/<int:order_id>/<checkout_token>/<action>")
def paypal_app_callback(kind, order_id, checkout_token, action):
    handlers = {
        "driver": (driver_event_checkout_return, driver_event_checkout_cancel),
        "spectator": (driver_spectator_checkout_return, driver_spectator_checkout_cancel),
        "rental": (driver_rental_payment_return, driver_rental_payment_cancel),
        "rfid": (driver_rfid_order_return, driver_rfid_order_cancel),
    }
    if kind not in handlers or action not in {"return", "cancel"}:
        return _json_error("Payment return link not found.", 404, "invalid_checkout")
    # PayPal returns a token only after approval. Let missing-token returns
    # reopen the checkout without attempting to capture or cancel the order.
    if action == "return" and not request.args.get("token"):
        return _json_error("PayPal approval has not been received.", 400, "approval_missing")
    handler = handlers[kind][action == "cancel"]
    response = make_response(handler(order_id, checkout_token=checkout_token))
    if response.status_code == 302 and request.accept_mimetypes.best == "application/json":
        response = jsonify({"return_url": response.headers["Location"]})
    response.headers["Cache-Control"] = "no-store"
    return response


def _social_serializer():
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"], salt="trackops-mobile-social-v1"
    )


def _community_cursor_serializer():
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"], salt="trackops-mobile-community-cursor-v1"
    )


WEB_TARGET_PREFIXES = {
    "user": ("/user/",),
    "employee": ("/employee/",),
    "admin": ("/admin/",),
    "vendor": ("/vendor/", "/user/events/", "/user/spectator/"),
}


def _safe_web_target(account_type, raw_target):
    target = (raw_target or "").strip()
    parsed = urlsplit(target)
    if (
        not target.startswith("/")
        or target.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or parsed.fragment
    ):
        return None
    if any(parsed.path.startswith(prefix) for prefix in WEB_TARGET_PREFIXES.get(account_type, ())):
        return target
    return None


def _account(account_type, account_id):
    model = ACCOUNT_MODELS.get(account_type)
    account = db.session.get(model, account_id) if model else None
    return account if account and not account.deleted_at else None


def _account_payload(account):
    account_type = account.account_type
    if account_type == "user":
        name = f"{account.first_name} {account.last_name}".strip()
    else:
        name = getattr(account, "full_name", None) or getattr(account, "business_name", "")
    payload = {
        "id": account.id,
        "type": account_type,
        "name": name,
        "email": account.email,
        "must_change_password": bool(account.must_change_password),
    }
    if account_type == "employee":
        payload.update(
            {
                "role": account.role,
                "track_id": account.track_id,
                "track_name": account.track.name,
            }
        )
    if account_type == "vendor":
        payload["business_name"] = account.business_name
    return payload


def _access_token(account):
    return _serializer().dumps({
        "type": account.account_type, "id": account.id,
        "version": credential_fingerprint(account),
    })


def _new_session(account, device_name=None):
    raw_token = secrets.token_urlsafe(48)
    session = MobileRefreshToken(
        account_type=account.account_type,
        account_id=account.id,
        token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
        device_name=(device_name or "Mobile device")[:150],
        expires_at=datetime.utcnow() + timedelta(days=REFRESH_TOKEN_DAYS),
    )
    db.session.add(session)
    db.session.commit()
    return {
        "access_token": _access_token(account),
        "access_token_expires_in": ACCESS_TOKEN_SECONDS,
        "refresh_token": raw_token,
        "account": _account_payload(account),
    }


def _accounts_for_email(email):
    return [
        account
        for account in (
            EnterpriseAdmin.query.filter_by(email=email, deleted_at=None).first(),
            Employee.query.filter_by(email=email, deleted_at=None).first(),
            VendorAccount.query.filter_by(email=email, deleted_at=None).first(),
            User.query.filter_by(email=email, deleted_at=None).first(),
        )
        if account
    ]


def _social_username(email):
    stem = re.sub(r"[^a-z0-9_]", "", email.split("@", 1)[0].lower()) or "driver"
    candidate = stem[:40]
    suffix = 1
    while User.query.filter_by(username=candidate).first():
        suffix += 1
        candidate = f"{stem[: max(1, 39 - len(str(suffix)))]}{suffix}"
    return candidate


def _social_account(provider, identity, given_name="", family_name=""):
    linked = SocialLoginIdentity.query.filter_by(
        provider=provider, subject=identity["subject"]
    ).first()
    if linked:
        account = _account(linked.account_type, linked.account_id)
        if not account:
            raise SocialAuthError("The linked Track Ops account no longer exists.")
        linked.email = identity["email"]
        linked.last_login_at = datetime.utcnow()
        return account

    candidates = _accounts_for_email(identity["email"])
    if len(candidates) > 1:
        raise SocialAuthError(
            "This email matches multiple Track Ops accounts. Contact an administrator."
        )
    if candidates:
        account = candidates[0]
    else:
        first_name = (given_name or identity["email"].split("@", 1)[0]).strip()[:100]
        last_name = (family_name or "-").strip()[:100]
        account = User(
            first_name=first_name,
            last_name=last_name,
            username=_social_username(identity["email"]),
            email=identity["email"],
            phone="N/A",
            driver_class="C",
            static_qr_code=secrets.token_hex(24),
            date_of_birth=date(1970, 1, 1),
            street="N/A",
            city="N/A",
            state="N/A",
            postal_code="N/A",
            password_hash=generate_password_hash(generate_random_password()),
            must_change_password=False,
        )
        db.session.add(account)
        db.session.flush()

    db.session.add(
        SocialLoginIdentity(
            provider=provider,
            subject=identity["subject"],
            account_type=account.account_type,
            account_id=account.id,
            email=identity["email"],
            last_login_at=datetime.utcnow(),
        )
    )
    db.session.flush()
    return account


def _mobile_social_code(account):
    raw_code = secrets.token_urlsafe(40)
    db.session.add(
        MobileSocialAuthCode(
            token_hash=hashlib.sha256(raw_code.encode()).hexdigest(),
            account_type=account.account_type,
            account_id=account.id,
            expires_at=datetime.utcnow() + timedelta(seconds=MOBILE_SOCIAL_CODE_SECONDS),
        )
    )
    db.session.commit()
    return raw_code


def _mobile_callback_url(endpoint, **values):
    path = url_for(endpoint, **values)
    configured_base = (current_app.config.get("APP_BASE_URL") or "").rstrip("/")
    return f"{configured_base}{path}" if configured_base else url_for(endpoint, _external=True, **values)


def _reset_email(account, plaintext_password):
    login_url = url_for("auth.user_login", _external=True)
    if account.account_type == "user":
        return send_user_login_email(account, plaintext_password, login_url, is_reset=True)
    if account.account_type == "vendor":
        return send_vendor_login_email(account, plaintext_password, login_url, is_reset=True)
    if account.account_type == "employee":
        return send_employee_login_email(
            account, plaintext_password, account.track, login_url, is_reset=True
        )
    return send_admin_login_email(account, plaintext_password, login_url, is_reset=True)


def _apple_client_ids():
    primary = current_app.config.get("APPLE_SIGN_IN_CLIENT_ID")
    additional = current_app.config.get("APPLE_SIGN_IN_ADDITIONAL_CLIENT_IDS", ())
    return tuple(client_id for client_id in (primary, *additional) if client_id)


def _apple_refresh_tokens(identity):
    if not identity.refresh_token_encrypted:
        return {}
    stored = decrypt_secret(identity.refresh_token_encrypted)
    if stored.startswith("{"):
        return json.loads(stored)
    legacy_client_id = current_app.config.get("APPLE_SIGN_IN_CLIENT_ID")
    return {legacy_client_id: stored} if legacy_client_id else {}


def _delete_mobile_account(account):
    """Remove personal/community data and irreversibly disable the account.

    Commerce, waiver, inspection, and safety audit rows remain attached to an
    anonymized record where the business has a legitimate retention need.
    """

    now = datetime.utcnow()
    old_email = account.email
    account_type = account.account_type
    account_id = account.id

    MobileRefreshToken.query.filter_by(
        account_type=account_type, account_id=account_id
    ).delete(synchronize_session=False)
    MobileSocialAuthCode.query.filter_by(
        account_type=account_type, account_id=account_id
    ).delete(synchronize_session=False)
    social_identities = SocialLoginIdentity.query.filter_by(
        account_type=account_type, account_id=account_id
    ).all()
    for identity in social_identities:
        if identity.provider == "apple" and identity.refresh_token_encrypted:
            try:
                refresh_tokens = _apple_refresh_tokens(identity)
            except (RuntimeError, ValueError):
                current_app.logger.exception("Could not read Sign in with Apple tokens during account deletion")
                refresh_tokens = {}
            for client_id, refresh_token in refresh_tokens.items():
                try:
                    revoke_apple_refresh_token(
                        refresh_token, client_id,
                        current_app.config.get("APPLE_SIGN_IN_TEAM_ID"),
                        current_app.config.get("APPLE_SIGN_IN_KEY_ID"),
                        current_app.config.get("APPLE_SIGN_IN_PRIVATE_KEY"),
                    )
                except SocialAuthError:
                    current_app.logger.exception("Could not revoke Sign in with Apple during account deletion")
        db.session.delete(identity)
    PasswordResetRequest.query.filter_by(
        email_hash=hashlib.sha256(old_email.lower().encode()).hexdigest()
    ).delete(synchronize_session=False)

    if account_type == "user":
        post_ids = {
            post_id
            for (post_id,) in db.session.query(SocialPost.id)
            .filter(SocialPost.user_id == account.id)
            .all()
        }
        comment_ids = {
            comment_id
            for (comment_id,) in db.session.query(SocialComment.id)
            .filter(
                or_(
                    SocialComment.user_id == account.id,
                    SocialComment.post_id.in_(post_ids or {-1}),
                )
            )
            .all()
        }
        share_ids = {
            share_id
            for (share_id,) in db.session.query(SocialShare.id)
            .filter(
                or_(
                    SocialShare.user_id == account.id,
                    SocialShare.post_id.in_(post_ids or {-1}),
                )
            )
            .all()
        }
        CommunityReport.query.filter(
            CommunityReport.reporter_user_id == account.id
        ).update({"reporter_user_id": None}, synchronize_session=False)
        CommunityReport.query.filter(
            CommunityReport.post_id.in_(post_ids or {-1})
        ).update({"post_id": None}, synchronize_session=False)
        CommunityReport.query.filter(
            CommunityReport.comment_id.in_(comment_ids or {-1})
        ).update({"comment_id": None}, synchronize_session=False)
        CommunityReport.query.filter(
            CommunityReport.share_id.in_(share_ids or {-1})
        ).update({"share_id": None, "post_id": None}, synchronize_session=False)
        SocialShare.query.filter(
            or_(
                SocialShare.user_id == account.id,
                SocialShare.post_id.in_(post_ids or {-1}),
            )
        ).delete(synchronize_session=False)
        SocialReaction.query.filter(
            or_(
                SocialReaction.user_id == account.id,
                SocialReaction.post_id.in_(post_ids or {-1}),
            )
        ).delete(synchronize_session=False)
        SocialComment.query.filter(
            or_(
                SocialComment.user_id == account.id,
                SocialComment.post_id.in_(post_ids or {-1}),
            )
        ).delete(synchronize_session=False)
        SocialPost.query.filter_by(user_id=account.id).delete(synchronize_session=False)
        DriverConnection.query.filter(
            or_(
                DriverConnection.user_one_id == account.id,
                DriverConnection.user_two_id == account.id,
            )
        ).delete(synchronize_session=False)
        UserBlock.query.filter(
            or_(
                UserBlock.blocker_user_id == account.id,
                UserBlock.blocked_user_id == account.id,
            )
        ).delete(synchronize_session=False)
        CommunityGroupMember.query.filter_by(user_id=account.id).delete(
            synchronize_session=False
        )
        TrackSubscription.query.filter_by(user_id=account.id).delete(
            synchronize_session=False
        )
        TrackDriverClass.query.filter_by(user_id=account.id).delete(
            synchronize_session=False
        )
        DriverClassChange.query.filter_by(user_id=account.id).delete(
            synchronize_session=False
        )
        DriverNote.query.filter_by(user_id=account.id).delete(
            synchronize_session=False
        )
        for car in account.cars:
            car.make = "Deleted"
            car.model = "Vehicle"
            car.color = None
            car.image_url = None
            car.static_qr_code = f"DEL-CAR-{car.id}-{secrets.token_hex(8)}"
            for registration in EventRegistration.query.filter_by(car_id=car.id).all():
                registration.checkin_code = f"DEL-REG-{registration.id}-{secrets.token_hex(8)}"
        account.first_name = "Deleted"
        account.last_name = "Driver"
        account.username = f"deleted-{account.id}-{secrets.token_hex(6)}"
        account.phone = "N/A"
        account.profile_image_url = None
        account.community_suspended_at = None
        account.static_qr_code = f"DEL-DRV-{account.id}-{secrets.token_hex(8)}"
        account.date_of_birth = date(1970, 1, 1)
        account.street = "N/A"
        account.city = "N/A"
        account.state = "N/A"
        account.postal_code = "N/A"
    elif account_type == "vendor":
        account.full_name = "Deleted Vendor"
        account.business_name = "Deleted Vendor"
        account.phone = "N/A"
        account.business_address = "N/A"
        account.website = None
        account.logo_image_path = None
        account.description = None
    else:
        account.full_name = "Deleted Staff Account"
        DriverClassChange.query.filter_by(
            changed_by_type=account_type, changed_by_id=account.id
        ).update({"changed_by_name": "Deleted staff"}, synchronize_session=False)
        DriverNote.query.filter_by(
            author_type=account_type, author_id=account.id
        ).update({"author_name": "Deleted staff"}, synchronize_session=False)

    account.email = f"deleted+{account_type}+{account.id}+{secrets.token_hex(8)}@deleted.invalid"
    account.password_hash = generate_password_hash(secrets.token_urlsafe(64))
    account.must_change_password = False
    account.deleted_at = now
    db.session.commit()


def _json_error(message, status=400, code=None):
    return jsonify({"error": code or "request_failed", "message": message}), status


def _rental_approval_error(error):
    return jsonify({"error": error.code, "message": str(error), "details": {"closed_dates": error.closed_dates}}), error.status


def _approved_rental_dates(body):
    dates = body.get("approved_closed_dates") if isinstance(body, dict) else None
    return dates if isinstance(dates, list) else ()


def mobile_login_required(*allowed_types, allow_password_change=False):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                return _json_error("Sign in is required.", 401, "authentication_required")
            try:
                payload = _serializer().loads(
                    header.removeprefix("Bearer ").strip(), max_age=ACCESS_TOKEN_SECONDS
                )
            except SignatureExpired:
                return _json_error("Your session needs to be refreshed.", 401, "token_expired")
            except BadSignature:
                return _json_error("The session token is invalid.", 401, "invalid_token")
            account = _account(payload.get("type"), payload.get("id"))
            if not account:
                return _json_error("The account no longer exists.", 401, "invalid_account")
            if not credentials_match(account, payload.get("version")):
                return _json_error("Sign in again to continue.", 401, "token_expired")
            if allowed_types and account.account_type not in allowed_types:
                return _json_error("This account cannot use that feature.", 403, "forbidden")
            if (
                account.account_type == "user"
                and account.community_suspended_at
                and request.path.startswith("/api/v1/mobile/driver/community")
            ):
                return _json_error(
                    "Community access has been restricted. Contact support if you believe this is a mistake.",
                    403,
                    "community_restricted",
                )
            if account.must_change_password and not allow_password_change:
                return _json_error(
                    "Change your temporary password before continuing.",
                    403,
                    "password_change_required",
                )
            g.mobile_user = account
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _iso(value):
    return value.isoformat() if value else None


def _money(cents):
    return round(int(cents or 0) / 100, 2)


def _local_today():
    try:
        timezone = ZoneInfo(current_app.config.get("TRACK_TIMEZONE") or "America/New_York")
    except ZoneInfoNotFoundError:
        timezone = ZoneInfo("UTC")
    return datetime.now(timezone).date()


def _event_payload(event, include_availability=False):
    result = {
        "id": event.id,
        "name": event.event_name,
        "date": event.event_date.isoformat(),
        "start_time": _iso(event.event_start_time),
        "end_time": _iso(event.event_end_time),
        "has_ended": event_has_ended(event),
        "type": event.event_type,
        "track": {
            "id": event.track.id,
            "name": event.track.name,
            "location": ", ".join(part for part in (event.track.city, event.track.state) if part),
        },
        "prices": {
            "driver": _money(event.driver_price_cents),
            "spectator": _money(event.spectator_price_cents),
            "vendor": _money(event.vendor_price_cents),
        },
    }
    if include_availability:
        result["availability"] = {
            category: ticket_availability(event, category)
            for category in ("driver", "spectator", "vendor")
        }
    return result


def _mobile_asset_url(stored_value):
    if not stored_value:
        return None
    if stored_value.startswith(("http://", "https://")):
        return stored_value
    if stored_value.startswith("uploads/"):
        return url_for("static", filename=stored_value, _external=True)
    read_key = current_app.config.get("S3_READ_ACCESS_KEY")
    read_secret = current_app.config.get("S3_READ_SECRET_KEY")
    if not read_key or not read_secret:
        return None
    return build_presigned_read_url(
        stored_value,
        bucket=current_app.config["S3_BUCKET"],
        endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
        access_key=read_key,
        secret_key=read_secret,
    )


def _mobile_event_registrations(event):
    query = EventRegistration.query.filter(EventRegistration.event_id == event.id)
    if event.event_type == "public":
        paid_order_exists = db.session.query(DriverTicketOrder.id).filter(
            DriverTicketOrder.event_id == EventRegistration.event_id,
            DriverTicketOrder.user_id == EventRegistration.user_id,
            DriverTicketOrder.payment_status == "paid",
        ).exists()
        query = query.filter(paid_order_exists)
    return query


def _mobile_class_names(track_id):
    options = (
        TrackDriverClassOption.query.filter_by(track_id=track_id)
        .order_by(TrackDriverClassOption.sort_order.asc(), TrackDriverClassOption.id.asc())
        .all()
    )
    return [option.name for option in options] or ["A", "B", "C"]


def _mobile_driver_classes(track_id, registrations):
    user_ids = {registration.user_id for registration in registrations}
    rows = TrackDriverClass.query.filter(
        TrackDriverClass.track_id == track_id,
        TrackDriverClass.user_id.in_(user_ids or {-1}),
    ).all()
    values = {row.user_id: row.driver_class for row in rows}
    options = _mobile_class_names(track_id)
    default_class = "C" if "C" in options else options[0]
    return {user_id: values.get(user_id, default_class) for user_id in user_ids}


def _time_value(value):
    return value.strftime("%H:%M") if value else None


def _car_payload(car):
    return {
        "id": car.id,
        "year": car.car_year,
        "make": car.make,
        "model": car.model,
        "color": car.color,
        "label": f"{car.car_year} {car.make} {car.model}",
        "image_url": _mobile_asset_url(car.image_url),
    }


def _driver_run_payload(run, user_id, shared_run_ids=None):
    """Serialize a completed run for one of its participating drivers."""
    driver_participant = next(
        (participant for participant in run.participants if participant.driver_id == user_id),
        None,
    )
    duration_seconds = None
    if run.ended_at and run.started_at:
        duration_seconds = max(0, int((run.ended_at - run.started_at).total_seconds()))
    return {
        "id": run.id,
        "status": run.status,
        "started_at": _iso(run.started_at),
        "ended_at": _iso(run.ended_at),
        "duration_seconds": duration_seconds,
        "event": _event_payload(run.event) if run.event else None,
        "track": {
            "id": run.track.id,
            "name": run.track.name,
            "location": ", ".join(
                part for part in (run.track.city, run.track.state) if part
            ),
        },
        "car": _car_payload(driver_participant.car) if driver_participant else None,
        "entered_at": _iso(driver_participant.entered_at) if driver_participant else None,
        "exited_at": _iso(driver_participant.exited_at) if driver_participant else None,
        "participants": [
            {
                "driver": _community_user_payload(participant.driver),
                "car": _car_payload(participant.car),
                "entered_at": _iso(participant.entered_at),
                "exited_at": _iso(participant.exited_at),
            }
            for participant in run.participants
        ],
        "videos": [
            {
                "id": video.id,
                "name": video.source_name,
                "status": video.status,
                "url": _mobile_asset_url(video.object_key)
                if video.status == "ready" and video.object_key
                else None,
                "uploaded_at": _iso(video.uploaded_at),
            }
            for video in run.videos
        ],
        "shared": run.id in (shared_run_ids or set()),
        "can_share": not run.event or run.event.event_type != "private",
    }


def _driver_identity(user, *, private=False):
    if private:
        return f"{user.first_name} {user.last_name}".strip(), f"{user.first_name[:1]}{user.last_name[:1]}".upper()
    return f"@{user.public_username}", user.public_username[:2].upper()


def _community_user_payload(user, *, private=False):
    display_name, initials = _driver_identity(user, private=private)
    return {
        "id": user.id,
        "username": user.public_username,
        "name": display_name,
        "initials": initials,
        "image_url": _mobile_asset_url(user.profile_image_url),
    }


def _community_connection_pair(first_user_id, second_user_id):
    return min(first_user_id, second_user_id), max(first_user_id, second_user_id)


def _community_blocked_user_ids(user_id):
    rows = UserBlock.query.filter(
        or_(
            UserBlock.blocker_user_id == user_id,
            UserBlock.blocked_user_id == user_id,
        )
    ).all()
    return {
        row.blocked_user_id
        if row.blocker_user_id == user_id
        else row.blocker_user_id
        for row in rows
    }


def _community_users_blocked(first_user_id, second_user_id):
    return (
        UserBlock.query.filter(
            or_(
                (UserBlock.blocker_user_id == first_user_id)
                & (UserBlock.blocked_user_id == second_user_id),
                (UserBlock.blocker_user_id == second_user_id)
                & (UserBlock.blocked_user_id == first_user_id),
            )
        ).first()
        is not None
    )


def _community_counterpart_id(connection, user_id):
    return (
        connection.user_two_id
        if connection.user_one_id == user_id
        else connection.user_one_id
    )


def _community_connection_payload(connection, user_id, users_by_id):
    other_id = _community_counterpart_id(connection, user_id)
    return {
        "id": connection.id,
        "status": connection.status,
        "requested_by_me": connection.requested_by_user_id == user_id,
        "user": _community_user_payload(users_by_id[other_id]),
    }


def _community_post_payload(post, visible_comment_user_ids, viewer_user_id=None):
    event = post.event or (post.track_run.event if post.track_run else None)
    run = None
    if post.track_run:
        run = {
            "id": post.track_run.id,
            "started_at": _iso(post.track_run.started_at),
            "ended_at": _iso(post.track_run.ended_at),
            "drivers": [
                _community_user_payload(participant.driver)
                for participant in post.track_run.participants
            ],
        }
    comments = sorted(post.comments, key=lambda comment: (comment.created_at, comment.id))
    payload = {
        "id": post.id,
        "type": post.post_type,
        "title": post.title,
        "body": post.body,
        "image_url": _mobile_asset_url(post.image_url),
        "created_at": _iso(post.created_at),
        "author": _community_user_payload(post.author),
        "event": _event_payload(event) if event else None,
        "car": _car_payload(post.registration.car) if post.registration else None,
        "run": run,
        "comments": [
            {
                "id": comment.id,
                "body": comment.body,
                "created_at": _iso(comment.created_at),
                "author": _community_user_payload(comment.author),
            }
            for comment in comments
            if comment.user_id in visible_comment_user_ids
        ],
        "reaction_count": len(post.reactions),
        "reacted_by_me": any(
            reaction.user_id == viewer_user_id for reaction in post.reactions
        ),
        "share_count": len(post.shares),
        "is_owner": post.user_id == viewer_user_id,
        "shared_post": None,
        "share_id": None,
        "interaction_post_id": post.id,
    }
    return payload


def _community_share_payload(share, visible_comment_user_ids, viewer_user_id):
    if share.post.user_id not in visible_comment_user_ids:
        return None
    source = _community_post_payload(
        share.post, visible_comment_user_ids, viewer_user_id
    )
    return {
        "id": -share.id,
        "type": "shared_post",
        "title": f"Shared @{share.post.author.username or f'driver{share.post.author.id}'}'s post",
        "body": share.body,
        "image_url": None,
        "created_at": _iso(share.created_at),
        "author": _community_user_payload(share.user),
        "event": None,
        "car": None,
        "run": None,
        "comments": [],
        "reaction_count": source["reaction_count"],
        "reacted_by_me": source["reacted_by_me"],
        "share_count": source["share_count"],
        "is_owner": share.user_id == viewer_user_id,
        "shared_post": source,
        "share_id": share.id,
        "interaction_post_id": share.post_id,
    }


def _community_feed_cursor(kind, item):
    return _community_cursor_serializer().dumps(
        {
            "created_at": item.created_at.isoformat(),
            "kind": kind,
            "id": item.id,
        }
    )


def _community_feed_boundary(raw_cursor):
    if not raw_cursor:
        return None
    try:
        payload = _community_cursor_serializer().loads(raw_cursor)
        created_at = datetime.fromisoformat(payload["created_at"])
        kind = payload["kind"]
        item_id = int(payload["id"])
    except (BadSignature, KeyError, TypeError, ValueError):
        return False
    if kind not in COMMUNITY_FEED_KIND_ORDER or item_id < 1:
        return False
    return created_at, kind, item_id


def _community_before_boundary(created_column, id_column, kind, boundary):
    created_at, cursor_kind, cursor_id = boundary
    kind_order = COMMUNITY_FEED_KIND_ORDER[kind]
    cursor_kind_order = COMMUNITY_FEED_KIND_ORDER[cursor_kind]
    if kind_order < cursor_kind_order:
        return created_column <= created_at
    if kind_order > cursor_kind_order:
        return created_column < created_at
    return or_(
        created_column < created_at,
        (created_column == created_at) & (id_column < cursor_id),
    )


def _community_post_visible_to(post, user):
    if (
        post.author.deleted_at
        or post.author.community_suspended_at
        or (post.track_run and post.track_run.event and post.track_run.event.event_type == "private")
        or _community_users_blocked(user.id, post.user_id)
    ):
        return False
    if post.user_id == user.id:
        return True
    user_one_id, user_two_id = _community_connection_pair(user.id, post.user_id)
    return (
        DriverConnection.query.filter_by(
            user_one_id=user_one_id,
            user_two_id=user_two_id,
            status="accepted",
        ).first()
        is not None
    )


def _car_values(body):
    make = (body.get("make") or "").strip()
    model = (body.get("model") or "").strip()
    color = (body.get("color") or "").strip() or None
    try:
        year = int(body.get("year"))
    except (TypeError, ValueError):
        return None, "Enter a valid four-digit model year."
    if not make or not model:
        return None, "Make and model are required."
    if len(make) > 100 or len(model) > 100 or (color and len(color) > 100):
        return None, "Vehicle details are too long."
    if year < 1886 or year > _local_today().year + 2:
        return None, "Enter a valid four-digit model year."
    return {"make": make, "model": model, "color": color, "year": year}, None


def _driver_order_payload(order):
    status = effective_payment_status(order)
    if status == "pending" and order.status in {"failed", "canceled"}:
        status = order.status
    return {
        "id": order.id,
        "event_id": order.event_id,
        "amount": _money(order.amount_cents),
        "payment_method": order.payment_method,
        "payment_mode": order.payment_mode,
        "payment_status": status,
        "created_at": _iso(order.created_at),
        "failure_reason": order.failure_reason,
    }


def _mobile_checkout_token(order):
    return _checkout_serializer().dumps(
        {
            "order_id": order.id,
            "user_id": order.user_id,
            "event_id": order.event_id,
        }
    )


def _mobile_checkout_order(order_id, token):
    try:
        payload = _checkout_serializer().loads(
            token or "", max_age=MOBILE_CHECKOUT_SECONDS
        )
    except (SignatureExpired, BadSignature):
        return None
    order = db.session.get(DriverTicketOrder, order_id)
    if not order:
        return None
    if (
        payload.get("order_id") != order.id
        or payload.get("user_id") != order.user_id
        or payload.get("event_id") != order.event_id
    ):
        return None
    return order


def _mobile_checkout_app_url(order, status):
    query = urlencode(
        {
            "checkout_status": status,
            "order_id": order.id,
        }
    )
    return f"trackops://event/{order.event_id}/checkout?{query}"


def _spectator_order_event_id(order):
    return order.items[0].event_id if order.items else None


def _spectator_order_payload(order):
    status = effective_payment_status(order)
    if status == "pending" and order.status in {"failed", "canceled"}:
        status = order.status
    return {
        "id": order.id,
        "number": order.order_number,
        "event_id": _spectator_order_event_id(order),
        "amount": _money(order.total_cents),
        "ticket_count": len(order.items),
        "payment_method": order.payment_method,
        "payment_mode": order.payment_mode,
        "payment_status": status,
        "created_at": _iso(order.created_at),
        "failure_reason": order.failure_reason,
    }


def _mobile_spectator_checkout_token(order):
    return _checkout_serializer().dumps(
        {
            "order_type": "spectator",
            "order_id": order.id,
            "user_id": order.user_id,
            "event_id": _spectator_order_event_id(order),
        }
    )


def _mobile_spectator_checkout_order(order_id, token):
    try:
        payload = _checkout_serializer().loads(
            token or "", max_age=MOBILE_CHECKOUT_SECONDS
        )
    except (SignatureExpired, BadSignature):
        return None
    order = db.session.get(SpectatorOrder, order_id)
    if not order or not order.user_id:
        return None
    if (
        payload.get("order_type") != "spectator"
        or payload.get("order_id") != order.id
        or payload.get("user_id") != order.user_id
        or payload.get("event_id") != _spectator_order_event_id(order)
    ):
        return None
    return order


def _mobile_spectator_app_url(order, status):
    event_id = _spectator_order_event_id(order)
    query = urlencode(
        {
            "checkout_status": status,
            "order_id": order.id,
        }
    )
    return f"trackops://event/{event_id}/spectator-checkout?{query}"


def _rfid_order_payload(order):
    return {
        "id": order.id,
        "number": order.order_number,
        "amount": _money(order.total_cents),
        "payment_method": order.payment_method,
        "payment_mode": order.payment_mode,
        "payment_status": effective_payment_status(order),
        "fulfillment_status": order.fulfillment_status,
        "created_at": _iso(order.created_at),
        "fulfilled_at": _iso(order.fulfilled_at),
        "shipping": {
            "name": order.shipping_name,
            "street": order.shipping_street,
            "city": order.shipping_city,
            "state": order.shipping_state,
            "postal_code": order.shipping_postal_code,
        },
        "items": [
            {
                "id": item.id,
                "car": _car_payload(item.car),
                "unit_price": _money(item.unit_price_cents),
                "tag": (
                    {
                        "id": item.tag.id,
                        "serial": item.tag.public_serial,
                        "status": item.tag.status,
                    }
                    if item.tag
                    else None
                ),
            }
            for item in order.items
        ],
    }


def _mobile_rfid_checkout_token(order):
    return _checkout_serializer().dumps(
        {"order_type": "rfid", "order_id": order.id, "user_id": order.user_id}
    )


def _mobile_rfid_checkout_order(order_id, token):
    try:
        payload = _checkout_serializer().loads(
            token or "", max_age=MOBILE_CHECKOUT_SECONDS
        )
    except (SignatureExpired, BadSignature):
        return None
    order = db.session.get(RfidTagOrder, order_id)
    if not order:
        return None
    if (
        payload.get("order_type") != "rfid"
        or payload.get("order_id") != order.id
        or payload.get("user_id") != order.user_id
    ):
        return None
    return order


def _mobile_rfid_app_url(order, status):
    query = urlencode({"checkout_status": status, "order_id": order.id})
    return f"trackops://rfid?{query}"


def _mark_mobile_rfid_order_paid(order, transaction_id=None):
    if (
        int(order.total_cents or 0) > 0
        and order.payment_method in {"stripe", "paypal"}
        and not transaction_id
    ):
        raise ValueError("Paid RFID orders require a provider transaction ID.")
    use_coupon("rfid", order)
    order.payment_status = "paid"
    if order.fulfillment_status == "cancelled":
        order.fulfillment_status = "pending"
    order.provider_transaction_id = transaction_id
    order.paid_at = order.paid_at or datetime.utcnow()


@mobile_api_bp.post("/auth/login")
def login():
    body = request.get_json(silent=True) or {}
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    if not email or not password:
        return _json_error("Email and password are required.", 400, "missing_credentials")
    candidates = [
        account
        for account in (
            EnterpriseAdmin.query.filter_by(email=email, deleted_at=None).first(),
            Employee.query.filter_by(email=email, deleted_at=None).first(),
            VendorAccount.query.filter_by(email=email, deleted_at=None).first(),
            User.query.filter_by(email=email, deleted_at=None).first(),
        )
        if account and check_password_hash(account.password_hash, password)
    ]
    if len(candidates) > 1:
        return _json_error(
            "This email matches multiple accounts. Contact an administrator.",
            409,
            "ambiguous_account",
        )
    if not candidates:
        return _json_error("The email or password is incorrect.", 401, "invalid_credentials")
    return jsonify(_new_session(candidates[0], body.get("device_name")))


@mobile_api_bp.get("/auth/social/providers")
def social_providers():
    return jsonify(
        {
            "apple": bool(_apple_client_ids()),
            "google": bool(
                current_app.config.get("GOOGLE_OAUTH_CLIENT_ID")
                and current_app.config.get("GOOGLE_OAUTH_CLIENT_SECRET")
            ),
        }
    )


@mobile_api_bp.post("/auth/forgot-password")
def forgot_password():
    body = request.get_json(silent=True) or {}
    email = (body.get("email") or "").strip().lower()
    generic_message = (
        "If that email belongs to a Track Ops account, a temporary password is on its way."
    )
    if not email or "@" not in email:
        return _json_error("Enter a valid email address.", 400, "invalid_email")

    email_hash = hashlib.sha256(email.encode()).hexdigest()
    cutoff = datetime.utcnow() - timedelta(minutes=PASSWORD_RESET_THROTTLE_MINUTES)
    recent = (
        PasswordResetRequest.query.filter(
            PasswordResetRequest.email_hash == email_hash,
            PasswordResetRequest.requested_at >= cutoff,
        )
        .order_by(PasswordResetRequest.requested_at.desc())
        .first()
    )
    if recent:
        return jsonify({"message": generic_message})

    reset_request = PasswordResetRequest(email_hash=email_hash)
    db.session.add(reset_request)
    db.session.commit()
    candidates = _accounts_for_email(email)
    if len(candidates) != 1:
        return jsonify({"message": generic_message})

    account = candidates[0]
    plaintext_password = generate_random_password()
    try:
        sent = _reset_email(account, plaintext_password)
    except Exception:
        current_app.logger.exception("Could not deliver a mobile password reset email")
        sent = False
    if sent:
        account.password_hash = generate_password_hash(plaintext_password)
        account.must_change_password = True
        MobileRefreshToken.query.filter_by(
            account_type=account.account_type,
            account_id=account.id,
            revoked_at=None,
        ).update({"revoked_at": datetime.utcnow()})
        reset_request.delivered = True
        db.session.commit()
    return jsonify({"message": generic_message})


@mobile_api_bp.post("/auth/social/apple")
def social_apple():
    body = request.get_json(silent=True) or {}
    raw_token = (body.get("identity_token") or "").strip()
    if not raw_token:
        return _json_error("Apple did not return an identity token.", 400, "missing_identity_token")
    try:
        identity = verify_apple_identity_token(
            raw_token, _apple_client_ids()
        )
        account = _social_account(
            "apple",
            identity,
            body.get("given_name") or "",
            body.get("family_name") or "",
        )
        authorization_code = (body.get("authorization_code") or "").strip()
        if authorization_code and all(
            current_app.config.get(key)
            for key in (
                "APPLE_SIGN_IN_TEAM_ID",
                "APPLE_SIGN_IN_KEY_ID",
                "APPLE_SIGN_IN_PRIVATE_KEY",
            )
        ):
            refresh_token = exchange_apple_authorization_code(
                authorization_code,
                identity["audience"],
                current_app.config["APPLE_SIGN_IN_TEAM_ID"],
                current_app.config["APPLE_SIGN_IN_KEY_ID"],
                current_app.config["APPLE_SIGN_IN_PRIVATE_KEY"],
            )
            if refresh_token:
                linked_identity = SocialLoginIdentity.query.filter_by(
                    provider="apple", subject=identity["subject"]
                ).first()
                if linked_identity:
                    refresh_tokens = _apple_refresh_tokens(linked_identity)
                    refresh_tokens[identity["audience"]] = refresh_token
                    linked_identity.refresh_token_encrypted = encrypt_secret(json.dumps(refresh_tokens))
        return jsonify(_new_session(account, body.get("device_name")))
    except SocialAuthError as exc:
        db.session.rollback()
        return _json_error(str(exc), 401, "social_sign_in_failed")
    except IntegrityError:
        db.session.rollback()
        return _json_error(
            "That social account could not be linked. Try again.", 409, "social_link_conflict"
        )


@mobile_api_bp.get("/auth/social/google/start")
def social_google_start():
    client_id = current_app.config.get("GOOGLE_OAUTH_CLIENT_ID") or ""
    client_secret = current_app.config.get("GOOGLE_OAUTH_CLIENT_SECRET") or ""
    app_redirect = (request.args.get("app_redirect") or "").strip()
    if not client_id or not client_secret:
        return _json_error("Google sign-in is not configured yet.", 503, "provider_unavailable")
    if app_redirect != "trackops://auth/callback":
        return _json_error("The app callback is invalid.", 400, "invalid_callback")
    state = _social_serializer().dumps(
        {"app_redirect": app_redirect, "nonce": secrets.token_urlsafe(24)}
    )
    callback_url = _mobile_callback_url("mobile_api.social_google_callback")
    authorization_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    return jsonify({"url": authorization_url, "redirect_uri": app_redirect})


@mobile_api_bp.get("/auth/social/google/callback")
def social_google_callback():
    state = request.args.get("state") or ""
    try:
        state_payload = _social_serializer().loads(state, max_age=10 * 60)
    except (SignatureExpired, BadSignature):
        return _json_error("The Google sign-in request expired.", 400, "expired_social_login")
    app_redirect = state_payload.get("app_redirect")
    if app_redirect != "trackops://auth/callback":
        return _json_error("The app callback is invalid.", 400, "invalid_callback")

    def return_to_app(**values):
        return redirect(f"{app_redirect}?{urlencode(values)}")

    if request.args.get("error"):
        return return_to_app(error="Google sign-in was canceled.")
    code = request.args.get("code") or ""
    if not code:
        return return_to_app(error="Google did not return an authorization code.")
    try:
        token_response = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": current_app.config["GOOGLE_OAUTH_CLIENT_ID"],
                "client_secret": current_app.config["GOOGLE_OAUTH_CLIENT_SECRET"],
                "redirect_uri": _mobile_callback_url("mobile_api.social_google_callback"),
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
        token_response.raise_for_status()
        raw_identity_token = token_response.json().get("id_token") or ""
        identity = verify_google_identity_token(
            raw_identity_token, current_app.config["GOOGLE_OAUTH_CLIENT_ID"]
        )
        account = _social_account(
            "google",
            identity,
            identity.get("given_name") or "",
            identity.get("family_name") or "",
        )
        return return_to_app(code=_mobile_social_code(account))
    except (requests.RequestException, ValueError, SocialAuthError):
        db.session.rollback()
        current_app.logger.exception("Google mobile sign-in failed")
        return return_to_app(error="Google sign-in could not be completed.")
    except IntegrityError:
        db.session.rollback()
        return return_to_app(error="That Google account could not be linked.")


@mobile_api_bp.post("/auth/social/exchange")
def social_exchange():
    body = request.get_json(silent=True) or {}
    raw_code = (body.get("code") or "").strip()
    code_hash = hashlib.sha256(raw_code.encode()).hexdigest()
    auth_code = MobileSocialAuthCode.query.filter_by(token_hash=code_hash).first()
    now = datetime.utcnow()
    if not auth_code or auth_code.redeemed_at or auth_code.expires_at <= now:
        return _json_error("The social sign-in code expired.", 401, "invalid_social_code")
    account = _account(auth_code.account_type, auth_code.account_id)
    if not account:
        return _json_error("The linked Track Ops account no longer exists.", 401, "invalid_account")
    claimed = MobileSocialAuthCode.query.filter(
        MobileSocialAuthCode.id == auth_code.id,
        MobileSocialAuthCode.redeemed_at.is_(None),
        MobileSocialAuthCode.expires_at > now,
    ).update({"redeemed_at": now}, synchronize_session=False)
    if claimed != 1:
        db.session.rollback()
        return _json_error("The social sign-in code expired.", 401, "invalid_social_code")
    return jsonify(_new_session(account, body.get("device_name")))


@mobile_api_bp.post("/auth/refresh")
def refresh():
    raw_token = ((request.get_json(silent=True) or {}).get("refresh_token") or "").strip()
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    session = MobileRefreshToken.query.filter_by(token_hash=token_hash).first()
    now = datetime.utcnow()
    if not session or session.revoked_at or session.expires_at <= now:
        return _json_error("Sign in again to continue.", 401, "invalid_refresh_token")
    account = _account(session.account_type, session.account_id)
    if not account:
        return _json_error("The account no longer exists.", 401, "invalid_account")
    session.last_used_at = now
    db.session.commit()
    return jsonify(
        {
            "access_token": _access_token(account),
            "access_token_expires_in": ACCESS_TOKEN_SECONDS,
            "account": _account_payload(account),
        }
    )


@mobile_api_bp.post("/auth/logout")
def logout():
    raw_token = ((request.get_json(silent=True) or {}).get("refresh_token") or "").strip()
    if raw_token:
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        session = MobileRefreshToken.query.filter_by(token_hash=token_hash).first()
        if session and not session.revoked_at:
            session.revoked_at = datetime.utcnow()
            db.session.commit()
    return jsonify({"ok": True})


@mobile_api_bp.get("/me")
@mobile_login_required("user", "employee", "admin", "vendor", allow_password_change=True)
def me():
    return jsonify({"account": _account_payload(g.mobile_user)})


@mobile_api_bp.get("/driver/profile")
@mobile_login_required("user")
def driver_profile():
    driver = g.mobile_user
    connections = DriverConnection.query.filter(
        DriverConnection.status == "accepted",
        or_(DriverConnection.user_one_id == driver.id, DriverConnection.user_two_id == driver.id),
    ).count()
    return jsonify({
        **_community_user_payload(driver, private=True),
        "driver_class": driver.driver_class,
        "connections": connections,
    })


@mobile_api_bp.post("/auth/change-password")
@mobile_login_required("user", "employee", "admin", "vendor", allow_password_change=True)
def change_password():
    body = request.get_json(silent=True) or {}
    new_password = body.get("new_password") or ""
    current_password = body.get("current_password") or ""
    account = g.mobile_user
    if len(new_password) < 10:
        return _json_error("Use at least 10 characters for your new password.", 400, "weak_password")
    if not account.must_change_password and not check_password_hash(account.password_hash, current_password):
        return _json_error("Your current password is incorrect.", 400, "invalid_current_password")
    if check_password_hash(account.password_hash, new_password):
        return _json_error("Choose a password different from the current password.", 400, "reused_password")
    account.password_hash = generate_password_hash(new_password)
    account.must_change_password = False
    MobileRefreshToken.query.filter_by(
        account_type=account.account_type, account_id=account.id, revoked_at=None
    ).update({"revoked_at": datetime.utcnow()})
    db.session.commit()
    return jsonify(_new_session(account, body.get("device_name")))


@mobile_api_bp.delete("/account")
@mobile_login_required("user", "employee", "admin", "vendor", allow_password_change=True)
def delete_account():
    confirmation = ((request.get_json(silent=True) or {}).get("confirmation") or "").strip()
    if confirmation != "DELETE":
        return _json_error(
            "Type DELETE to confirm permanent account deletion.",
            400,
            "confirmation_required",
        )
    account = g.mobile_user
    _delete_mobile_account(account)
    return jsonify(
        {
            "message": "Your Track Ops account and community data have been deleted.",
            "deleted": True,
        }
    )


@mobile_api_bp.post("/auth/web-link")
@mobile_login_required("user", "employee", "admin", "vendor")
def web_link():
    account = g.mobile_user
    body = request.get_json(silent=True) or {}
    target = _safe_web_target(account.account_type, body.get("target"))
    if not target:
        return _json_error("That destination is not available to this account.", 403, "forbidden")
    token = _web_serializer().dumps(
        {
            "type": account.account_type,
            "id": account.id,
            "target": target,
            "nonce": secrets.token_urlsafe(12),
            "version": credential_fingerprint(account),
        }
    )
    path = url_for("mobile_api.web_session", token=token)
    configured_base = (current_app.config.get("APP_BASE_URL") or "").rstrip("/")
    base_url = configured_base or request.url_root.rstrip("/")
    return jsonify({"url": f"{base_url}{path}", "expires_in": WEB_HANDOFF_SECONDS})


@mobile_api_bp.get("/auth/web-session")
def web_session():
    try:
        payload = _web_serializer().loads(
            request.args.get("token", ""), max_age=WEB_HANDOFF_SECONDS
        )
    except (SignatureExpired, BadSignature):
        return _json_error("This secure link expired. Return to the app and try again.", 401, "expired_link")
    account = _account(payload.get("type"), payload.get("id"))
    target = _safe_web_target(payload.get("type"), payload.get("target"))
    if not account or not target or account.must_change_password or not credentials_match(account, payload.get("version")):
        return _json_error("This secure link is no longer valid.", 401, "invalid_link")
    login_user(account, remember=False, fresh=True)
    return redirect(target)


@mobile_api_bp.get("/driver/dashboard")
@mobile_login_required("user")
def driver_dashboard():
    user = g.mobile_user
    if not user.static_qr_code:
        user.static_qr_code = secrets.token_hex(24)
        db.session.commit()
    cars = Car.query.filter_by(user_id=user.id).order_by(Car.created_at.desc()).all()
    today = _local_today()
    access = event_access_for_driver(user.id, from_date=today)
    registered = {row.event_id for row in EventRegistration.query.filter(
        EventRegistration.user_id == user.id, EventRegistration.event_id.in_(list(access)),
    )}
    upcoming = (
        Event.query.filter(Event.id.in_(registered))
        .order_by(Event.event_date, Event.event_start_time, Event.id)
        .all()
    )
    next_event = upcoming[0] if upcoming else None
    waiver_alert = None
    if next_event and event_waiver_status(next_event, user.id)[0] == "missing":
        waiver_alert = _event_payload(next_event)
    attended = EventRegistration.query.filter(
        EventRegistration.user_id == user.id,
        EventRegistration.checked_in_at.isnot(None),
    ).count()
    tracks = (
        db.session.query(func.count(func.distinct(Event.track_id)))
        .join(EventRegistration, EventRegistration.event_id == Event.id)
        .filter(
            EventRegistration.user_id == user.id,
            EventRegistration.checked_in_at.isnot(None),
        )
        .scalar()
        or 0
    )
    return jsonify(
        {
            "stats": {
                "events_attended": attended,
                "upcoming_events": len(upcoming),
                "tracks_visited": int(tracks),
                "vehicles": len(cars),
            },
            "waiver_alert": waiver_alert,
            "inspection_qr": user.static_qr_code,
            "upcoming_events": [_event_payload(event) for event in upcoming],
            "garage": [_car_payload(car) for car in cars],
        }
    )


@mobile_api_bp.get("/driver/runs")
@mobile_login_required("user")
def driver_runs():
    user = g.mobile_user
    runs = (
        TrackRun.query.options(
            selectinload(TrackRun.participants).selectinload(TrackRunParticipant.car),
            selectinload(TrackRun.participants).selectinload(TrackRunParticipant.driver),
            selectinload(TrackRun.videos),
            selectinload(TrackRun.event),
            selectinload(TrackRun.track),
        )
        .join(TrackRunParticipant, TrackRunParticipant.run_id == TrackRun.id)
        .filter(
            TrackRunParticipant.driver_id == user.id,
            TrackRun.status == "completed",
        )
        .order_by(TrackRun.started_at.desc(), TrackRun.id.desc())
        .limit(250)
        .all()
    )
    run_ids = [run.id for run in runs]
    shared_run_ids = {
        run_id
        for (run_id,) in db.session.query(SocialPost.track_run_id)
        .filter(
            SocialPost.user_id == user.id,
            SocialPost.track_run_id.in_(run_ids or {-1}),
        )
        .all()
    }
    return jsonify(
        {
            "runs": [
                _driver_run_payload(run, user.id, shared_run_ids) for run in runs
            ]
        }
    )


def _driver_run_for_user(run_id, user_id):
    return (
        TrackRun.query.options(
            selectinload(TrackRun.participants).selectinload(TrackRunParticipant.car),
            selectinload(TrackRun.participants).selectinload(TrackRunParticipant.driver),
            selectinload(TrackRun.videos),
            selectinload(TrackRun.event),
            selectinload(TrackRun.track),
        )
        .join(TrackRunParticipant, TrackRunParticipant.run_id == TrackRun.id)
        .filter(
            TrackRun.id == run_id,
            TrackRun.status == "completed",
            TrackRunParticipant.driver_id == user_id,
        )
        .first()
    )


@mobile_api_bp.get("/driver/runs/<int:run_id>")
@mobile_login_required("user")
def driver_run_detail(run_id):
    user = g.mobile_user
    run = _driver_run_for_user(run_id, user.id)
    if not run:
        return _json_error("Run not found.", 404, "run_not_found")
    shared = SocialPost.query.filter_by(user_id=user.id, track_run_id=run.id).first()
    return jsonify(
        {
            "run": _driver_run_payload(
                run, user.id, {run.id} if shared else set()
            )
        }
    )


@mobile_api_bp.post("/driver/runs/<int:run_id>/share")
@mobile_login_required("user")
def driver_run_share(run_id):
    user = g.mobile_user
    run = _driver_run_for_user(run_id, user.id)
    if not run:
        return _json_error("Run not found.", 404, "run_not_found")
    if run.event and run.event.event_type == "private":
        return _json_error("Private day runs are available to registered attendees.", 403, "private_run")
    existing = SocialPost.query.filter_by(user_id=user.id, track_run_id=run.id).first()
    if existing:
        return jsonify(
            {
                "message": "This run is already on your feed.",
                "post_id": existing.id,
                "shared": True,
            }
        )
    event_name = run.event.event_name if run.event else "Track session"
    post = SocialPost(
        user_id=user.id,
        event_id=run.event_id,
        track_run_id=run.id,
        post_type="run_share",
        title="Shared a run",
        body=f"{event_name} at {run.track.name}",
    )
    db.session.add(post)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = SocialPost.query.filter_by(
            user_id=user.id, track_run_id=run.id
        ).first()
        return jsonify(
            {
                "message": "This run is already on your feed.",
                "post_id": existing.id if existing else None,
                "shared": True,
            }
        )
    return jsonify(
        {
            "message": "Run shared to your feed.",
            "post_id": post.id,
            "shared": True,
        }
    ), 201


@mobile_api_bp.get("/driver/community")
@mobile_login_required("user")
def driver_community():
    user = g.mobile_user
    blocked_ids = _community_blocked_user_ids(user.id)
    boundary = _community_feed_boundary(request.args.get("cursor"))
    if boundary is False:
        return _json_error("That feed cursor is invalid.", 400, "invalid_cursor")
    community_view = (request.args.get("view") or "all").strip().lower()
    if community_view not in {"all", "mine", "track", "builds"}:
        community_view = "all"

    connection_rows = (
        DriverConnection.query.filter(
            or_(
                DriverConnection.user_one_id == user.id,
                DriverConnection.user_two_id == user.id,
            )
        )
        .order_by(DriverConnection.updated_at.desc())
        .all()
    )
    connection_rows = [
        connection
        for connection in connection_rows
        if _community_counterpart_id(connection, user.id) not in blocked_ids
    ]
    counterpart_ids = {
        _community_counterpart_id(connection, user.id) for connection in connection_rows
    }
    accepted_ids = {
        _community_counterpart_id(connection, user.id)
        for connection in connection_rows
        if connection.status == "accepted"
    }
    users_by_id = {
        row.id: row
        for row in User.query.filter(
            User.id.in_(counterpart_ids or {-1}),
            User.deleted_at.is_(None),
            User.community_suspended_at.is_(None),
        ).all()
    }
    connection_rows = [
        connection
        for connection in connection_rows
        if _community_counterpart_id(connection, user.id) in users_by_id
    ]
    counterpart_ids = {
        _community_counterpart_id(connection, user.id) for connection in connection_rows
    }
    accepted_ids = {
        _community_counterpart_id(connection, user.id)
        for connection in connection_rows
        if connection.status == "accepted"
    }

    post_user_ids = {user.id} if community_view == "mine" else accepted_ids | {user.id}
    post_query = SocialPost.query.filter(SocialPost.user_id.in_(post_user_ids or {-1}), visible_community_run_posts())
    share_query = SocialShare.query.join(
        SocialPost, SocialPost.id == SocialShare.post_id
    ).filter(
        SocialShare.user_id.in_(post_user_ids or {-1}),
        SocialPost.user_id.in_(post_user_ids or {-1}),
        visible_community_run_posts(),
    )
    if community_view == "track":
        post_query = post_query.filter(SocialPost.post_type == "event_signup")
        share_query = share_query.filter(SocialPost.post_type == "event_signup")
    elif community_view == "builds":
        post_query = post_query.filter(SocialPost.post_type == "car_spotlight")
        share_query = share_query.filter(SocialPost.post_type == "car_spotlight")
    if boundary:
        post_query = post_query.filter(
            _community_before_boundary(
                SocialPost.created_at, SocialPost.id, "post", boundary
            )
        )
        share_query = share_query.filter(
            _community_before_boundary(
                SocialShare.created_at, SocialShare.id, "share", boundary
            )
        )
    candidate_limit = COMMUNITY_PAGE_SIZE + 1
    posts = (
        post_query.order_by(SocialPost.created_at.desc(), SocialPost.id.desc())
        .limit(candidate_limit)
        .all()
    )
    shares = (
        share_query.order_by(SocialShare.created_at.desc(), SocialShare.id.desc())
        .limit(candidate_limit)
        .all()
    )

    events = (
        Event.query.filter(
            Event.event_type == "public",
            Event.event_date >= _local_today(),
        )
        .order_by(Event.event_date.asc(), Event.event_start_time.asc())
        .limit(8)
        .all()
    )
    upcoming = []
    for event in events:
        registered_ids = {
            registration.user_id
            for registration in EventRegistration.query.filter_by(event_id=event.id).all()
        }
        circle_attendees = [
            _community_user_payload(users_by_id[driver_id])
            for driver_id in accepted_ids & registered_ids
            if driver_id in users_by_id
        ]
        upcoming.append(
            {
                "event": _event_payload(event, include_availability=True),
                "going_count": len(registered_ids),
                "circle_attendees": circle_attendees[:4],
            }
        )

    people_query = (request.args.get("people") or "").strip()[:50]
    suggestion_reasons = {}
    if people_query:
        pattern = f"%{people_query}%"
        suggestion_users = (
            User.query.filter(
                User.username.ilike(pattern),
                User.id.notin_(counterpart_ids | {user.id}),
                User.id.notin_(blocked_ids or {-1}),
                User.deleted_at.is_(None),
                User.community_suspended_at.is_(None),
            )
            .order_by(User.username.asc(), User.id.asc())
            .limit(8)
            .all()
        )
        suggestions = [
            {"user": _community_user_payload(row), "reason": "Username match"}
            for row in suggestion_users
        ]
    else:
        my_event_ids = {
            event_id
            for (event_id,) in db.session.query(EventRegistration.event_id)
            .filter(EventRegistration.user_id == user.id)
            .all()
        }
        if my_event_ids:
            shared_event_rows = (
                db.session.query(EventRegistration.user_id, Event.event_name)
                .join(Event, Event.id == EventRegistration.event_id)
                .filter(
                    EventRegistration.event_id.in_(my_event_ids),
                    EventRegistration.user_id != user.id,
                )
                .order_by(Event.event_date.desc())
                .all()
            )
            for driver_id, event_name in shared_event_rows:
                suggestion_reasons.setdefault(driver_id, f"Shared event: {event_name}")
        my_track_ids = {
            track_id
            for (track_id,) in db.session.query(TrackSubscription.track_id)
            .filter(TrackSubscription.user_id == user.id)
            .all()
        }
        if my_track_ids:
            shared_track_rows = (
                db.session.query(TrackSubscription.user_id, Track.name)
                .join(Track, Track.id == TrackSubscription.track_id)
                .filter(
                    TrackSubscription.track_id.in_(my_track_ids),
                    TrackSubscription.user_id != user.id,
                )
                .order_by(Track.name.asc())
                .all()
            )
            for driver_id, track_name in shared_track_rows:
                suggestion_reasons.setdefault(driver_id, f"Also follows {track_name}")
        suggestion_ids = set(suggestion_reasons) - counterpart_ids - blocked_ids - {user.id}
        suggestion_users = (
            User.query.filter(
                User.id.in_(suggestion_ids),
                User.deleted_at.is_(None),
                User.community_suspended_at.is_(None),
            )
            .order_by(User.username.asc(), User.id.asc())
            .limit(8)
            .all()
            if suggestion_ids
            else []
        )
        suggestions = [
            {
                "user": _community_user_payload(row),
                "reason": suggestion_reasons.get(row.id, "Shared track activity"),
            }
            for row in suggestion_users
        ]

    accepted = [
        _community_connection_payload(connection, user.id, users_by_id)
        for connection in connection_rows
        if connection.status == "accepted"
    ]
    received = [
        _community_connection_payload(connection, user.id, users_by_id)
        for connection in connection_rows
        if connection.status == "pending" and connection.requested_by_user_id != user.id
    ]
    sent = [
        _community_connection_payload(connection, user.id, users_by_id)
        for connection in connection_rows
        if connection.status == "pending" and connection.requested_by_user_id == user.id
    ]
    visible_comment_user_ids = accepted_ids | {user.id}
    my_post_ids = {
        post_id
        for (post_id,) in db.session.query(SocialPost.id)
        .filter(SocialPost.user_id == user.id, visible_community_run_posts())
        .all()
    }
    activity = []
    if my_post_ids and accepted_ids:
        recent_comments = (
            SocialComment.query.filter(
                SocialComment.post_id.in_(my_post_ids),
                SocialComment.user_id.in_(accepted_ids),
            )
            .order_by(SocialComment.created_at.desc())
            .limit(12)
            .all()
        )
        recent_reactions = (
            SocialReaction.query.filter(
                SocialReaction.post_id.in_(my_post_ids),
                SocialReaction.user_id.in_(accepted_ids),
            )
            .order_by(SocialReaction.created_at.desc())
            .limit(12)
            .all()
        )
        recent_shares = (
            SocialShare.query.filter(
                SocialShare.post_id.in_(my_post_ids),
                SocialShare.user_id.in_(accepted_ids),
            )
            .order_by(SocialShare.created_at.desc())
            .limit(12)
            .all()
        )
        for comment in recent_comments:
            activity.append(
                {
                    "id": f"comment-{comment.id}",
                    "type": "comment",
                    "created_at": _iso(comment.created_at),
                    "actor": _community_user_payload(comment.author),
                    "post_id": comment.post_id,
                    "detail": comment.body,
                }
            )
        for reaction in recent_reactions:
            activity.append(
                {
                    "id": f"reaction-{reaction.id}",
                    "type": "reaction",
                    "created_at": _iso(reaction.created_at),
                    "actor": _community_user_payload(reaction.user),
                    "post_id": reaction.post_id,
                    "detail": reaction.reaction,
                }
            )
        for share in recent_shares:
            activity.append(
                {
                    "id": f"share-{share.id}",
                    "type": "share",
                    "created_at": _iso(share.created_at),
                    "actor": _community_user_payload(share.user),
                    "post_id": share.post_id,
                    "detail": share.body,
                }
            )
        activity.sort(key=lambda item: item["created_at"] or "", reverse=True)
        activity = activity[:20]
    feed_rows = [
        (post.created_at, COMMUNITY_FEED_KIND_ORDER["post"], post.id, "post", post)
        for post in posts
    ]
    feed_rows.extend(
        (
            share.created_at,
            COMMUNITY_FEED_KIND_ORDER["share"],
            share.id,
            "share",
            share,
        )
        for share in shares
    )
    feed_rows.sort(key=lambda item: item[:3], reverse=True)
    page_rows = feed_rows[:COMMUNITY_PAGE_SIZE]
    feed_items = [
        _community_post_payload(item, visible_comment_user_ids, viewer_user_id=user.id)
        if kind == "post"
        else _community_share_payload(item, visible_comment_user_ids, user.id)
        for _, _, _, kind, item in page_rows
    ]
    has_more = len(feed_rows) > COMMUNITY_PAGE_SIZE
    next_cursor = (
        _community_feed_cursor(page_rows[-1][3], page_rows[-1][4])
        if has_more and page_rows
        else None
    )
    my_blocks = UserBlock.query.filter_by(blocker_user_id=user.id).all()
    blocked_users_by_id = {
        row.id: row
        for row in User.query.filter(
            User.id.in_({block.blocked_user_id for block in my_blocks} or {-1}),
            User.deleted_at.is_(None),
        ).all()
    }
    return jsonify(
        {
            "me": _community_user_payload(user),
            "view": community_view,
            "posts": feed_items,
            "next_cursor": next_cursor,
            "connections": accepted,
            "received_requests": received,
            "sent_requests": sent,
            "suggestions": suggestions,
            "events": upcoming,
            "activity": activity,
            "blocked_users": [
                _community_user_payload(blocked_users_by_id[block.blocked_user_id])
                for block in my_blocks
                if block.blocked_user_id in blocked_users_by_id
            ],
        }
    )


@mobile_api_bp.post("/driver/community/posts")
@mobile_login_required("user")
def driver_community_post_create():
    user = g.mobile_user
    body = request.get_json(silent=True) or {}
    post_body = (body.get("body") or "").strip()
    image_data = body.get("image")
    if not post_body and not image_data:
        return _json_error(
            "Write something or add a photo before posting.", 400, "empty_post"
        )
    if len(post_body) > 600:
        return _json_error(
            "Community posts must be 600 characters or fewer.", 400, "post_too_long"
        )
    moderation_error = community_text_error(post_body)
    if moderation_error:
        return _json_error(moderation_error, 400, "content_not_allowed")
    image_url = None
    if image_data:
        image_file, error = _mobile_image_file(image_data, f"post-{user.id}")
        if error:
            return _json_error(error, 400, "invalid_image")
        image_url = _mobile_upload_image(image_file, f"community/{user.id}")
    post = SocialPost(
        user_id=user.id,
        post_type="driver_update",
        title="Shared a photo" if image_url else "Shared an update",
        body=post_body or None,
        image_url=image_url,
    )
    db.session.add(post)
    db.session.commit()
    return jsonify(
        {
            "post": _community_post_payload(
                post, {user.id}, viewer_user_id=user.id
            ),
            "message": "Update posted.",
        }
    ), 201


@mobile_api_bp.post("/driver/community/posts/<int:post_id>/comments")
@mobile_login_required("user")
def driver_community_comment_create(post_id):
    user = g.mobile_user
    post = db.session.get(SocialPost, post_id)
    if not post:
        return _json_error("Post not found.", 404, "post_not_found")
    if not _community_post_visible_to(post, user):
        return _json_error("Post not found.", 404, "post_not_found")
    comment_body = ((request.get_json(silent=True) or {}).get("body") or "").strip()
    if not comment_body:
        return _json_error("Write a comment before sending.", 400, "empty_comment")
    if len(comment_body) > 400:
        return _json_error(
            "Comments must be 400 characters or fewer.", 400, "comment_too_long"
        )
    moderation_error = community_text_error(comment_body)
    if moderation_error:
        return _json_error(moderation_error, 400, "content_not_allowed")
    comment = SocialComment(post_id=post.id, user_id=user.id, body=comment_body)
    db.session.add(comment)
    db.session.commit()
    return jsonify({"message": "Comment added."}), 201


@mobile_api_bp.post("/driver/community/posts/<int:post_id>/react")
@mobile_login_required("user")
def driver_community_post_react(post_id):
    user = g.mobile_user
    post = db.session.get(SocialPost, post_id)
    if not post or not _community_post_visible_to(post, user):
        return _json_error("Post not found.", 404, "post_not_found")
    existing = SocialReaction.query.filter_by(post_id=post.id, user_id=user.id).first()
    if existing:
        db.session.delete(existing)
        reacted = False
    else:
        db.session.add(SocialReaction(post_id=post.id, user_id=user.id, reaction="like"))
        reacted = True
    db.session.commit()
    return jsonify(
        {
            "reacted": reacted,
            "reaction_count": SocialReaction.query.filter_by(post_id=post.id).count(),
        }
    )


@mobile_api_bp.post("/driver/community/posts/<int:post_id>/share")
@mobile_login_required("user")
def driver_community_post_share(post_id):
    user = g.mobile_user
    source_post = db.session.get(SocialPost, post_id)
    if not source_post or not _community_post_visible_to(source_post, user):
        return _json_error("Post not found.", 404, "post_not_found")
    if source_post.user_id == user.id:
        return _json_error("This post is already on your feed.", 400, "own_post")
    existing = SocialShare.query.filter_by(
        user_id=user.id,
        post_id=source_post.id,
    ).first()
    if existing:
        return jsonify({"message": "This post is already on your feed.", "share_id": existing.id})
    share_body = ((request.get_json(silent=True) or {}).get("body") or "").strip()
    if len(share_body) > 300:
        return _json_error("Share notes must be 300 characters or fewer.", 400, "share_too_long")
    moderation_error = community_text_error(share_body)
    if moderation_error:
        return _json_error(moderation_error, 400, "content_not_allowed")
    shared_post = SocialShare(
        user_id=user.id,
        post_id=source_post.id,
        body=share_body or None,
    )
    db.session.add(shared_post)
    db.session.commit()
    return jsonify({"message": "Shared to your feed.", "share_id": shared_post.id}), 201


@mobile_api_bp.delete("/driver/community/posts/<int:post_id>")
@mobile_login_required("user")
def driver_community_post_delete(post_id):
    user = g.mobile_user
    post = db.session.get(SocialPost, post_id)
    if not post or post.user_id != user.id:
        return _json_error("Post not found.", 404, "post_not_found")
    db.session.delete(post)
    db.session.commit()
    return jsonify({"message": "Post deleted."})


@mobile_api_bp.delete("/driver/community/shares/<int:share_id>")
@mobile_login_required("user")
def driver_community_share_delete(share_id):
    user = g.mobile_user
    share = db.session.get(SocialShare, share_id)
    if not share or share.user_id != user.id:
        return _json_error("Shared post not found.", 404, "share_not_found")
    db.session.delete(share)
    db.session.commit()
    return jsonify({"message": "Shared post removed."})


def _community_report_values(body):
    reason = (body.get("reason") or "").strip().lower()
    details = (body.get("details") or "").strip()
    if reason not in COMMUNITY_REPORT_REASONS:
        return None, None, "Choose a valid reason for the report."
    if len(details) > 500:
        return None, None, "Report details must be 500 characters or fewer."
    return reason, details or None, None


def _notify_community_report(report):
    support_email = current_app.config.get("SUPPORT_EMAIL") or ""
    if not support_email:
        return
    review_url = url_for("admin.community_reports", _external=True)
    message = (
        f"A new {report.content_type} report is waiting in Track Ops.\n\n"
        f"Reason: {report.reason.replace('_', ' ').title()}\n"
        f"Report ID: {report.id}\n"
        f"Review queue: {review_url}"
    )
    try:
        send_email(support_email, "New Track Ops community report", message)
    except Exception:
        current_app.logger.exception("Could not email the community report notification")


@mobile_api_bp.post("/driver/community/posts/<int:post_id>/report")
@mobile_login_required("user")
def driver_community_post_report(post_id):
    user = g.mobile_user
    post = db.session.get(SocialPost, post_id)
    if not post or not _community_post_visible_to(post, user) or post.user_id == user.id:
        return _json_error("Post not found.", 404, "post_not_found")
    reason, details, error = _community_report_values(request.get_json(silent=True) or {})
    if error:
        return _json_error(error, 400, "invalid_report")
    existing = CommunityReport.query.filter_by(
        reporter_user_id=user.id,
        post_id=post.id,
        status="open",
    ).first()
    if not existing:
        report = CommunityReport(
                reporter_user_id=user.id,
                reported_user_id=post.user_id,
                post_id=post.id,
                content_type="post",
                reason=reason,
                details=details,
            )
        db.session.add(report)
        db.session.commit()
        _notify_community_report(report)
    return jsonify({"message": "Report received. Our safety team will review it."})


@mobile_api_bp.post("/driver/community/shares/<int:share_id>/report")
@mobile_login_required("user")
def driver_community_share_report(share_id):
    user = g.mobile_user
    share = db.session.get(SocialShare, share_id)
    if (
        not share
        or not _community_post_visible_to(share.post, user)
        or share.user_id == user.id
        or _community_users_blocked(user.id, share.user_id)
    ):
        return _json_error("Shared post not found.", 404, "share_not_found")
    reason, details, error = _community_report_values(request.get_json(silent=True) or {})
    if error:
        return _json_error(error, 400, "invalid_report")
    existing = CommunityReport.query.filter_by(
        reporter_user_id=user.id,
        share_id=share.id,
        status="open",
    ).first()
    if not existing:
        report = CommunityReport(
                reporter_user_id=user.id,
                reported_user_id=share.user_id,
                post_id=share.post_id,
                share_id=share.id,
                content_type="share",
                reason=reason,
                details=details,
            )
        db.session.add(report)
        db.session.commit()
        _notify_community_report(report)
    return jsonify({"message": "Report received. Our safety team will review it."})


@mobile_api_bp.post("/driver/community/comments/<int:comment_id>/report")
@mobile_login_required("user")
def driver_community_comment_report(comment_id):
    user = g.mobile_user
    comment = db.session.get(SocialComment, comment_id)
    if (
        not comment
        or not _community_post_visible_to(comment.post, user)
        or comment.user_id == user.id
    ):
        return _json_error("Comment not found.", 404, "comment_not_found")
    reason, details, error = _community_report_values(request.get_json(silent=True) or {})
    if error:
        return _json_error(error, 400, "invalid_report")
    existing = CommunityReport.query.filter_by(
        reporter_user_id=user.id,
        comment_id=comment.id,
        status="open",
    ).first()
    if not existing:
        report = CommunityReport(
                reporter_user_id=user.id,
                reported_user_id=comment.user_id,
                post_id=comment.post_id,
                comment_id=comment.id,
                content_type="comment",
                reason=reason,
                details=details,
            )
        db.session.add(report)
        db.session.commit()
        _notify_community_report(report)
    return jsonify({"message": "Report received. Our safety team will review it."})


@mobile_api_bp.post("/driver/community/users/<int:user_id>/report")
@mobile_login_required("user")
def driver_community_user_report(user_id):
    user = g.mobile_user
    reported_user = User.query.filter_by(id=user_id, deleted_at=None).first()
    if not reported_user or reported_user.id == user.id:
        return _json_error("Driver not found.", 404, "driver_not_found")
    reason, details, error = _community_report_values(request.get_json(silent=True) or {})
    if error:
        return _json_error(error, 400, "invalid_report")
    existing = CommunityReport.query.filter_by(
        reporter_user_id=user.id,
        reported_user_id=reported_user.id,
        content_type="user",
        status="open",
    ).first()
    if not existing:
        report = CommunityReport(
                reporter_user_id=user.id,
                reported_user_id=reported_user.id,
                content_type="user",
                reason=reason,
                details=details,
            )
        db.session.add(report)
        db.session.commit()
        _notify_community_report(report)
    return jsonify({"message": "Report received. Our safety team will review it."})


@mobile_api_bp.post("/driver/community/users/<int:user_id>/block")
@mobile_login_required("user")
def driver_community_user_block(user_id):
    user = g.mobile_user
    blocked_user = User.query.filter_by(id=user_id, deleted_at=None).first()
    if not blocked_user or blocked_user.id == user.id:
        return _json_error("Driver not found.", 404, "driver_not_found")
    existing = UserBlock.query.filter_by(
        blocker_user_id=user.id, blocked_user_id=blocked_user.id
    ).first()
    if not existing:
        db.session.add(
            UserBlock(blocker_user_id=user.id, blocked_user_id=blocked_user.id)
        )
    user_one_id, user_two_id = _community_connection_pair(user.id, blocked_user.id)
    DriverConnection.query.filter_by(
        user_one_id=user_one_id, user_two_id=user_two_id
    ).delete(synchronize_session=False)
    db.session.commit()
    return jsonify({"message": f"@{blocked_user.username} is blocked."})


@mobile_api_bp.delete("/driver/community/users/<int:user_id>/block")
@mobile_login_required("user")
def driver_community_user_unblock(user_id):
    user = g.mobile_user
    UserBlock.query.filter_by(
        blocker_user_id=user.id, blocked_user_id=user_id
    ).delete(synchronize_session=False)
    db.session.commit()
    return jsonify({"message": "Driver unblocked."})


@mobile_api_bp.post("/driver/community/connections/<int:user_id>")
@mobile_login_required("user")
def driver_community_connection_request(user_id):
    user = g.mobile_user
    other_user = db.session.get(User, user_id)
    if not other_user:
        return _json_error("Driver not found.", 404, "driver_not_found")
    if other_user.id == user.id:
        return _json_error("You cannot connect with yourself.", 400, "self_connection")
    if _community_users_blocked(user.id, other_user.id):
        return _json_error(
            "This driver is not available for connections.", 409, "connection_blocked"
        )
    user_one_id, user_two_id = _community_connection_pair(user.id, other_user.id)
    existing = DriverConnection.query.filter_by(
        user_one_id=user_one_id,
        user_two_id=user_two_id,
    ).first()
    if existing:
        if existing.status == "accepted":
            return jsonify({"message": "You are already connected."})
        if existing.requested_by_user_id == user.id:
            return jsonify({"message": "Your request is already pending."})
        existing.status = "accepted"
        existing.updated_at = datetime.utcnow()
        db.session.commit()
        return jsonify({"message": f"You are now connected with @{other_user.username}."})
    db.session.add(
        DriverConnection(
            user_one_id=user_one_id,
            user_two_id=user_two_id,
            requested_by_user_id=user.id,
            status="pending",
        )
    )
    db.session.commit()
    return jsonify({"message": "Connection request sent."}), 201


@mobile_api_bp.post("/driver/community/connections/<int:connection_id>/accept")
@mobile_login_required("user")
def driver_community_connection_accept(connection_id):
    user = g.mobile_user
    connection = db.session.get(DriverConnection, connection_id)
    if (
        not connection
        or user.id not in {connection.user_one_id, connection.user_two_id}
        or connection.status != "pending"
        or connection.requested_by_user_id == user.id
    ):
        return _json_error("Connection request not found.", 404, "request_not_found")
    connection.status = "accepted"
    connection.updated_at = datetime.utcnow()
    db.session.commit()
    return jsonify({"message": "Connection accepted."})


@mobile_api_bp.delete("/driver/community/connections/<int:connection_id>")
@mobile_login_required("user")
def driver_community_connection_remove(connection_id):
    user = g.mobile_user
    connection = db.session.get(DriverConnection, connection_id)
    if not connection or user.id not in {connection.user_one_id, connection.user_two_id}:
        return _json_error("Connection not found.", 404, "connection_not_found")
    was_connected = connection.status == "accepted"
    db.session.delete(connection)
    db.session.commit()
    return jsonify(
        {"message": "Connection removed." if was_connected else "Request removed."}
    )


@mobile_api_bp.get("/driver/events")
@mobile_login_required("user")
def driver_events():
    today = _local_today()
    include_past = request.args.get("include_past") == "1"
    access = event_access_for_driver(g.mobile_user.id, from_date=None if include_past else today)
    events = (
        Event.query.options(selectinload(Event.track)).filter(
            or_(
                (Event.event_type == "public") & (Event.event_date >= today),
                Event.id.in_(list(access)),
            ),
        )
        .order_by(Event.event_date, Event.event_start_time, Event.id)
        .all()
    )
    payload = []
    for event in events:
        item = _event_payload(event, include_availability=event.event_date >= today)
        item.update(_driver_event_access_payload(access.get(event.id), event, today))
        payload.append(item)
    return jsonify({"events": payload})


def _driver_event_access_payload(access, event, today):
    owned = access or EventAccess()
    return {
        "has_driver_ticket": owned.driver or bool(owned.private_role),
        "has_event_access": access is not None,
        "ticket_status": owned.label,
        "is_past": event.event_date < today,
    }


def _event_ticket_payload(ticket, *, include_code=True):
    payload = {
        "kind": ticket.kind,
        "ticket_type": ticket.name,
        "checked_in_at": _iso(ticket.checked_in_at),
        "code": ticket.code if include_code else None,
        "qr_value": ticket_verification_url(ticket.code) if include_code else None,
        "wallet": wallet_links_for_ticket(ticket.code) if include_code and ticket.name != "Private day entry" else {},
    }
    return payload


@mobile_api_bp.get("/driver/events/private-rentals")
@mobile_login_required("user")
def driver_private_rentals():
    today = _local_today()
    refresh_rental_calendar()
    slots = (
        PrivateRentalSlot.query.options(selectinload(PrivateRentalSlot.track))
        .filter(
            PrivateRentalSlot.is_active.is_(True),
            PrivateRentalSlot.slot_date >= today,
        )
        .order_by(PrivateRentalSlot.slot_date, PrivateRentalSlot.start_time, PrivateRentalSlot.id)
        .all()
    )
    bookings = active_bookings_by_slot([slot.id for slot in slots])
    slots = customer_rental_slots(slots, bookings)
    tracks = {}
    rentals = []
    for slot in slots:
        booking = bookings.get(slot.id)
        if booking and (booking.user_id != g.mobile_user.id or booking.status == "confirmed"):
            continue
        if slot.track_id not in tracks:
            tracks[slot.track_id] = _driver_rental_track(slot.track)
        rentals.append(_driver_rental_slot(slot, booking, tracks[slot.track_id]))
    return jsonify({"today": today.isoformat(), "rentals": rentals})


def _driver_rental_track(track):
    return {"id": track.id, "name": track.name, "logo_url": _mobile_asset_url(track.logo_image_path)}


def _driver_rental_slot(slot, booking, track):
    return {
        **_rental_slot_details(slot),
        "track": track,
        "status": "booked" if booking and booking.event_id else "held" if booking else "open",
    }


def _driver_rental_booking(booking):
    status = booking.status
    if status == "pending" and not booking_is_active(booking):
        status = "expired" if booking.payment_status == "pending" else booking.payment_status
    return {
        "id": booking.id,
        "slot_id": booking.slot_id,
        "event_id": booking.event_id,
        "status": status,
        "amount": _money(booking.amount_cents),
        "car": _car_payload(booking.car),
        "can_resume": status == "pending" and bool(booking.provider_checkout_url),
        "failure_reason": booking.failure_reason,
        "invite_url": private_rental_invite_url(booking.event, booking.user_id) if status == "confirmed" and booking.event else None,
    }


def _driver_rental_return_url(booking):
    return f"trackops://private-rentals/checkout/{booking.slot_id}"


def _driver_rental_checkout_token(booking):
    return _checkout_serializer().dumps({
        "order_type": "private_rental", "booking_id": booking.id,
        "user_id": booking.user_id, "slot_id": booking.slot_id,
    })


def _driver_rental_checkout_response(booking, status=200, paypal_order=None):
    payload = {
        "booking": _driver_rental_booking(booking),
        "checkout_url": booking.provider_checkout_url if booking.status == "pending" else None,
        "return_url": _driver_rental_return_url(booking),
    }
    body = request.get_json(silent=True) or {}
    if (
        payload["checkout_url"] and booking.payment_method == "paypal"
        and isinstance(body, dict) and body.get("paypal_app_switch") is True
    ):
        from .user_routes import _payment_credentials

        credentials = _payment_credentials(booking.slot.track, "paypal", mode=booking.payment_mode)
        if paypal_order is None and not credentials["merchant_id"]:
            try:
                paypal_order = get_paypal_order(credentials, booking.provider_session_id)
            except PayPalError:
                current_app.logger.warning("PayPal App Switch metadata unavailable for rental %s", booking.id)
        payload["paypal"] = _mobile_paypal_session(
            "rental", booking, credentials, _driver_rental_checkout_token(booking), paypal_order
        )
    return jsonify(payload), status


@mobile_api_bp.get("/driver/private-rentals/slots/<int:slot_id>")
@mobile_login_required("user")
def driver_rental_checkout_details(slot_id):
    from .user_routes import _configured_payment_choices

    slot = db.session.get(PrivateRentalSlot, slot_id)
    if not slot or not slot.is_active or slot.slot_date < _local_today():
        return _json_error("This rental time is no longer available.", 404, "rental_unavailable")
    booking = active_bookings_by_slot([slot.id]).get(slot.id)
    if booking and booking.user_id != g.mobile_user.id:
        return _json_error("This rental time is no longer available.", 409, "rental_unavailable")
    if not booking and rental_day_is_unavailable(slot):
        return _json_error("This rental day is no longer available.", 409, "rental_unavailable")
    cars = Car.query.filter_by(user_id=g.mobile_user.id).order_by(Car.created_at.desc()).all()
    return jsonify({
        "slot": _driver_rental_slot(slot, booking, _driver_rental_track(slot.track)),
        "cars": [_car_payload(car) for car in cars],
        "payment_methods": [
            {"provider": provider, "label": label}
            for provider, label in _configured_payment_choices(slot.track, slot.price_cents)
        ],
        "booking": _driver_rental_booking(booking) if booking else None,
    })


@mobile_api_bp.post("/driver/private-rentals/slots/<int:slot_id>")
@mobile_login_required("user")
def driver_rental_checkout_create(slot_id):
    from .user_routes import (
        _configured_payment_choices, _finalize_private_rental_booking,
        _payment_credentials, _start_private_rental_payment,
    )

    user = g.mobile_user
    existing_slot = db.session.get(PrivateRentalSlot, slot_id)
    if not existing_slot:
        return _json_error("This rental time is no longer available.", 404, "rental_unavailable")
    lock_rental_track(existing_slot.track_id)
    slot = PrivateRentalSlot.query.filter_by(id=slot_id).populate_existing().with_for_update().first()
    if not slot or not slot.is_active or slot.slot_date < _local_today():
        return _json_error("This rental time is no longer available.", 404, "rental_unavailable")
    booking = active_bookings_by_slot([slot.id], for_update=True).get(slot.id)
    if booking:
        if booking.user_id == user.id:
            db.session.commit()
            return _driver_rental_checkout_response(booking)
        return _json_error("Someone else reserved this rental time.", 409, "rental_unavailable")
    if rental_day_is_unavailable(slot):
        return _json_error("This rental day is no longer available.", 409, "rental_unavailable")

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_error("Choose a vehicle and payment method.", 400, "invalid_checkout")
    lines = [CouponLine("rental", slot.price_cents)]
    if body.get("coupon_preview") is True:
        return _mobile_coupon_preview(slot.track_id, lines, body, user.email)
    car_id = body.get("car_id")
    car = Car.query.filter_by(id=car_id, user_id=user.id).first() if type(car_id) is int else None
    if not car:
        return _json_error("Choose one of your vehicles before booking.", 400, "invalid_vehicle")
    price_cents = body.get("price_cents")
    if type(price_cents) is not int or price_cents != slot.price_cents:
        return _json_error("The rental price changed. Refresh the checkout and try again.", 409, "price_changed")
    try:
        quote = checkout_discount(slot.track_id, lines, body, user.email)
    except CouponError as exc:
        return _json_error(str(exc), 400, "invalid_coupon")
    provider = "other" if quote.coupon and quote.total_cents == 0 else body.get("payment_method")
    if not isinstance(provider, str) or (quote.total_cents > 0 or not quote.coupon) and provider not in dict(
        _configured_payment_choices(slot.track, quote.total_cents)
    ):
        return _json_error("Choose an available payment method.", 400, "invalid_payment_method")

    try:
        credentials = _payment_credentials(slot.track, provider)
        booking = create_rental_hold(
            slot, user.id, car.id, provider, credentials["mode"], amount_cents=quote.total_cents,
        )
        reserve_coupon(quote, "rental", booking)
        if booking.amount_cents == 0:
            _finalize_private_rental_booking(booking)
            return _driver_rental_checkout_response(booking, 201)

        token = _driver_rental_checkout_token(booking)
        return_url = _mobile_callback_url(
            "mobile_api.driver_rental_payment_return", booking_id=booking.id, checkout_token=token,
        )
        cancel_url = f"{return_url}&canceled=1"
        if provider == "stripe":
            return_url += "&session_id={CHECKOUT_SESSION_ID}"
        if provider == "paypal" and body.get("paypal_app_switch") is True:
            paypal_order = _start_private_rental_payment(
                booking, return_url, cancel_url, include_paypal_payee=True
            )
        else:
            paypal_order = _start_private_rental_payment(booking, return_url, cancel_url)
        db.session.commit()
        return _driver_rental_checkout_response(booking, 201, paypal_order)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Mobile private rental checkout failed for slot %s", slot_id)
        return _json_error("Rental checkout could not be started. Please try again.", 502, "checkout_start_failed")


@mobile_api_bp.get("/driver/private-rentals/bookings/<int:booking_id>")
@mobile_login_required("user")
def driver_rental_checkout_status(booking_id):
    booking = PrivateRentalBooking.query.filter_by(id=booking_id, user_id=g.mobile_user.id).first()
    if not booking:
        return _json_error("Private rental booking not found.", 404, "booking_not_found")
    return jsonify({"booking": _driver_rental_booking(booking)})


def driver_rental_payment_cancel(booking_id, checkout_token):
    return driver_rental_payment_return(booking_id, checkout_token=checkout_token, canceled=True)


@mobile_api_bp.get("/driver/private-rentals/bookings/<int:booking_id>/payment-return")
def driver_rental_payment_return(booking_id, checkout_token=None, canceled=False):
    from .user_routes import _capture_private_rental_paypal, _finalize_private_rental_booking, _payment_credentials

    try:
        token = _checkout_serializer().loads(checkout_token or request.args.get("checkout_token", ""), max_age=MOBILE_CHECKOUT_SECONDS)
    except (BadSignature, SignatureExpired):
        return _json_error("This checkout return link is invalid or expired.", 401, "invalid_checkout")
    booking = db.session.get(PrivateRentalBooking, booking_id)
    if not booking or token != {
        "order_type": "private_rental", "booking_id": booking.id,
        "user_id": booking.user_id, "slot_id": booking.slot_id,
    }:
        return _json_error("This checkout return link is invalid or expired.", 401, "invalid_checkout")

    if not canceled and request.args.get("canceled") != "1" and booking.payment_status == "pending":
        try:
            if booking.payment_method == "paypal":
                _capture_private_rental_paypal(booking, request.args.get("token", ""))
            elif booking.payment_method == "stripe" and stripe:
                slot = lock_rental_booking(booking)
                session_id = request.args.get("session_id", "")
                if booking.payment_status == "pending" and session_id and session_id == booking.provider_session_id:
                    credentials = _payment_credentials(slot.track, "stripe", mode=booking.payment_mode)
                    checkout = stripe.checkout.Session.retrieve(session_id, api_key=credentials["secret_key"])
                    if (
                        checkout.payment_status == "paid" and checkout.currency == "usd"
                        and checkout.amount_total == booking.amount_cents and checkout.payment_intent
                    ):
                        _finalize_private_rental_booking(booking, transaction_id=checkout.payment_intent)
        except CouponError as exc:
            booking.payment_status = booking.status = "failed"
            booking.failure_reason = str(exc)
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Could not confirm mobile rental payment for booking %s", booking_id)

    return redirect(f"{_driver_rental_return_url(booking)}?{urlencode({'booking_id': booking.id})}")


@mobile_api_bp.route("/driver/private-rentals/invites/<token>", methods=["GET", "POST"])
@mobile_login_required("user")
def driver_private_rental_invite(token):
    event = private_rental_event_for_invite(token, for_update=request.method == "POST")
    return _driver_private_rental_invite_response(event)


@mobile_api_bp.get("/driver/private-rentals/invitations")
@mobile_login_required("user")
def driver_private_rental_invitations():
    return jsonify({"invitations": [
        {"event": _event_payload(event), "host": _rental_guest_payload(event.private_owner)}
        for event in received_private_rental_invites(g.mobile_user.id)
    ]})


@mobile_api_bp.get("/driver/notifications")
@mobile_login_required("user")
def driver_notifications():
    user_id = g.mobile_user.id
    items = private_invite_notifications(user_id)
    payload = {
        "unread_count": sum(invite.read_at is None for _, invite in items),
        "notifications": [
            {
                "id": invite.id,
                "kind": "private_day_invite",
                "read": invite.read_at is not None,
                "host_name": _rental_guest_payload(event.private_owner)["name"],
                "event_id": event.id,
                "event_name": event.event_name,
                "event_date": event.event_date.isoformat(),
                "track_name": event.track.name,
            }
            for event, invite in items
        ],
    }
    return jsonify(payload), 200, {"Cache-Control": "private, no-store"}


@mobile_api_bp.post("/driver/notifications/<int:invitation_id>/open")
@mobile_login_required("user")
def driver_open_notification(invitation_id):
    user_id = g.mobile_user.id
    event_id = mark_private_invite_read(user_id, invitation_id)
    if event_id is None:
        return _json_error("This invitation is no longer available.", 404, "invitation_unavailable")
    return jsonify({"event_id": event_id, "unread_count": unread_private_invites(user_id)}), 200, {"Cache-Control": "private, no-store"}


@mobile_api_bp.route("/driver/private-rentals/invitations/<int:event_id>", methods=["GET", "POST"])
@mobile_login_required("user")
def driver_private_rental_account_invite(event_id):
    event = private_rental_for_invited_driver(event_id, g.mobile_user.id, for_update=request.method == "POST")
    return _driver_private_rental_invite_response(event)


def _driver_private_rental_invite_response(event):
    user = g.mobile_user
    if request.method == "POST":
        from .user_routes import register_private_rental_guest

        body = request.get_json(silent=True)
        car_id = body.get("car_id") if isinstance(body, dict) else None
        try:
            event = register_private_rental_guest(event, user, car_id)
        except RentalInviteError as error:
            db.session.rollback()
            return _json_error(str(error), error.status, error.code)
        return jsonify({"event_id": event.id})

    if not event:
        return _json_error("This private day invitation is invalid.", 404, "invalid_invite")
    registered = EventRegistration.query.filter_by(event_id=event.id, user_id=user.id).first() is not None
    if not registered and not rental_invite_open(event):
        return _json_error("This private day has ended.", 410, "invite_expired")
    cars = Car.query.filter_by(user_id=user.id).order_by(Car.created_at.desc()).all()
    return jsonify({
        "event": _event_payload(event, include_availability=True),
        "cars": [_car_payload(car) for car in cars],
        "registered": registered,
    })


def _rental_guest_payload(driver):
    return {"id": driver.id, "name": f"@{driver.public_username}", "username": driver.public_username}


@mobile_api_bp.route("/driver/private-rentals/events/<int:event_id>/guests", methods=["GET", "POST"])
@mobile_login_required("user")
def driver_private_rental_guests(event_id):
    host_id = g.mobile_user.id
    if request.method == "POST":
        body = request.get_json(silent=True)
        try:
            sent = send_private_rental_invitations(event_id, host_id, body.get("driver_ids") if isinstance(body, dict) else None)
        except RentalInviteError as error:
            db.session.rollback()
            return _json_error(str(error), error.status, error.code)
        return jsonify({"sent": sent})
    event = hosted_private_rental(event_id, host_id)
    if not event:
        return _json_error("Private rental not found.", 404, "rental_not_found")
    accepted, pending = private_rental_guest_list(event)
    return jsonify({
        "event": _event_payload(event, include_availability=True),
        "invite_url": private_rental_invite_url(event, host_id),
        "accepted": [_rental_guest_payload(driver) for driver in accepted],
        "pending": [_rental_guest_payload(driver) for driver in pending],
        "choices": [_rental_guest_payload(driver) for driver in find_private_rental_guests(event, request.args.get("q"))],
    })


@mobile_api_bp.patch("/driver/events/<int:event_id>/private-details")
@mobile_login_required("user")
def driver_private_day_details_update(event_id):
    try:
        event = update_private_day_details(event_id, g.mobile_user.id, request.get_json(silent=True))
    except RentalInviteError as error:
        db.session.rollback()
        return _json_error(str(error), error.status, error.code)
    return jsonify({"name": event.event_name, "guest_notes": event.private_guest_notes})


@mobile_api_bp.get("/driver/events/<int:event_id>")
@mobile_login_required("user")
def driver_event(event_id):
    user = g.mobile_user
    event = db.get_or_404(Event, event_id)
    today = _local_today()
    access = event_access_for_driver(user.id, event_id=event.id).get(event.id)
    if event.event_type == "private" and not access:
        return _json_error("That private event is not available to this account.", 403, "forbidden")
    registration = (
        EventRegistration.query.filter_by(event_id=event.id, user_id=user.id).first()
        if access and (access.driver or access.private_role) else None
    )
    result = _event_payload(event, include_availability=event.event_date >= today)
    result.update(_driver_event_access_payload(access, event, today))
    result["can_view_live_track"] = access is not None
    result["tickets"] = [
        _event_ticket_payload(ticket, include_code=event.event_date >= today)
        for ticket in access.tickets
    ] if access else []
    if event.event_type == "private":
        result["invite_url"] = private_rental_invite_url(event, user.id)
        result["can_manage_guests"] = event.private_owner_user_id == user.id
        result["can_edit_private_day"] = result["can_manage_guests"] and rental_invite_open(event)
        result["guest_notes"] = event.private_guest_notes
    result["registration"] = (
        {
            "checked_in_at": _iso(registration.checked_in_at),
            "ticket_code": registration.checkin_code,
            "car": _car_payload(registration.car),
        }
        if registration
        else None
    )
    if registration:
        waiver_status, _ = event_waiver_status(event, user.id)
        result["waiver_status"] = waiver_status
        result["checklist"] = driver_event_checklist(registration, waiver_status)
    if registration and event.event_date >= _local_today() and confirmed_private_rental(event):
        result["registration"]["qr_value"] = ticket_verification_url(registration.checkin_code)
    vendor_items = (
        SpectatorOrderItem.query.join(SpectatorOrder)
        .filter(
            SpectatorOrderItem.event_id == event.id,
            SpectatorOrderItem.ticket_category == "vendor",
            SpectatorOrder.payment_status == "paid",
        )
        .all()
    )
    result["vendors"] = [
        {
            "id": item.order.vendor.id if item.order.vendor else None,
            "business_name": (
                item.order.vendor.business_name
                if item.order.vendor
                else (item.order.vendor_business_name or "Vendor")
            ),
            "website": item.order.vendor.website if item.order.vendor else None,
            "logo_url": item.order.vendor.logo_image_path if item.order.vendor else None,
        }
        for item in vendor_items
    ]
    return jsonify({"event": result})


@mobile_api_bp.get("/driver/events/<int:event_id>/<any(live,history):view>")
@mobile_login_required("user")
def driver_event_runs(event_id, view):
    from .user_routes import _attendee_can_view_event

    event = db.get_or_404(Event, event_id)
    if not _attendee_can_view_event(event, g.mobile_user.id):
        return _json_error("This event is available to its attendees.", 403, "forbidden")
    payload = _event_live_payload(event, attendee=True) if view == "live" else _event_history_payload(event, attendee=True)
    response = jsonify(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


@mobile_api_bp.post("/driver/events/<int:event_id>/runs/<int:run_id>/vote")
@mobile_login_required("user")
def driver_event_run_vote(event_id, run_id):
    from .user_routes import _attendee_can_view_event

    event = db.get_or_404(Event, event_id)
    user_id = g.mobile_user.id
    if not _attendee_can_view_event(event, user_id):
        return _json_error("This event is available to its attendees.", 403, "forbidden")
    run = TrackRun.query.filter_by(id=run_id, event_id=event.id).first_or_404()
    body = request.get_json(silent=True)
    value = body.get("vote") if isinstance(body, dict) else None
    message, status = record_run_vote(event, run, user_id, value)
    if status != 200:
        return _json_error(message, status)
    return jsonify({"votes": run_vote_summary(run, user_id)})


def _registered_waiver_event(event_id, driver_id):
    registration = EventRegistration.query.filter_by(event_id=event_id, user_id=driver_id).first()
    return db.session.get(Event, event_id) if registration else None


@mobile_api_bp.post("/driver/events/<int:event_id>/waiver/signing")
@mobile_login_required("user")
def driver_event_waiver_signing(event_id):
    from .waiver_routes import get_embedded_signing_link, send_waiver_document

    driver = g.mobile_user
    event = _registered_waiver_event(event_id, driver.id)
    if not event:
        return _json_error("A driver registration is required for this event.", 404, "registration_not_found")
    state, _ = event_waiver_status(event, driver.id, lock=True)
    if state != "missing":
        return jsonify({"status": state})
    template = required_waiver_template_for_event(event)
    if not template:
        return _json_error("This event's waiver is unavailable. Contact the track.", 409, "waiver_unavailable")
    waiver = assign_event_waiver(event, driver.id, template)
    if not waiver.boldsign_document_id or waiver.status not in {"sent", "viewed"}:
        try:
            send_waiver_document(waiver, template, driver)
        except (requests.RequestException, ValueError):
            db.session.rollback()
            current_app.logger.warning("Could not prepare driver waiver for event %s", event_id)
            return _json_error("Could not prepare the waiver. Please try again.", 502, "waiver_send_failed")
        db.session.commit()
        return jsonify({"status": "preparing"}), 202
    waiver_id, document_id = waiver.id, waiver.boldsign_document_id
    signer_email = waiver.boldsign_signer_email or driver.email
    return_url = _mobile_callback_url("waiver.driver_waiver_return", driver_waiver_id=waiver_id)
    db.session.commit()

    try:
        result = get_embedded_signing_link(document_id, signer_email, redirect_url=return_url)
        signing_url = result.get("signLink") or result.get("url") or ""
        parsed = urlsplit(signing_url)
        provider_host = parsed.hostname or ""
        if parsed.scheme != "https" or not provider_host.endswith(".boldsign.com") or parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ValueError("Invalid BoldSign signing URL")
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code in {400, 404, 409, 422}:
            return jsonify({"status": "preparing"}), 202
        return _json_error("Could not open the waiver. Please try again.", 502, "waiver_link_failed")
    except (requests.RequestException, ValueError):
        return _json_error("Could not open the waiver. Please try again.", 502, "waiver_link_failed")

    state, active_waiver = event_waiver_status(event, driver.id, lock=True)
    if state != "missing":
        return jsonify({"status": state})
    if not active_waiver or active_waiver.id != waiver_id or active_waiver.boldsign_document_id != document_id:
        return _json_error("This waiver changed. Reopen the event to sign the current waiver.", 409, "waiver_changed")
    return jsonify({"status": "ready", "waiver_id": waiver_id, "signing_url": signing_url, "return_url": return_url}), 200, {"Cache-Control": "no-store"}


@mobile_api_bp.post("/driver/events/<int:event_id>/waiver/<int:waiver_id>/confirm")
@mobile_login_required("user")
def driver_event_waiver_confirm(event_id, waiver_id):
    from .waiver_routes import _sync_waiver_from_provider

    driver_id = g.mobile_user.id
    event = _registered_waiver_event(event_id, driver_id)
    if not event:
        return _json_error("A driver registration is required for this event.", 404, "registration_not_found")
    _, waiver = event_waiver_status(event, driver_id)
    if not waiver or waiver.id != waiver_id:
        return _json_error("This waiver changed or is no longer available. Reopen the event to continue.", 409, "waiver_changed")
    if _sync_waiver_from_provider(waiver):
        db.session.commit()
    state, current = event_waiver_status(event, driver_id, lock=True)
    if not current or current.id != waiver_id:
        return _json_error("This waiver changed. Reopen the event to sign the current waiver.", 409, "waiver_changed")
    return jsonify({"status": state if state != "missing" else waiver.status})


@mobile_api_bp.get("/driver/events/<int:event_id>/checkout")
@mobile_login_required("user")
def driver_event_checkout(event_id):
    from .user_routes import _configured_payment_choices

    user = g.mobile_user
    event = db.session.get(Event, event_id)
    if not event:
        return _json_error("Event not found.", 404, "event_not_found")
    if event.event_type != "public":
        return _json_error(
            "Private rentals do not use individual driver tickets.",
            400,
            "private_event",
        )
    if event.event_date < _local_today():
        return _json_error("Tickets are no longer available for this event.", 400, "past_event")
    if driver_already_has_ticket(event.id, user.id):
        return _json_error(
            "You already have a driver ticket for this event.",
            409,
            "driver_ticket_exists",
        )
    availability = ticket_availability(event, "driver")
    if availability["sold_out"]:
        return _json_error("Driver tickets are sold out for this event.", 409, "sold_out")

    cars = Car.query.filter_by(user_id=user.id).order_by(Car.created_at.desc()).all()
    payment_choices = _configured_payment_choices(
        event.track, max(0, event.driver_price_cents or 0)
    )
    return jsonify(
        {
            "event": _event_payload(event, include_availability=True),
            "cars": [_car_payload(car) for car in cars],
            "payment_methods": [
                {"provider": provider, "label": label}
                for provider, label in payment_choices
            ],
            "buyer": {
                "name": f"{user.first_name} {user.last_name}".strip(),
                "email": user.email,
            },
        }
    )


@mobile_api_bp.post("/driver/events/<int:event_id>/checkout")
@mobile_login_required("user")
def driver_event_checkout_create(event_id):
    from .user_routes import (
        _configured_payment_choices,
        _finalize_driver_ticket_order,
        _payment_credentials,
    )

    user = g.mobile_user
    body = request.get_json(silent=True) or {}
    event = Event.query.filter_by(id=event_id).with_for_update().first()
    if not event:
        return _json_error("Event not found.", 404, "event_not_found")
    if event.event_type != "public":
        return _json_error(
            "Private rentals do not use individual driver tickets.",
            400,
            "private_event",
        )
    if event.event_date < _local_today():
        return _json_error("Tickets are no longer available for this event.", 400, "past_event")
    if driver_already_has_ticket(event.id, user.id):
        return _json_error(
            "Each driver may purchase only one ticket for this event.",
            409,
            "driver_ticket_exists",
        )
    availability = ticket_availability(event, "driver")
    if availability["sold_out"]:
        return _json_error(
            "The final driver ticket was just purchased.", 409, "sold_out"
        )

    lines = [CouponLine("driver", max(0, event.driver_price_cents or 0), event_id=event.id)]
    if body.get("coupon_preview") is True:
        return _mobile_coupon_preview(event.track_id, lines, body, user.email)

    try:
        car_id = int(body.get("car_id") or 0)
    except (TypeError, ValueError):
        car_id = 0
    car = Car.query.filter_by(id=car_id, user_id=user.id).first()
    if not car:
        return _json_error("Choose a vehicle from your garage.", 400, "invalid_vehicle")

    stale_orders = DriverTicketOrder.query.filter_by(
        event_id=event.id,
        user_id=user.id,
        payment_status="pending",
    ).all()
    try:
        for stale_order in stale_orders:
            cancel_coupon_checkout("driver", stale_order)
        quote = checkout_discount(event.track_id, lines, body, user.email)
    except CouponError as exc:
        db.session.rollback()
        return _json_error(str(exc), 400, "invalid_coupon")
    amount_cents = quote.total_cents
    available_providers = dict(_configured_payment_choices(event.track, amount_cents))
    payment_method = "other" if quote.coupon and amount_cents == 0 else (body.get("payment_method") or "").strip().lower()
    if payment_method not in available_providers and not (quote.coupon and amount_cents == 0):
        return _json_error("Choose an available payment method.", 400, "invalid_payment_method")
    credentials = _payment_credentials(event.track, payment_method)

    for stale_order in stale_orders:
        stale_order.payment_status = "canceled"
        stale_order.status = "canceled"
        stale_order.failure_reason = "Replaced by a new mobile checkout attempt."

    order = DriverTicketOrder(
        event_id=event.id,
        user_id=user.id,
        car_id=car.id,
        amount_cents=amount_cents,
        payment_method=payment_method,
        payment_mode=credentials["mode"],
        payment_status="pending",
        status="pending",
    )
    db.session.add(order)
    db.session.flush()
    reserve_coupon(quote, "driver", order)

    if amount_cents <= 0:
        _finalize_driver_ticket_order(order)
        return jsonify(
            {
                "order": _driver_order_payload(order),
                "completed": True,
                "return_url": _mobile_checkout_app_url(order, "paid").split("?", 1)[0],
            }
        ), 201

    paypal_session = None
    want_paypal_app = body.get("paypal_app_switch") is True
    checkout_token = _mobile_checkout_token(order)
    success_url = url_for(
        "mobile_api.driver_event_checkout_return",
        order_id=order.id,
        checkout_token=checkout_token,
        _external=True,
    )
    cancel_url = url_for(
        "mobile_api.driver_event_checkout_cancel",
        order_id=order.id,
        checkout_token=checkout_token,
        _external=True,
    )

    try:
        if payment_method == "stripe":
            if not stripe or not credentials["secret_key"] or not credentials["webhook_secret"]:
                db.session.rollback()
                return _json_error(
                    "Stripe is not ready for this track.",
                    503,
                    "payment_provider_unavailable",
                )
            checkout = create_driver_stripe_checkout_session(
                stripe,
                order,
                success_url=f"{success_url}&session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=cancel_url,
                api_key=credentials["secret_key"],
            )
            order.provider_session_id = checkout.id
            checkout_url = checkout.url
        elif payment_method == "paypal":
            if not (
                credentials["public_key"]
                and credentials["secret_key"]
                and credentials["webhook_secret"]
            ):
                db.session.rollback()
                return _json_error(
                    "PayPal is not ready for this track.",
                    503,
                    "payment_provider_unavailable",
                )
            paypal_order, checkout_url = create_paypal_order(
                credentials,
                amount_cents,
                f"Driver ticket - {event.event_name}",
                f"driver:{order.id}",
                success_url,
                cancel_url,
                f"mobile-driver-create-{order.id}",
                include_payee=want_paypal_app,
            )
            order.provider_session_id = paypal_order["id"]
            if want_paypal_app:
                paypal_session = _mobile_paypal_session(
                    "driver", order, credentials, checkout_token, paypal_order
                )
        else:
            db.session.rollback()
            return _json_error(
                "That provider cannot confirm online payments yet.",
                400,
                "payment_provider_unavailable",
            )
    except Exception:
        current_app.logger.exception(
            "Mobile driver checkout creation failed for event %s", event.id
        )
        db.session.rollback()
        return _json_error(
            "Payment checkout could not be started. Please try again.",
            502,
            "checkout_start_failed",
        )

    db.session.commit()
    return jsonify(
        {
            "order": _driver_order_payload(order),
            "completed": False,
            "checkout_url": checkout_url,
            "paypal": paypal_session,
            "return_url": _mobile_checkout_app_url(order, "return").split("?", 1)[0],
        }
    ), 201


@mobile_api_bp.get("/driver/orders/<int:order_id>")
@mobile_login_required("user")
def driver_order_status(order_id):
    order = DriverTicketOrder.query.filter_by(
        id=order_id, user_id=g.mobile_user.id
    ).first()
    if not order:
        return _json_error("Order not found.", 404, "order_not_found")
    return jsonify({"order": _driver_order_payload(order)})


@mobile_api_bp.get("/driver/orders/<int:order_id>/payment-cancel")
def driver_event_checkout_cancel(order_id, checkout_token=None):
    order = _mobile_checkout_order(order_id, checkout_token or request.args.get("checkout_token"))
    if not order:
        return _json_error("This checkout return link is invalid or expired.", 401, "invalid_checkout")
    return redirect(_mobile_checkout_app_url(order, "canceled"))


@mobile_api_bp.get("/driver/orders/<int:order_id>/payment-return")
def driver_event_checkout_return(order_id, checkout_token=None):
    from .user_routes import (
        _finalize_driver_ticket_order,
        _payment_credentials,
        _validated_paypal_capture,
    )

    order = _mobile_checkout_order(order_id, checkout_token or request.args.get("checkout_token"))
    if not order:
        return _json_error("This checkout return link is invalid or expired.", 401, "invalid_checkout")
    if effective_payment_status(order) == "paid":
        return redirect(_mobile_checkout_app_url(order, "paid"))
    if order.payment_status == "canceled":
        return redirect(_mobile_checkout_app_url(order, "failed"))

    try:
        Event.query.filter_by(id=order.event_id).with_for_update().one()
        db.session.refresh(order, with_for_update=True)
        if effective_payment_status(order) == "paid":
            return redirect(_mobile_checkout_app_url(order, "paid"))
        if not driver_order_fits_capacity(order):
            order.payment_status = "failed"
            order.status = "failed"
            order.failure_reason = "Driver capacity was reached before payment confirmation."
            db.session.commit()
            return redirect(_mobile_checkout_app_url(order, "failed"))

        credentials = _payment_credentials(
            order.event.track, order.payment_method, mode=order.payment_mode
        )
        if order.payment_method == "stripe":
            session_id = (request.args.get("session_id") or "").strip()
            if not stripe or not session_id or session_id != order.provider_session_id:
                raise ValueError("Stripe checkout session did not match the order.")
            stripe.api_key = credentials["secret_key"]
            checkout = stripe.checkout.Session.retrieve(session_id)
            if (
                checkout.payment_status != "paid"
                or str(checkout.currency or "").lower() != "usd"
                or int(checkout.amount_total or -1) != int(order.amount_cents or 0)
                or not checkout.payment_intent
            ):
                raise ValueError("Stripe payment is not confirmed.")
            _finalize_driver_ticket_order(
                order, transaction_id=str(checkout.payment_intent)
            )
        elif order.payment_method == "paypal":
            paypal_order_id = (request.args.get("token") or "").strip()
            if not paypal_order_id or paypal_order_id != order.provider_session_id:
                raise ValueError("PayPal checkout session did not match the order.")
            guard_coupon_capture("driver", order)
            captured = capture_paypal_order(
                credentials,
                paypal_order_id,
                f"mobile-driver-capture-{order.id}",
            )
            transaction_id = _validated_paypal_capture(
                paypal_capture_details(captured), order.amount_cents
            )
            _finalize_driver_ticket_order(order, transaction_id=transaction_id)
        else:
            raise ValueError("Unsupported mobile payment provider.")
    except CouponError as exc:
        order.payment_status = order.status = "failed"
        order.failure_reason = str(exc)
        db.session.commit()
        return redirect(_mobile_checkout_app_url(order, "failed"))
    except Exception:
        current_app.logger.exception(
            "Mobile driver checkout return could not be confirmed for order %s", order.id
        )
        db.session.rollback()

    status = effective_payment_status(order)
    if status != "paid":
        status = "failed" if order.status == "failed" else "processing"
    return redirect(_mobile_checkout_app_url(order, status))


def _mobile_spectator_ticket_types(event):
    from .user_routes import _get_or_create_default_ticket_type, _ticket_purchase_limit

    ticket_types = (
        SpectatorTicketType.query.filter_by(
            event_id=event.id,
            ticket_category="spectator",
            is_active=True,
        )
        .order_by(SpectatorTicketType.created_at.asc(), SpectatorTicketType.id.asc())
        .all()
    )
    if not ticket_types:
        ticket_types = [_get_or_create_default_ticket_type(event, "spectator")]
    result = []
    for ticket_type in ticket_types:
        purchase_limit, availability = _ticket_purchase_limit(event, ticket_type)
        result.append(
            {
                "id": ticket_type.id,
                "name": ticket_type.name,
                "price": _money(ticket_type.price_cents),
                "max_per_order": max(0, purchase_limit),
                "availability": availability,
            }
        )
    return result


@mobile_api_bp.get("/driver/events/<int:event_id>/spectator-checkout")
@mobile_login_required("user")
def driver_spectator_checkout(event_id):
    from .user_routes import _configured_payment_choices

    user = g.mobile_user
    event = db.session.get(Event, event_id)
    if not event:
        return _json_error("Event not found.", 404, "event_not_found")
    if event.event_type != "public":
        return _json_error(
            "Private rentals do not offer spectator admission.",
            400,
            "private_event",
        )
    if event.event_date < _local_today():
        return _json_error(
            "Spectator tickets are no longer available for this event.",
            400,
            "past_event",
        )
    ticket_types = _mobile_spectator_ticket_types(event)
    purchasable = [item for item in ticket_types if item["max_per_order"] > 0]
    amount_options = [
        int(round(Decimal(str(item["price"])) * 100)) for item in purchasable
    ]
    payment_amount = max(amount_options) if amount_options else 0
    payment_choices = _configured_payment_choices(event.track, payment_amount)
    return jsonify(
        {
            "event": _event_payload(event, include_availability=True),
            "ticket_types": ticket_types,
            "payment_methods": [
                {"provider": provider, "label": label}
                for provider, label in payment_choices
            ],
            "buyer": {
                "name": f"{user.first_name} {user.last_name}".strip(),
                "email": user.email,
            },
        }
    )


@mobile_api_bp.post("/driver/events/<int:event_id>/spectator-checkout")
@mobile_login_required("user")
def driver_spectator_checkout_create(event_id):
    from .user_routes import (
        _configured_payment_choices,
        _finalize_spectator_order,
        _payment_credentials,
        _ticket_purchase_limit,
    )

    user = g.mobile_user
    body = request.get_json(silent=True) or {}
    event = Event.query.filter_by(id=event_id).with_for_update().first()
    if not event:
        return _json_error("Event not found.", 404, "event_not_found")
    if event.event_type != "public":
        return _json_error(
            "Private rentals do not offer spectator admission.",
            400,
            "private_event",
        )
    if event.event_date < _local_today():
        return _json_error(
            "Spectator tickets are no longer available for this event.",
            400,
            "past_event",
        )
    try:
        ticket_type_id = int(body.get("ticket_type_id") or 0)
        quantity = int(body.get("quantity") or 0)
    except (TypeError, ValueError):
        ticket_type_id = 0
        quantity = 0
    ticket_type = SpectatorTicketType.query.filter_by(
        id=ticket_type_id,
        event_id=event.id,
        ticket_category="spectator",
        is_active=True,
    ).first()
    if not ticket_type:
        return _json_error("Choose an available spectator ticket.", 400, "invalid_ticket_type")
    purchase_limit, availability = _ticket_purchase_limit(event, ticket_type)
    if purchase_limit <= 0:
        return _json_error("Spectator tickets are sold out.", 409, "sold_out")
    if quantity < 1 or quantity > purchase_limit:
        return _json_error(
            f"Choose between 1 and {purchase_limit} spectator tickets.",
            400,
            "invalid_quantity",
        )

    lines = [CouponLine("spectator", max(0, int(ticket_type.price_cents or 0)), quantity, event.id)]
    if body.get("coupon_preview") is True:
        return _mobile_coupon_preview(event.track_id, lines, body, user.email)

    pending_orders = (
        SpectatorOrder.query.join(SpectatorOrderItem)
        .filter(
            SpectatorOrder.user_id == user.id,
            SpectatorOrder.payment_status == "pending",
            SpectatorOrderItem.event_id == event.id,
        )
        .all()
    )
    try:
        for pending in pending_orders:
            cancel_coupon_checkout("spectator", pending)
        quote = checkout_discount(event.track_id, lines, body, user.email)
    except CouponError as exc:
        db.session.rollback()
        return _json_error(str(exc), 400, "invalid_coupon")
    total_cents = quote.total_cents
    available_providers = dict(_configured_payment_choices(event.track, total_cents))
    payment_method = "other" if quote.coupon and total_cents == 0 else (body.get("payment_method") or "").strip().lower()
    if payment_method not in available_providers and not (quote.coupon and total_cents == 0):
        return _json_error("Choose an available payment method.", 400, "invalid_payment_method")
    credentials = _payment_credentials(event.track, payment_method)

    for pending in pending_orders:
        pending.payment_status = "canceled"
        pending.status = "canceled"
        pending.failure_reason = "Replaced by a new mobile checkout attempt."

    order = SpectatorOrder(
        order_number=f"SP-{secrets.token_hex(4).upper()}",
        user_id=user.id,
        guest_full_name=f"{user.first_name} {user.last_name}".strip(),
        guest_email=user.email,
        guest_phone=user.phone,
        payment_method=payment_method,
        payment_mode=credentials["mode"],
        payment_status="pending",
        status="pending",
        total_cents=total_cents,
    )
    db.session.add(order)
    db.session.flush()
    reserve_coupon(quote, "spectator", order)
    for _index in range(quantity):
        db.session.add(
            SpectatorOrderItem(
                order_id=order.id,
                event_id=event.id,
                ticket_type_name=ticket_type.name,
                ticket_category="spectator",
                unit_price_cents=quote.units[0],
                quantity=1,
                line_total_cents=quote.units[0],
                qr_code=generate_ticket_code(),
            )
        )
    db.session.flush()

    if total_cents <= 0:
        _finalize_spectator_order(order)
        return jsonify(
            {
                "order": _spectator_order_payload(order),
                "completed": True,
                "return_url": _mobile_spectator_app_url(order, "paid").split("?", 1)[0],
            }
        ), 201

    paypal_session = None
    want_paypal_app = body.get("paypal_app_switch") is True
    checkout_token = _mobile_spectator_checkout_token(order)
    success_url = url_for(
        "mobile_api.driver_spectator_checkout_return",
        order_id=order.id,
        checkout_token=checkout_token,
        _external=True,
    )
    cancel_url = url_for(
        "mobile_api.driver_spectator_checkout_cancel",
        order_id=order.id,
        checkout_token=checkout_token,
        _external=True,
    )

    try:
        if payment_method == "stripe":
            if not stripe or not credentials["secret_key"] or not credentials["webhook_secret"]:
                db.session.rollback()
                return _json_error(
                    "Stripe is not ready for this track.",
                    503,
                    "payment_provider_unavailable",
                )
            checkout = create_spectator_order_stripe_checkout_session(
                stripe,
                order,
                success_url=f"{success_url}&session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=cancel_url,
                api_key=credentials["secret_key"],
            )
            order.provider_session_id = checkout.id
            checkout_url = checkout.url
        elif payment_method == "paypal":
            if not (
                credentials["public_key"]
                and credentials["secret_key"]
                and credentials["webhook_secret"]
            ):
                db.session.rollback()
                return _json_error(
                    "PayPal is not ready for this track.",
                    503,
                    "payment_provider_unavailable",
                )
            paypal_order, checkout_url = create_paypal_order(
                credentials,
                total_cents,
                f"Spectator tickets - {event.event_name}",
                f"spectator:{order.id}",
                success_url,
                cancel_url,
                f"mobile-spectator-create-{order.id}",
                include_payee=want_paypal_app,
            )
            order.provider_session_id = paypal_order["id"]
            if want_paypal_app:
                paypal_session = _mobile_paypal_session(
                    "spectator", order, credentials, checkout_token, paypal_order
                )
        else:
            db.session.rollback()
            return _json_error(
                "That provider cannot confirm online payments yet.",
                400,
                "payment_provider_unavailable",
            )
    except Exception:
        current_app.logger.exception(
            "Mobile spectator checkout creation failed for event %s", event.id
        )
        db.session.rollback()
        return _json_error(
            "Payment checkout could not be started. Please try again.",
            502,
            "checkout_start_failed",
        )

    db.session.commit()
    return jsonify(
        {
            "order": _spectator_order_payload(order),
            "completed": False,
            "checkout_url": checkout_url,
            "paypal": paypal_session,
            "return_url": _mobile_spectator_app_url(order, "return").split("?", 1)[0],
        }
    ), 201


@mobile_api_bp.get("/driver/spectator-orders/<int:order_id>")
@mobile_login_required("user")
def driver_spectator_order_status(order_id):
    order = SpectatorOrder.query.filter_by(
        id=order_id, user_id=g.mobile_user.id
    ).first()
    if not order:
        return _json_error("Order not found.", 404, "order_not_found")
    return jsonify({"order": _spectator_order_payload(order)})


@mobile_api_bp.get("/driver/spectator-orders/<int:order_id>/payment-cancel")
def driver_spectator_checkout_cancel(order_id, checkout_token=None):
    order = _mobile_spectator_checkout_order(
        order_id, checkout_token or request.args.get("checkout_token")
    )
    if not order:
        return _json_error(
            "This checkout return link is invalid or expired.",
            401,
            "invalid_checkout",
        )
    return redirect(_mobile_spectator_app_url(order, "canceled"))


@mobile_api_bp.get("/driver/spectator-orders/<int:order_id>/payment-return")
def driver_spectator_checkout_return(order_id, checkout_token=None):
    from .user_routes import (
        _finalize_spectator_order,
        _payment_credentials,
        _validated_paypal_capture,
    )

    order = _mobile_spectator_checkout_order(
        order_id, checkout_token or request.args.get("checkout_token")
    )
    if not order:
        return _json_error(
            "This checkout return link is invalid or expired.",
            401,
            "invalid_checkout",
        )
    if effective_payment_status(order) == "paid":
        return redirect(_mobile_spectator_app_url(order, "paid"))
    if order.payment_status == "canceled":
        return redirect(_mobile_spectator_app_url(order, "failed"))

    try:
        event_ids = sorted({item.event_id for item in order.items})
        Event.query.filter(Event.id.in_(event_ids)).order_by(Event.id.asc()).with_for_update().all()
        db.session.refresh(order, with_for_update=True)
        if effective_payment_status(order) == "paid":
            return redirect(_mobile_spectator_app_url(order, "paid"))
        if not spectator_order_fits_capacity(order):
            order.payment_status = "failed"
            order.status = "failed"
            order.failure_reason = "Ticket capacity was reached before payment confirmation."
            db.session.commit()
            return redirect(_mobile_spectator_app_url(order, "failed"))

        payment_track = order.items[0].event.track
        credentials = _payment_credentials(
            payment_track, order.payment_method, mode=order.payment_mode
        )
        if order.payment_method == "stripe":
            session_id = (request.args.get("session_id") or "").strip()
            if not stripe or not session_id or session_id != order.provider_session_id:
                raise ValueError("Stripe checkout session did not match the order.")
            stripe.api_key = credentials["secret_key"]
            checkout = stripe.checkout.Session.retrieve(session_id)
            if (
                checkout.payment_status != "paid"
                or str(checkout.currency or "").lower() != "usd"
                or int(checkout.amount_total or -1) != int(order.total_cents or 0)
                or not checkout.payment_intent
            ):
                raise ValueError("Stripe payment is not confirmed.")
            _finalize_spectator_order(
                order, transaction_id=str(checkout.payment_intent)
            )
        elif order.payment_method == "paypal":
            paypal_order_id = (request.args.get("token") or "").strip()
            if not paypal_order_id or paypal_order_id != order.provider_session_id:
                raise ValueError("PayPal checkout session did not match the order.")
            guard_coupon_capture("spectator", order)
            captured = capture_paypal_order(
                credentials,
                paypal_order_id,
                f"mobile-spectator-capture-{order.id}",
            )
            transaction_id = _validated_paypal_capture(
                paypal_capture_details(captured), order.total_cents
            )
            _finalize_spectator_order(order, transaction_id=transaction_id)
        else:
            raise ValueError("Unsupported mobile payment provider.")
    except CouponError as exc:
        order.payment_status = order.status = "failed"
        order.failure_reason = str(exc)
        db.session.commit()
        return redirect(_mobile_spectator_app_url(order, "failed"))
    except Exception:
        current_app.logger.exception(
            "Mobile spectator checkout return could not be confirmed for order %s",
            order.id,
        )
        db.session.rollback()

    status = effective_payment_status(order)
    if status != "paid":
        status = "failed" if order.status == "failed" else "processing"
    return redirect(_mobile_spectator_app_url(order, status))


@mobile_api_bp.get("/driver/rfid")
@mobile_login_required("user")
def driver_rfid():
    from .user_routes import _rfid_payment_choices

    user = g.mobile_user
    cars = Car.query.filter_by(user_id=user.id).order_by(Car.created_at.desc()).all()
    tags = RfidTag.query.filter_by(activated_by_user_id=user.id).order_by(
        RfidTag.activated_at.desc()
    ).all()
    orders = RfidTagOrder.query.filter_by(user_id=user.id).order_by(
        RfidTagOrder.created_at.desc()
    ).limit(25).all()
    active_by_car = {tag.car_id: tag for tag in tags if tag.car_id and tag.status == "active"}
    open_items = (
        RfidTagOrderItem.query.join(RfidTagOrder)
        .filter(
            RfidTagOrder.user_id == user.id,
            RfidTagOrder.payment_status.in_(("pending", "paid")),
            RfidTagOrder.fulfillment_status != "cancelled",
            ~RfidTagOrderItem.tag.has(status="removed"),
        )
        .all()
    )
    ordered_by_car = {item.car_id: item.order for item in open_items}
    settings = db.session.get(RfidTagSettings, 1)
    if not settings:
        settings = RfidTagSettings(id=1, price_cents=0)
        db.session.add(settings)
        db.session.commit()
    return jsonify(
        {
            "unit_price": _money(settings.price_cents),
            "cars": [
                {
                    **_car_payload(car),
                    "tag": (
                        {
                            "id": active_by_car[car.id].id,
                            "serial": active_by_car[car.id].public_serial,
                            "status": active_by_car[car.id].status,
                        }
                        if car.id in active_by_car
                        else None
                    ),
                    "open_order": (
                        {
                            "id": ordered_by_car[car.id].id,
                            "number": ordered_by_car[car.id].order_number,
                            "payment_status": effective_payment_status(ordered_by_car[car.id]),
                            "fulfillment_status": ordered_by_car[car.id].fulfillment_status,
                        }
                        if car.id in ordered_by_car
                        else None
                    ),
                }
                for car in cars
            ],
            "tags": [
                {
                    "id": tag.id,
                    "serial": tag.public_serial,
                    "status": tag.status,
                    "activated_at": _iso(tag.activated_at),
                    "car": _car_payload(tag.car) if tag.car else None,
                }
                for tag in tags
            ],
            "orders": [_rfid_order_payload(order) for order in orders],
            "payment_methods": [
                {"provider": provider, "label": label}
                for provider, label in _rfid_payment_choices()
            ],
            "shipping": {
                "name": f"{user.first_name} {user.last_name}".strip(),
                "street": user.street,
                "city": user.city,
                "state": user.state,
                "postal_code": user.postal_code,
            },
        }
    )


@mobile_api_bp.post("/driver/rfid/activate")
@mobile_login_required("user")
def driver_rfid_activate():
    user = g.mobile_user
    body = request.get_json(silent=True) or {}
    serial = (body.get("serial") or "").strip().upper()
    activation_code = (body.get("activation_code") or "").strip().upper()
    try:
        car_id = int(body.get("car_id") or 0)
    except (TypeError, ValueError):
        car_id = 0
    car = Car.query.filter_by(id=car_id, user_id=user.id).first()
    tag = RfidTag.query.filter_by(public_serial=serial).first()
    if not car:
        return _json_error("Choose a vehicle from your garage.", 400, "invalid_vehicle")
    if RfidTag.query.filter_by(car_id=car.id, status="active").first():
        return _json_error("That vehicle already has an active tag.", 409, "tag_exists")
    if (
        not tag
        or tag.status != "inventory"
        or not check_password_hash(tag.activation_code_hash, activation_code)
    ):
        return _json_error(
            "That tag serial or activation code is invalid.", 400, "invalid_activation"
        )
    ordered_item = RfidTagOrderItem.query.filter_by(rfid_tag_id=tag.id).first()
    if ordered_item and (
        ordered_item.order.user_id != user.id or ordered_item.car_id != car.id
    ):
        return _json_error(
            "That tag was fulfilled for a different vehicle.", 403, "wrong_vehicle"
        )
    tag.car_id = car.id
    tag.activated_by_user_id = user.id
    tag.activated_at = datetime.utcnow()
    tag.status = "active"
    db.session.commit()
    return jsonify({"message": f"{tag.public_serial} is now active on {car.car_year} {car.make} {car.model}."})


@mobile_api_bp.post("/driver/rfid/orders")
@mobile_login_required("user")
def driver_rfid_order_create():
    from .user_routes import (
        _enterprise_payment_credentials,
        _rfid_payment_choices,
    )

    user = g.mobile_user
    body = request.get_json(silent=True) or {}
    raw_car_ids = body.get("car_ids") if isinstance(body.get("car_ids"), list) else []
    try:
        car_ids = list(dict.fromkeys(int(value) for value in raw_car_ids))
    except (TypeError, ValueError):
        car_ids = []
    if not car_ids or len(car_ids) > 10:
        return _json_error("Choose between 1 and 10 vehicles.", 400, "invalid_vehicles")
    cars = Car.query.filter(Car.user_id == user.id, Car.id.in_(car_ids)).all()
    if len(cars) != len(car_ids):
        return _json_error("One of those vehicles is not in your garage.", 400, "invalid_vehicle")
    if RfidTag.query.filter(RfidTag.car_id.in_(car_ids), RfidTag.status == "active").first():
        return _json_error("One of those vehicles already has an active tag.", 409, "tag_exists")

    settings = db.session.get(RfidTagSettings, 1)
    lines = [CouponLine("rfid", max(0, settings.price_cents or 0) if settings else 0, len(cars))]
    if body.get("coupon_preview") is True:
        return _mobile_coupon_preview(None, lines, body, user.email)

    pending_orders = (
        RfidTagOrder.query.join(RfidTagOrderItem)
        .filter(
            RfidTagOrder.user_id == user.id,
            RfidTagOrder.payment_status == "pending",
            RfidTagOrderItem.car_id.in_(car_ids),
        )
        .all()
    )
    try:
        for pending in pending_orders:
            cancel_coupon_checkout("rfid", pending)
        quote = checkout_discount(None, lines, body, user.email)
    except CouponError as exc:
        db.session.rollback()
        return _json_error(str(exc), 400, "invalid_coupon")
    for pending in pending_orders:
        pending.payment_status = "canceled"
        pending.fulfillment_status = "cancelled"
    existing = (
        RfidTagOrderItem.query.join(RfidTagOrder)
        .filter(
            RfidTagOrder.user_id == user.id,
            RfidTagOrder.payment_status == "paid",
            RfidTagOrder.fulfillment_status != "cancelled",
            RfidTagOrderItem.car_id.in_(car_ids),
            ~RfidTagOrderItem.tag.has(status="removed"),
        )
        .first()
    )
    if existing:
        db.session.rollback()
        return _json_error("A tag has already been ordered for one of those vehicles.", 409, "tag_order_exists")

    shipping = body.get("shipping") if isinstance(body.get("shipping"), dict) else {}
    shipping_values = {
        "name": (shipping.get("name") or "").strip(),
        "street": (shipping.get("street") or "").strip(),
        "city": (shipping.get("city") or "").strip(),
        "state": (shipping.get("state") or "").strip(),
        "postal_code": (shipping.get("postal_code") or "").strip(),
    }
    if not all(shipping_values.values()):
        db.session.rollback()
        return _json_error("Enter a complete shipping address.", 400, "shipping_required")

    unit_price_cents = quote.units[0]
    total_cents = quote.total_cents
    choices = _rfid_payment_choices()
    available_providers = {provider for provider, _label in choices}
    payment_method = (body.get("payment_method") or "").strip().lower()
    if total_cents > 0 and payment_method not in available_providers:
        db.session.rollback()
        return _json_error("Choose an available payment method.", 400, "invalid_payment_method")
    if total_cents <= 0:
        payment_method = "free"
        credentials = {"mode": "live"}
    else:
        credentials = _enterprise_payment_credentials(payment_method)

    order = RfidTagOrder(
        order_number=f"RFID-{datetime.utcnow():%Y%m%d}-{secrets.token_hex(3).upper()}",
        user_id=user.id,
        total_cents=total_cents,
        payment_method=payment_method,
        payment_mode=credentials["mode"],
        payment_status="pending",
        fulfillment_status="pending",
        shipping_name=shipping_values["name"][:200],
        shipping_street=shipping_values["street"][:255],
        shipping_city=shipping_values["city"][:100],
        shipping_state=shipping_values["state"][:100],
        shipping_postal_code=shipping_values["postal_code"][:20],
    )
    db.session.add(order)
    db.session.flush()
    reserve_coupon(quote, "rfid", order)
    car_by_id = {car.id: car for car in cars}
    for car_id in car_ids:
        if car_id in car_by_id:
            db.session.add(
                RfidTagOrderItem(
                    order_id=order.id,
                    car_id=car_id,
                    unit_price_cents=unit_price_cents,
                )
            )
    db.session.flush()

    if total_cents <= 0:
        _mark_mobile_rfid_order_paid(order)
        db.session.commit()
        return jsonify({"order": _rfid_order_payload(order), "completed": True}), 201

    paypal_session = None
    want_paypal_app = body.get("paypal_app_switch") is True
    checkout_token = _mobile_rfid_checkout_token(order)
    success_url = url_for(
        "mobile_api.driver_rfid_order_return",
        order_id=order.id,
        checkout_token=checkout_token,
        _external=True,
    )
    cancel_url = url_for(
        "mobile_api.driver_rfid_order_cancel",
        order_id=order.id,
        checkout_token=checkout_token,
        _external=True,
    )
    try:
        if payment_method == "stripe":
            if not stripe or not credentials.get("secret_key") or not credentials.get("webhook_secret"):
                raise ValueError("Stripe is not configured.")
            checkout = create_rfid_stripe_checkout_session(
                stripe,
                order,
                success_url=f"{success_url}&session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=cancel_url,
                api_key=credentials["secret_key"],
            )
            order.provider_session_id = checkout.id
            checkout_url = checkout.url
        elif payment_method == "paypal":
            if not all(credentials.get(key) for key in ("public_key", "secret_key", "webhook_secret")):
                raise ValueError("PayPal is not configured.")
            paypal_order, checkout_url = create_paypal_order(
                credentials,
                total_cents,
                "TrackOps UHF RFID vehicle tags",
                f"rfid:{order.id}",
                success_url,
                cancel_url,
                f"mobile-rfid-create-{order.id}",
                include_payee=want_paypal_app,
            )
            order.provider_session_id = paypal_order["id"]
            if want_paypal_app:
                paypal_session = _mobile_paypal_session(
                    "rfid", order, credentials, checkout_token, paypal_order
                )
        else:
            raise ValueError("Unsupported payment provider.")
    except Exception:
        current_app.logger.exception("Mobile RFID checkout creation failed for order %s", order.id)
        db.session.rollback()
        return _json_error(
            "Payment checkout could not be started. Please try again.",
            502,
            "checkout_start_failed",
        )
    if quote.coupon:
        save_coupon_checkout_url("rfid", order, checkout_url)
    db.session.commit()
    return jsonify(
        {
            "order": _rfid_order_payload(order),
            "completed": False,
            "checkout_url": checkout_url,
            "paypal": paypal_session,
            "return_url": _mobile_rfid_app_url(order, "return").split("?", 1)[0],
        }
    ), 201


@mobile_api_bp.get("/driver/rfid/orders/<int:order_id>")
@mobile_login_required("user")
def driver_rfid_order_status(order_id):
    order = RfidTagOrder.query.filter_by(id=order_id, user_id=g.mobile_user.id).first()
    if not order:
        return _json_error("RFID order not found.", 404, "order_not_found")
    return jsonify({"order": _rfid_order_payload(order)})


@mobile_api_bp.get("/driver/rfid/orders/<int:order_id>/payment-cancel")
def driver_rfid_order_cancel(order_id, checkout_token=None):
    order = _mobile_rfid_checkout_order(order_id, checkout_token or request.args.get("checkout_token"))
    if not order:
        return _json_error("This checkout return link is invalid or expired.", 401, "invalid_checkout")
    db.session.refresh(order, with_for_update=True)
    if effective_payment_status(order) == "paid":
        return redirect(_mobile_rfid_app_url(order, "paid"))
    if order.payment_status == "pending":
        order.payment_status = "canceled"
        order.fulfillment_status = "cancelled"
        db.session.commit()
    return redirect(_mobile_rfid_app_url(order, "canceled"))


@mobile_api_bp.get("/driver/rfid/orders/<int:order_id>/payment-return")
def driver_rfid_order_return(order_id, checkout_token=None):
    from .user_routes import _enterprise_payment_credentials, _validated_paypal_capture

    order = _mobile_rfid_checkout_order(order_id, checkout_token or request.args.get("checkout_token"))
    if not order:
        return _json_error("This checkout return link is invalid or expired.", 401, "invalid_checkout")
    if effective_payment_status(order) == "paid":
        return redirect(_mobile_rfid_app_url(order, "paid"))
    try:
        db.session.refresh(order, with_for_update=True)
        if effective_payment_status(order) == "paid":
            return redirect(_mobile_rfid_app_url(order, "paid"))
        if order.payment_status != "pending":
            return redirect(_mobile_rfid_app_url(order, order.payment_status))
        credentials = _enterprise_payment_credentials(order.payment_method, mode=order.payment_mode)
        if order.payment_method == "stripe":
            session_id = (request.args.get("session_id") or "").strip()
            if not stripe or not session_id or session_id != order.provider_session_id:
                raise ValueError("Stripe checkout session did not match the order.")
            stripe.api_key = credentials["secret_key"]
            checkout = stripe.checkout.Session.retrieve(session_id)
            if (
                checkout.payment_status != "paid"
                or str(checkout.currency or "").lower() != "usd"
                or int(checkout.amount_total or -1) != int(order.total_cents or 0)
                or not checkout.payment_intent
            ):
                raise ValueError("Stripe payment is not confirmed.")
            _mark_mobile_rfid_order_paid(order, str(checkout.payment_intent))
        elif order.payment_method == "paypal":
            paypal_order_id = (request.args.get("token") or "").strip()
            if not paypal_order_id or paypal_order_id != order.provider_session_id:
                raise ValueError("PayPal checkout session did not match the order.")
            guard_coupon_capture("rfid", order)
            captured = capture_paypal_order(
                credentials, paypal_order_id, f"mobile-rfid-capture-{order.id}"
            )
            transaction_id = _validated_paypal_capture(
                paypal_capture_details(captured), order.total_cents
            )
            _mark_mobile_rfid_order_paid(order, transaction_id)
        else:
            raise ValueError("Unsupported payment provider.")
        db.session.commit()
    except CouponError:
        order.payment_status = "failed"
        order.fulfillment_status = "cancelled"
        db.session.commit()
        return redirect(_mobile_rfid_app_url(order, "failed"))
    except Exception:
        current_app.logger.exception(
            "Mobile RFID checkout return could not be confirmed for order %s", order.id
        )
        db.session.rollback()
    status = "paid" if effective_payment_status(order) == "paid" else "processing"
    return redirect(_mobile_rfid_app_url(order, status))


@mobile_api_bp.get("/driver/tickets")
@mobile_login_required("user")
def driver_tickets():
    access = event_access_for_driver(g.mobile_user.id, from_date=_local_today())
    events = Event.query.options(selectinload(Event.track)).filter(Event.id.in_(list(access))).order_by(
        Event.event_date.desc(), Event.id.desc(),
    ).all()
    return jsonify({"tickets": [
        {**_event_ticket_payload(ticket), "event": _event_payload(event)}
        for event in events for ticket in access[event.id].tickets
    ]})


@mobile_api_bp.get("/driver/garage")
@mobile_login_required("user")
def driver_garage():
    cars = Car.query.filter_by(user_id=g.mobile_user.id).order_by(Car.created_at.desc()).all()
    return jsonify({"cars": [_car_payload(car) for car in cars]})


@mobile_api_bp.post("/driver/garage")
@mobile_login_required("user")
def driver_garage_create():
    body = request.get_json(silent=True) or {}
    values, error = _car_values(body)
    if error:
        return _json_error(error, 400, "invalid_vehicle")
    image, error = _mobile_image_file(body.get("image"), "vehicle")
    if error:
        return _json_error(error, 400, "invalid_image")
    car = Car(
        user_id=g.mobile_user.id,
        make=values["make"],
        model=values["model"],
        car_year=values["year"],
        color=values["color"],
        image_url=_mobile_upload_image(image, f"cars/{g.mobile_user.id}") if image else None,
        static_qr_code=secrets.token_hex(24),
    )
    db.session.add(car)
    db.session.flush()
    db.session.add(
        SocialPost(
            user_id=g.mobile_user.id,
            post_type="car_spotlight",
            title=f"@{g.mobile_user.username} added a car",
            body=f"{car.car_year} {car.make} {car.model}",
        )
    )
    db.session.commit()
    return jsonify({"car": _car_payload(car)}), 201


@mobile_api_bp.put("/driver/garage/<int:car_id>")
@mobile_login_required("user")
def driver_garage_update(car_id):
    car = Car.query.filter_by(id=car_id, user_id=g.mobile_user.id).first()
    if not car:
        return _json_error("Vehicle not found.", 404, "vehicle_not_found")
    body = request.get_json(silent=True) or {}
    values, error = _car_values(body)
    if error:
        return _json_error(error, 400, "invalid_vehicle")
    image, error = _mobile_image_file(body.get("image"), "vehicle")
    if error:
        return _json_error(error, 400, "invalid_image")
    if image:
        car.image_url = _mobile_upload_image(image, f"cars/{g.mobile_user.id}")
    car.make = values["make"]
    car.model = values["model"]
    car.car_year = values["year"]
    car.color = values["color"]
    db.session.commit()
    return jsonify({"car": _car_payload(car)})


@mobile_api_bp.delete("/driver/garage/<int:car_id>")
@mobile_login_required("user")
def driver_garage_delete(car_id):
    car = Car.query.filter_by(id=car_id, user_id=g.mobile_user.id).first()
    if not car:
        return _json_error("Vehicle not found.", 404, "vehicle_not_found")
    in_use = EventRegistration.query.filter_by(car_id=car.id).first()
    rental_in_use = PrivateRentalBooking.query.filter(
        PrivateRentalBooking.car_id == car.id,
        PrivateRentalBooking.status.in_(("pending", "confirmed")),
    ).first()
    if in_use or rental_in_use:
        return _json_error(
            "This vehicle is attached to an event or private rental and cannot be deleted.",
            409,
            "vehicle_in_use",
        )
    db.session.delete(car)
    db.session.commit()
    return jsonify({"ok": True})


@mobile_api_bp.get("/vendor/dashboard")
@mobile_login_required("vendor")
def vendor_dashboard():
    vendor = g.mobile_user
    items = (
        SpectatorOrderItem.query.join(SpectatorOrder)
        .filter(
            SpectatorOrder.vendor_id == vendor.id,
            SpectatorOrderItem.ticket_category == "vendor",
        )
        .order_by(SpectatorOrder.created_at.desc())
        .all()
    )
    paid_items = [item for item in items if effective_payment_status(item.order) == "paid"]
    upcoming_events = []
    seen_event_ids = set()
    for item in paid_items:
        if item.event.event_date >= _local_today() and item.event_id not in seen_event_ids:
            seen_event_ids.add(item.event_id)
            upcoming_events.append(_event_payload(item.event))
    profile_fields = (
        vendor.full_name,
        vendor.business_name,
        vendor.phone,
        vendor.business_address,
        vendor.website,
        vendor.logo_image_path,
        vendor.description,
    )
    return jsonify(
        {
            "stats": {
                "tickets": len(paid_items),
                "upcoming_events": len(upcoming_events),
                "profile_percent": round(100 * sum(bool(value) for value in profile_fields) / len(profile_fields)),
            },
            "upcoming_events": upcoming_events,
        }
    )


@mobile_api_bp.get("/admin/dashboard")
@mobile_login_required("admin")
def admin_dashboard():
    return jsonify(
        {
            "stats": {
                "tracks": Track.query.count(),
                "staff": Employee.query.count(),
                "drivers": User.query.count(),
                "vendors": VendorAccount.query.count(),
            }
        }
    )


def _admin_rfid_payload():
    settings = db.session.get(RfidTagSettings, 1) or RfidTagSettings(id=1, price_cents=0)
    tags = RfidTag.query.order_by(RfidTag.created_at.desc()).limit(100).all()
    orders = RfidTagOrder.query.order_by(RfidTagOrder.created_at.desc()).limit(100).all()
    return {
        "unit_price": _money(settings.price_cents),
        "inventory": [
            {
                "id": tag.id,
                "serial": tag.public_serial,
                "epc": tag.epc,
                "tid": tag.tid,
                "status": tag.status,
                "car": _car_payload(tag.car) if tag.car else None,
                "created_at": _iso(tag.created_at),
            }
            for tag in tags
        ],
        "orders": [_rfid_order_payload(order) for order in orders],
    }


@mobile_api_bp.get("/admin/rfid")
@mobile_login_required("admin")
def admin_rfid():
    return jsonify(_admin_rfid_payload())


@mobile_api_bp.put("/admin/rfid/settings")
@mobile_login_required("admin")
def admin_rfid_settings_update():
    raw_price = (request.get_json(silent=True) or {}).get("unit_price")
    try:
        price_cents = int((Decimal(str(raw_price)) * 100).quantize(Decimal("1")))
    except (InvalidOperation, TypeError, ValueError):
        price_cents = -1
    if price_cents < 0:
        return _json_error("Enter a valid non-negative tag price.", 400, "invalid_price")
    settings = db.session.get(RfidTagSettings, 1)
    if not settings:
        settings = RfidTagSettings(id=1)
        db.session.add(settings)
    settings.price_cents = price_cents
    db.session.commit()
    return jsonify({"message": "RFID tag price saved.", **_admin_rfid_payload()})


@mobile_api_bp.post("/admin/rfid/inventory")
@mobile_login_required("admin")
def admin_rfid_inventory_create():
    body = request.get_json(silent=True) or {}
    epc = "".join(ch for ch in (body.get("epc") or "").upper() if ch.isalnum())
    tid = "".join(ch for ch in (body.get("tid") or "").upper() if ch.isalnum()) or None
    if not epc:
        return _json_error("Enter the tag EPC.", 400, "epc_required")
    if RfidTag.query.filter_by(epc=epc).first():
        return _json_error("That EPC is already provisioned.", 409, "epc_exists")
    if tid and RfidTag.query.filter_by(tid=tid).first():
        return _json_error("That TID is already provisioned.", 409, "tid_exists")
    serial = "TAG-" + secrets.token_hex(4).upper()
    activation_code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
    tag = RfidTag(
        epc=epc,
        tid=tid,
        public_serial=serial,
        activation_code_hash=generate_password_hash(activation_code),
    )
    db.session.add(tag)
    db.session.commit()
    return jsonify(
        {
            "message": "Tag added to inventory. Save the one-time activation label now.",
            "issued_tag": {"id": tag.id, "serial": serial, "activation_code": activation_code},
            **_admin_rfid_payload(),
        }
    ), 201


@mobile_api_bp.get("/admin/rfid/orders/<int:order_id>")
@mobile_login_required("admin")
def admin_rfid_order(order_id):
    order = db.session.get(RfidTagOrder, order_id)
    if not order:
        return _json_error("RFID order not found.", 404, "order_not_found")
    available_tags = (
        RfidTag.query.outerjoin(RfidTagOrderItem)
        .filter(
            RfidTag.status == "inventory",
            RfidTag.car_id.is_(None),
            RfidTagOrderItem.id.is_(None),
        )
        .order_by(RfidTag.created_at.asc())
        .all()
    )
    return jsonify(
        {
            "order": _rfid_order_payload(order),
            "available_tags": [
                {"id": tag.id, "serial": tag.public_serial, "epc": tag.epc}
                for tag in available_tags
            ],
        }
    )


@mobile_api_bp.post("/admin/rfid/orders/<int:order_id>/fulfill")
@mobile_login_required("admin")
def admin_rfid_order_fulfill(order_id):
    from .services.email_service import send_email

    order = db.session.get(RfidTagOrder, order_id)
    if not order:
        return _json_error("RFID order not found.", 404, "order_not_found")
    if effective_payment_status(order) != "paid":
        return _json_error("Payment must be confirmed before fulfillment.", 409, "payment_required")
    if order.fulfillment_status == "fulfilled":
        return _json_error("That order has already been fulfilled.", 409, "already_fulfilled")
    assignments = (request.get_json(silent=True) or {}).get("assignments")
    if not isinstance(assignments, dict):
        return _json_error("Assign one inventory tag to every vehicle.", 400, "assignments_required")

    chosen = []
    chosen_tag_ids = set()
    for item in order.items:
        try:
            tag_id = int(assignments.get(str(item.id), assignments.get(item.id)) or 0)
        except (TypeError, ValueError):
            tag_id = 0
        tag = RfidTag.query.filter_by(id=tag_id, status="inventory", car_id=None).first()
        assigned_item = RfidTagOrderItem.query.filter_by(rfid_tag_id=tag_id).first() if tag_id else None
        if not tag or assigned_item or tag_id in chosen_tag_ids:
            return _json_error(
                "Choose a different available inventory tag for every vehicle.",
                400,
                "invalid_assignment",
            )
        activation_code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
        chosen.append((item, tag, activation_code))
        chosen_tag_ids.add(tag_id)

    lines = [f"Your TrackOps RFID order {order.order_number} has been fulfilled.", ""]
    for item, tag, activation_code in chosen:
        lines.extend(
            [
                f"{item.car.car_year} {item.car.make} {item.car.model}",
                f"Tag serial: {tag.public_serial}",
                f"Activation code: {activation_code}",
                "",
            ]
        )
    lines.append(
        "Open RFID Tags in the TrackOps app and enter the serial and activation code for the matching car."
    )
    now = datetime.utcnow()
    for item, tag, activation_code in chosen:
        tag.activation_code_hash = generate_password_hash(activation_code)
        item.rfid_tag_id = tag.id
        item.fulfilled_at = now
    order.fulfillment_status = "fulfilled"
    order.fulfilled_at = now
    db.session.flush()
    try:
        sent = send_email(
            order.buyer.email,
            f"Your RFID tags are ready — {order.order_number}",
            "\n".join(lines),
        )
    except Exception:
        current_app.logger.exception("Mobile RFID fulfillment email failed")
        sent = False
    if not sent:
        db.session.rollback()
        return _json_error(
            "The fulfillment email could not be sent, so the order was not changed.",
            503,
            "email_failed",
        )
    db.session.commit()
    return jsonify({"message": "Order fulfilled and activation codes emailed to the driver.", **_admin_rfid_payload()})


@mobile_api_bp.get("/staff/dashboard")
@mobile_login_required("employee")
def staff_dashboard():
    employee = g.mobile_user
    events = (
        Event.query.filter(
            Event.track_id == employee.track_id,
            Event.event_date >= _local_today(),
        )
        .order_by(Event.event_date.asc(), Event.event_start_time.asc())
        .all()
    )
    event_ids = [event.id for event in events]
    registrations = (
        EventRegistration.query.filter(EventRegistration.event_id.in_(event_ids)).count()
        if event_ids
        else 0
    )
    return jsonify(
        {
            "stats": {
                "upcoming_events": len(events),
                "upcoming_drivers": registrations,
            },
            "events": [_event_payload(event) for event in events],
        }
    )


@mobile_api_bp.get("/staff/events")
@mobile_login_required("employee")
def staff_events():
    events = (
        Event.query.filter(
            Event.track_id == g.mobile_user.track_id,
            Event.event_date >= _local_today() - timedelta(days=1),
        )
        .order_by(Event.event_date.asc(), Event.event_start_time.asc())
        .all()
    )
    return jsonify({"events": [_event_payload(event) for event in events]})


MOBILE_IMAGE_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
MOBILE_IMAGE_LIMIT_BYTES = 8 * 1024 * 1024


def _mobile_image_file(data_url, filename_prefix):
    if not data_url:
        return None, None
    if not isinstance(data_url, str) or ";base64," not in data_url:
        return None, "Choose a valid JPG, PNG, or WebP image."
    header, encoded = data_url.split(",", 1)
    mime_type = header.removeprefix("data:").removesuffix(";base64").lower()
    extension = MOBILE_IMAGE_TYPES.get(mime_type)
    if not extension:
        return None, "Choose a valid JPG, PNG, or WebP image."
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return None, "The selected image could not be read."
    if not raw or len(raw) > MOBILE_IMAGE_LIMIT_BYTES:
        return None, "Images must be smaller than 8 MB."
    return FileStorage(
        stream=BytesIO(raw),
        filename=f"{filename_prefix}.{extension}",
        content_type=mime_type,
    ), None


def _mobile_upload_image(file_storage, key_prefix):
    return upload_public_image(
        file_storage,
        bucket=current_app.config["S3_BUCKET"],
        endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
        access_key=current_app.config["S3_ACCESS_KEY"],
        secret_key=current_app.config["S3_SECRET_KEY"],
        key_prefix=key_prefix,
    )


def _mobile_date(raw_value, label="Date"):
    try:
        value = date.fromisoformat((raw_value or "").strip())
    except (AttributeError, TypeError, ValueError):
        return None, f"{label} is required."
    if value < _local_today():
        return None, f"{label} cannot be in the past."
    return value, None


def _mobile_time(raw_value, required=False):
    value = str(raw_value).strip() if raw_value is not None else ""
    if not value:
        return (None, "Start and end times are required.") if required else (None, None)
    try:
        return datetime.strptime(value, "%H:%M").time(), None
    except (TypeError, ValueError):
        return None, "Choose a valid time."


def _mobile_cents(raw_value, label):
    try:
        value = Decimal(str(raw_value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return None, f"Enter a valid {label.lower()}."
    if not value.is_finite() or value < 0:
        return None, f"{label} cannot be negative."
    return int(value * 100), None


def _mobile_capacity(raw_value, label, minimum=0, maximum=None):
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return None, f"Enter a valid {label.lower()}."
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            return None, f"{label} must be at least {minimum}."
        return None, f"{label} must be between {minimum} and {maximum}."
    return value, None


def _sync_mobile_event_ticket_types(event):
    configurations = (
        ("spectator", "General Admission", event.spectator_price_cents, 10),
        ("vendor", "Vendor Admission", event.vendor_price_cents, 20),
    )
    for category, name, price_cents, max_per_order in configurations:
        db.session.add(
            SpectatorTicketType(
                event_id=event.id,
                name=name,
                ticket_category=category,
                price_cents=max(0, price_cents or 0),
                is_active=True,
                max_per_order=max_per_order,
            )
        )


def _staff_event_planning_payload():
    track_id = g.mobile_user.track_id
    waivers = (
        TrackWaiverTemplate.query.filter_by(track_id=track_id)
        .order_by(TrackWaiverTemplate.title.asc())
        .all()
    )
    default_waiver = next(
        (
            waiver
            for waiver in sorted(
                waivers, key=lambda item: (item.updated_at or item.created_at), reverse=True
            )
            if waiver.is_active and waiver.required_for_checkin
        ),
        None,
    )
    layouts = (
        TrackLayout.query.filter_by(track_id=track_id)
        .order_by(TrackLayout.name.asc())
        .all()
    )
    return {
        "defaults": {
            "event_type": "public",
            "date": _local_today().isoformat(),
            "driver_price": 0,
            "spectator_price": 25,
            "vendor_price": 100,
            "driver_capacity": 50,
            "spectator_capacity": 100,
            "vendor_capacity": 4,
            "default_waiver_id": default_waiver.id if default_waiver else None,
        },
        "waivers": [
            {
                "id": waiver.id,
                "title": waiver.title,
                "is_active": bool(waiver.is_active),
                "required_for_checkin": bool(waiver.required_for_checkin),
            }
            for waiver in waivers
        ],
        "layouts": [
            {
                "id": layout.id,
                "name": layout.name,
                "image_url": _mobile_asset_url(layout.image_path),
            }
            for layout in layouts
        ],
    }


@mobile_api_bp.get("/staff/event-planning")
@mobile_login_required("employee")
def staff_event_planning():
    guard = _mobile_office_guard()
    if guard:
        return guard
    return jsonify(_staff_event_planning_payload())


@mobile_api_bp.post("/staff/events")
@mobile_login_required("employee")
def staff_event_create():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True) or {}
    event_type = (body.get("event_type") or "public").strip().lower()
    if event_type not in {"public", "private"}:
        return _json_error("Choose a valid event type.", 400, "invalid_event_type")
    name = (body.get("name") or "").strip()
    if not name or len(name) > 200:
        return _json_error("Event name is required and must be 200 characters or fewer.", 400, "invalid_name")
    event_date, error = _mobile_date(body.get("date"), "Event date")
    if error:
        return _json_error(error, 400, "invalid_date")
    start_time, start_error = _mobile_time(body.get("start_time"), required=event_type == "private")
    end_time, end_error = _mobile_time(body.get("end_time"), required=event_type == "private")
    if start_error or end_error:
        return _json_error(start_error or end_error, 400, "invalid_time")
    if start_time and end_time and end_time <= start_time:
        return _json_error("End time must be after the start time.", 400, "invalid_time")

    driver_price, error = _mobile_cents(body.get("driver_price"), "Driver price")
    if error:
        return _json_error(error, 400, "invalid_price")
    driver_capacity, error = _mobile_capacity(
        body.get("driver_capacity"), "Driver capacity", minimum=1 if event_type == "private" else 0,
        maximum=500 if event_type == "private" else None,
    )
    if error:
        return _json_error(error, 400, "invalid_capacity")

    track_id = g.mobile_user.track_id
    if event_type == "private":
        try:
            slot = create_private_opening(
                track_id, event_date, name=name, start_time=start_time, end_time=end_time,
                price_cents=driver_price, driver_limit=driver_capacity,
                created_by_employee_id=g.mobile_user.id, approved_closed_dates=_approved_rental_dates(body),
            )
        except RentalScheduleApprovalRequired as approval:
            return _rental_approval_error(approval)
        except RentalInviteError as error:
            return _json_error(str(error), error.status, error.code)
        except IntegrityError:
            db.session.rollback()
            return _json_error("That exact rental slot already exists.", 409, "duplicate_slot")
        return jsonify({"created": "rental_slot", "slot": _rental_slot_payload(slot)}), 201

    spectator_price, error = _mobile_cents(body.get("spectator_price"), "Spectator price")
    if error:
        return _json_error(error, 400, "invalid_price")
    vendor_price, error = _mobile_cents(body.get("vendor_price"), "Vendor price")
    if error:
        return _json_error(error, 400, "invalid_price")
    spectator_capacity, error = _mobile_capacity(body.get("spectator_capacity"), "Spectator capacity")
    if error:
        return _json_error(error, 400, "invalid_capacity")
    vendor_capacity, error = _mobile_capacity(body.get("vendor_capacity"), "Vendor capacity")
    if error:
        return _json_error(error, 400, "invalid_capacity")
    try:
        waiver_id = int(body.get("waiver_id"))
    except (TypeError, ValueError):
        return _json_error("Select the driver waiver required for this event.", 400, "invalid_waiver")
    waiver = TrackWaiverTemplate.query.filter_by(id=waiver_id, track_id=track_id).first()
    if not waiver:
        return _json_error("Select the driver waiver required for this event.", 400, "invalid_waiver")

    lock_rental_track(track_id)
    try:
        automatic_days = prepare_public_event_date(track_id, event_date)
    except RentalInviteError as error:
        return _json_error(str(error), error.status, error.code)
    rental_conflict = not automatic_days and event_conflicts_with_rental_slot(
        track_id, event_date, start_time, end_time
    )
    if rental_conflict:
        return _json_error(
            "This event overlaps private-rental availability. Remove that slot or choose another date and time.",
            409,
            "rental_conflict",
        )

    layout_mode = (body.get("layout_mode") or "default").strip().lower()
    layout_id = None
    layout_file = None
    if layout_mode == "existing":
        try:
            selected_layout_id = int(body.get("layout_id"))
        except (TypeError, ValueError):
            return _json_error("Choose a valid track layout.", 400, "invalid_layout")
        selected_layout = TrackLayout.query.filter_by(
            id=selected_layout_id, track_id=track_id
        ).first()
        if not selected_layout:
            return _json_error("Choose a valid track layout.", 400, "invalid_layout")
        layout_id = selected_layout.id
    elif layout_mode in {"upload", "draw"}:
        layout_file, error = _mobile_image_file(
            body.get("layout_image"), "drawn_layout" if layout_mode == "draw" else "uploaded_layout"
        )
        if error:
            return _json_error(error, 400, "invalid_layout_image")
        layout_name = (body.get("layout_name") or name).strip()
        if not layout_name or len(layout_name) > 120:
            return _json_error("Layout name is required and must be 120 characters or fewer.", 400, "invalid_layout_name")
        if TrackLayout.query.filter_by(track_id=track_id, name=layout_name).first():
            return _json_error("A track layout with that name already exists.", 409, "duplicate_layout")
    elif layout_mode != "default":
        return _json_error("Choose a valid layout source.", 400, "invalid_layout")

    thumbnail_file, error = _mobile_image_file(body.get("thumbnail_image"), "event_thumbnail")
    if error:
        return _json_error(error, 400, "invalid_thumbnail")
    event = Event(
        track_id=track_id,
        event_type="public",
        event_name=name,
        event_date=event_date,
        driver_price_cents=driver_price,
        spectator_price_cents=spectator_price,
        vendor_price_cents=vendor_price,
        driver_capacity=driver_capacity,
        spectator_capacity=spectator_capacity,
        vendor_capacity=vendor_capacity,
        event_start_time=start_time,
        event_end_time=end_time,
        waiver_template_id=waiver.id,
        track_layout_id=layout_id,
    )
    try:
        if layout_file:
            layout = TrackLayout(track_id=track_id, name=(body.get("layout_name") or name).strip())
            layout.image_path = _mobile_upload_image(layout_file, f"track_layouts/{track_id}")
            db.session.add(layout)
            db.session.flush()
            event.track_layout_id = layout.id
        if thumbnail_file:
            event.thumbnail_image_path = _mobile_upload_image(
                thumbnail_file, f"events/{track_id}"
            )
        db.session.add(event)
        db.session.flush()
        _sync_mobile_event_ticket_types(event)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Could not create event from mobile app")
        return _json_error("The event could not be created. Try again.", 500, "event_create_failed")
    return jsonify({"created": "event", "event": _event_payload(event, include_availability=True)}), 201


def _rental_slot_details(slot):
    return {
        "id": slot.id,
        "name": slot.name,
        "date": slot.slot_date.isoformat(),
        "start_time": _time_value(slot.start_time),
        "end_time": _time_value(slot.end_time),
        "price": _money(slot.price_cents),
        "driver_limit": slot.driver_limit,
    }


def _rental_slot_payload(slot, booking=None):
    status = "booked" if booking and booking.status == "confirmed" else "held" if booking else "open"
    return {
        **_rental_slot_details(slot),
        "automatic": slot.automatic,
        "status": status,
        "booking": (
            {
                "id": booking.id,
                "name": f"{booking.buyer.first_name} {booking.buyer.last_name}".strip(),
                "event_id": booking.event_id,
            }
            if booking
            else None
        ),
    }


def _staff_rental_payload(raw_month=None):
    track_id = g.mobile_user.track_id
    calendar = rental_month_context(raw_month, today=_local_today())
    next_month = (calendar["first"] + timedelta(days=32)).replace(day=1)
    month_slots = (
        PrivateRentalSlot.query.filter(
            PrivateRentalSlot.track_id == track_id,
            PrivateRentalSlot.slot_date >= calendar["first"],
            PrivateRentalSlot.slot_date < next_month,
            PrivateRentalSlot.is_active.is_(True),
        )
        .order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc())
        .all()
    )
    upcoming_slots = (
        PrivateRentalSlot.query.filter(
            PrivateRentalSlot.track_id == track_id,
            PrivateRentalSlot.slot_date >= _local_today(),
            PrivateRentalSlot.is_active.is_(True),
        )
        .order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc())
        .limit(80)
        .all()
    )
    all_slots = {slot.id: slot for slot in [*month_slots, *upcoming_slots]}
    bookings = active_bookings_by_slot(list(all_slots))
    month_slots = customer_rental_slots(month_slots, bookings)
    upcoming_slots = customer_rental_slots(upcoming_slots, bookings)
    events = (
        Event.query.filter(
            Event.track_id == track_id,
            Event.event_date >= calendar["first"],
            Event.event_date < next_month,
        )
        .order_by(Event.event_date.asc(), Event.event_start_time.asc())
        .all()
    )
    return {
        "month": {
            "value": calendar["month_value"],
            "label": calendar["label"],
            "previous": calendar["previous_value"],
            "next": calendar["next_value"],
        },
        "today": _local_today().isoformat(),
        "max_batch_days": MAX_RENTAL_BATCH_DAYS,
        "policy": rental_policy_payload(track_id, calendar["month_value"]),
        "slots": [
            _rental_slot_payload(slot, bookings.get(slot.id)) for slot in month_slots
        ],
        "upcoming": [
            _rental_slot_payload(slot, bookings.get(slot.id)) for slot in upcoming_slots
        ],
        "events": [
            {
                "id": event.id,
                "name": event.event_name,
                "date": event.event_date.isoformat(),
                "type": event.event_type,
                "start_time": _time_value(event.event_start_time),
                "end_time": _time_value(event.event_end_time),
            }
            for event in events
        ],
    }


@mobile_api_bp.get("/staff/private-rentals")
@mobile_login_required("employee")
def staff_private_rentals():
    guard = _mobile_office_guard()
    if guard:
        return guard
    refresh_rental_calendar(g.mobile_user.track_id)
    return jsonify(_staff_rental_payload(request.args.get("month")))


@mobile_api_bp.put("/staff/private-rentals/automatic")
@mobile_login_required("employee")
def staff_rental_automatic():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
        return _json_error("Choose whether to open dates automatically.", 400, "invalid_policy")
    try:
        save_rental_policy(g.mobile_user.track_id, body, enabled=body["enabled"])
    except RentalInviteError as error:
        return _json_error(str(error), error.status, error.code)
    return jsonify(_staff_rental_payload(request.args.get("month")))


@mobile_api_bp.post("/staff/private-rentals/schedule")
@mobile_login_required("employee")
def staff_rental_schedule():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True)
    try:
        result = save_rental_schedule(
            g.mobile_user.track_id, body, created_by_employee_id=g.mobile_user.id,
            approved_closed_dates=_approved_rental_dates(body),
        )
    except RentalScheduleApprovalRequired as approval:
        return _rental_approval_error(approval)
    except RentalInviteError as error:
        return _json_error(str(error), error.status, error.code)
    except (IntegrityError, OperationalError) as error:
        db.session.rollback()
        if isinstance(error, OperationalError) and (not error.orig.args or error.orig.args[0] not in (1205, 1213)):
            raise
        return _json_error("The calendar changed. Try saving again.", 409, "rental_calendar_changed")
    month = result["first_date"][:7] if result else request.args.get("month")
    return jsonify({**_staff_rental_payload(month), "result": result})


@mobile_api_bp.put("/staff/private-rentals/override")
@mobile_login_required("employee")
def staff_rental_override():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_error("Choose a date and an availability option.", 400, "invalid_override")
    try:
        if body.get("action") == "reopen":
            day = rental_date(body.get("date"), max_days=None)
            reopen_rental_dates(g.mobile_user.track_id, [day])
        else:
            day = rental_date(body.get("date"))
            save_rental_override(g.mobile_user.track_id, day, body.get("action"), body)
    except RentalInviteError as error:
        return _json_error(str(error), error.status, error.code)
    return jsonify(_staff_rental_payload(day.strftime("%Y-%m")))


def _staff_rental_booking_payload(booking):
    return {
        "id": booking.id, "date": booking.slot.slot_date.isoformat(),
        "name": booking.event.event_name if booking.event else booking.slot.name,
        "buyer_name": f"{booking.buyer.first_name} {booking.buyer.last_name}",
        "start_time": _time_value(booking.slot.start_time), "end_time": _time_value(booking.slot.end_time),
        "amount_cents": booking.amount_cents, "method": booking.payment_method, "mode": booking.payment_mode,
        "can_move": bool(booking.event and booking.status == "confirmed" and booking.slot.slot_date >= _local_today()),
        "can_refund": can_refund_rental(booking), "refund": rental_refund_payload(booking),
    }


@mobile_api_bp.route("/staff/private-rentals/bookings/<int:booking_id>", methods=["GET", "POST"])
@mobile_login_required("employee")
def staff_manage_rental_booking(booking_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    track_id = g.mobile_user.track_id
    try:
        booking = office_rental_booking(track_id, booking_id)
        if request.method == "POST":
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return _json_error("Choose a booking action.", 400, "invalid_action")
            if body.get("action") == "move":
                booking, previous, recipients = reschedule_private_day(
                    track_id, booking_id, rental_date(body.get("date")), g.mobile_user.full_name,
                )
                notify_private_day_move(booking, previous, recipients)
            elif body.get("action") == "refund" and body.get("confirm") is True:
                refund_private_day(track_id, booking_id, g.mobile_user.full_name)
            else:
                return _json_error("Confirm the booking action.", 400, "invalid_action")
    except RentalInviteError as error:
        return _json_error(str(error), error.status, error.code)
    return jsonify({"booking": _staff_rental_booking_payload(booking)})


@mobile_api_bp.post("/staff/private-rentals")
@mobile_login_required("employee")
def staff_private_rental_create():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_error("Enter rental availability details.", 400, "invalid_request")
    raw_name = body.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name or len(name) > 120:
        return _json_error("Slot name is required and must be 120 characters or fewer.", 400, "invalid_name")
    is_batch = "dates" in body
    raw_dates = body.get("dates") if is_batch else [body.get("date")]
    if not isinstance(raw_dates, list) or not 1 <= len(raw_dates) <= MAX_RENTAL_BATCH_DAYS:
        return _json_error(f"Select 1 to {MAX_RENTAL_BATCH_DAYS} dates.", 400, "invalid_dates")
    dates = set()
    for raw_date in raw_dates:
        slot_date, error = _mobile_date(raw_date, "Available date")
        if error:
            return _json_error(error, 400, "invalid_date")
        dates.add(slot_date)
    dates = sorted(dates)
    start_time, start_error = _mobile_time(body.get("start_time"), required=True)
    end_time, end_error = _mobile_time(body.get("end_time"), required=True)
    if start_error or end_error:
        return _json_error(start_error or end_error, 400, "invalid_time")
    if end_time <= start_time:
        return _json_error("Rental end time must be after the start time.", 400, "invalid_time")
    price_cents, error = _mobile_cents(body.get("price"), "Rental price")
    if error:
        return _json_error(error, 400, "invalid_price")
    driver_limit, error = _mobile_capacity(body.get("driver_limit"), "Driver limit", 1, 500)
    if error:
        return _json_error(error, 400, "invalid_capacity")
    try:
        created_dates, conflicts = publish_rental_availability(
            g.mobile_user.track_id, dates, name=name, start_time=start_time, end_time=end_time,
            price_cents=price_cents, driver_limit=driver_limit, created_by_employee_id=g.mobile_user.id,
        )
    except IntegrityError:
        db.session.rollback()
        return _json_error("The rental calendar changed. Try publishing again.", 409, "rental_calendar_changed")
    except OperationalError as error:
        db.session.rollback()
        if error.orig.args and error.orig.args[0] in (1205, 1213):
            return _json_error("The rental calendar is being updated. Try publishing again.", 409, "rental_calendar_busy")
        raise

    month = dates[0].strftime("%Y-%m")
    if not is_batch:
        if conflicts:
            code, message = conflicts[dates[0]]
            return _json_error(message, 409, code)
        return jsonify(_staff_rental_payload(month)), 201
    return jsonify({
        **_staff_rental_payload(request.args.get("month") or month),
        "created_dates": [day.isoformat() for day in created_dates],
        "skipped": [
            {"date": day.isoformat(), "code": conflicts[day][0], "message": conflicts[day][1]}
            for day in dates if day in conflicts
        ],
    }), 201 if created_dates else 200


@mobile_api_bp.delete("/staff/private-rentals/<int:slot_id>")
@mobile_login_required("employee")
def staff_private_rental_remove(slot_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    lock_rental_track(g.mobile_user.track_id)
    slot = PrivateRentalSlot.query.filter_by(
        id=slot_id, track_id=g.mobile_user.track_id, is_active=True
    ).with_for_update().first()
    if not slot:
        return _json_error("Rental slot not found.", 404, "slot_not_found")
    if active_bookings_by_slot([slot.id], for_update=True).get(slot.id):
        return _json_error(
            "Booked or held rental slots cannot be removed.", 409, "slot_booked"
        )
    month = slot.slot_date.strftime("%Y-%m")
    if slot.automatic:
        try:
            save_rental_override(slot.track_id, slot.slot_date, "block", {})
        except RentalInviteError as error:
            return _json_error(str(error), error.status, error.code)
    else:
        slot.is_active = False
        db.session.commit()
    return jsonify(_staff_rental_payload(month))


@mobile_api_bp.get("/staff/events/<int:event_id>")
@mobile_login_required("employee")
def staff_event(event_id):
    event = Event.query.filter_by(id=event_id, track_id=g.mobile_user.track_id).first()
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    result = _event_payload(event, include_availability=True)
    result["registration_count"] = EventRegistration.query.filter_by(event_id=event.id).count()
    driver_checked_in_count = _mobile_event_registrations(event).filter(
        EventRegistration.checked_in_at.isnot(None),
    ).count()
    ticket_check_in_counts = {
        category: count
        for category, count in (
            db.session.query(
                SpectatorOrderItem.ticket_category,
                func.count(SpectatorOrderItem.id),
            )
            .filter(
                SpectatorOrderItem.event_id == event.id,
                SpectatorOrderItem.ticket_category.in_(("spectator", "vendor")),
                SpectatorOrderItem.checked_in_at.isnot(None),
            )
            .group_by(SpectatorOrderItem.ticket_category)
            .all()
        )
    }
    result["checked_in_count"] = driver_checked_in_count
    result["ticket_summary"] = {
        "spectator": {
            "purchased": result["availability"]["spectator"]["sold"],
            "checked_in": int(ticket_check_in_counts.get("spectator", 0)),
        },
        "driver": {
            "purchased": result["availability"]["driver"]["sold"],
            "checked_in": driver_checked_in_count,
        },
        "vendor": {
            "purchased": result["availability"]["vendor"]["sold"],
            "checked_in": int(ticket_check_in_counts.get("vendor", 0)),
        },
    }
    return jsonify({"event": result})


def _mobile_office_guard():
    if g.mobile_user.role != "office_staff":
        return _json_error(
            "Office staff access is required for this setting.",
            403,
            "office_staff_required",
        )
    return None


def _staff_event_for_mobile(event_id):
    return Event.query.filter_by(id=event_id, track_id=g.mobile_user.track_id).first()


def _staff_general_payload(event):
    layouts = (
        TrackLayout.query.filter_by(track_id=event.track_id)
        .order_by(TrackLayout.name.asc())
        .all()
    )
    selected_layout = event.track_layout
    waiver = required_waiver_template_for_event(event)
    return {
        "event": _event_payload(event, include_availability=True),
        "general": {
            "name": event.event_name,
            "waiver": {
                "current_id": waiver.id if waiver else None,
                "title": waiver.title if waiver else None,
                "revision": event.waiver_revision,
                "options": [{"id": item.id, "title": item.title} for item in event_waiver_options(event)],
                "warning": WAIVER_REPLACEMENT_WARNING,
            },
            "date": event.event_date.isoformat(),
            "start_time": _time_value(event.event_start_time),
            "end_time": _time_value(event.event_end_time),
            "driver_price": _money(event.driver_price_cents),
            "spectator_price": _money(event.spectator_price_cents),
            "vendor_price": _money(event.vendor_price_cents),
            "driver_capacity": event.driver_capacity,
            "spectator_capacity": event.spectator_capacity,
            "vendor_capacity": event.vendor_capacity,
            "run_voting_enabled": bool(event.run_voting_enabled),
            "thumbnail_url": _mobile_asset_url(event.thumbnail_image_path),
            "layout": (
                {
                    "id": selected_layout.id,
                    "name": selected_layout.name,
                    "image_url": _mobile_asset_url(selected_layout.image_path),
                }
                if selected_layout
                else {
                    "id": None,
                    "name": "Default Track Layout",
                    "image_url": _mobile_asset_url(event.track.layout_image_path),
                }
            ),
            "layouts": [
                {
                    "id": layout.id,
                    "name": layout.name,
                    "image_url": _mobile_asset_url(layout.image_path),
                }
                for layout in layouts
            ],
        },
    }


def _staff_participants_payload(event):
    registrations = _mobile_event_registrations(event).order_by(
        EventRegistration.created_at.asc()
    ).all()
    registration_ids = [registration.id for registration in registrations]
    inspections = {
        inspection.event_registration_id: inspection
        for inspection in Inspection.query.filter(
            Inspection.event_registration_id.in_(registration_ids or [-1])
        ).all()
    }
    classes = _mobile_driver_classes(event.track_id, registrations)
    from .waiver_routes import get_required_waiver_status

    items = []
    for registration in registrations:
        waiver_status, _ = get_required_waiver_status(
            event.track_id, registration.user_id, event.id
        )
        inspection = inspections.get(registration.id)
        items.append(
            {
                "registration_id": registration.id,
                "user_id": registration.user_id,
                "name": f"{registration.user.first_name} {registration.user.last_name}".strip(),
                "email": registration.user.email,
                "car": _car_payload(registration.car),
                "driver_class": classes[registration.user_id],
                "checked_in_at": _iso(registration.checked_in_at),
                "waiver_status": waiver_status,
                "inspection_status": (
                    "passed"
                    if inspection and inspection.passed
                    else "needs_attention"
                    if inspection
                    else "not_started"
                ),
            }
        )
    return {"event": _event_payload(event), "participants": items}


def _staff_schedule_payload(event):
    slots = (
        EventClassSlot.query.filter_by(event_id=event.id)
        .order_by(EventClassSlot.start_time.asc(), EventClassSlot.id.asc())
        .all()
    )
    return {
        "event": _event_payload(event),
        "schedule": {
            "start_time": _time_value(event.event_start_time),
            "end_time": _time_value(event.event_end_time),
            "classes": _mobile_class_names(event.track_id),
            "can_edit": g.mobile_user.role == "office_staff",
            "slots": [
                {
                    "id": slot.id,
                    "class_code": slot.class_code,
                    "start_time": _time_value(slot.start_time),
                    "end_time": _time_value(slot.end_time),
                }
                for slot in slots
            ],
        },
    }


def _staff_lanes_payload(event):
    lanes = (
        EventLineupLane.query.filter_by(event_id=event.id)
        .order_by(EventLineupLane.sort_order.asc(), EventLineupLane.id.asc())
        .all()
    )
    return {
        "event": _event_payload(event),
        "lanes": [
            {"id": lane.id, "name": lane.name, "description": lane.description or ""}
            for lane in lanes
        ],
    }


def _staff_analytics_payload(event):
    registrations = _mobile_event_registrations(event).order_by(
        EventRegistration.created_at.asc()
    ).all()
    classes = _mobile_driver_classes(event.track_id, registrations)
    class_names = _mobile_class_names(event.track_id)
    class_counts = {name: 0 for name in class_names}
    signup_counts = {}
    for registration in registrations:
        class_code = classes[registration.user_id]
        class_counts[class_code] = class_counts.get(class_code, 0) + 1
        signup_day = registration.created_at.date().isoformat()
        signup_counts[signup_day] = signup_counts.get(signup_day, 0) + 1
    return {
        "event": _event_payload(event),
        "analytics": {
            "total_signups": len(registrations),
            "checked_in": sum(1 for registration in registrations if registration.checked_in_at),
            "signup_trend": [
                {"day": day, "count": signup_counts[day]}
                for day in sorted(signup_counts)
            ],
            "class_counts": [
                {"class_code": name, "count": class_counts.get(name, 0)}
                for name in class_names
            ],
        },
    }


def _run_driver_payload(driver, *, attendee):
    name, initials = _driver_identity(driver, private=not attendee)
    return {
        "driver_id": driver.id,
        "driver": name,
        "driver_initials": initials,
        "driver_image_url": _mobile_asset_url(driver.profile_image_url),
    }


def _run_participant_payload(participant, *, attendee):
    return {
        "car_id": participant.car_id,
        "car": _car_payload(participant.car),
        **_run_driver_payload(participant.driver, attendee=attendee),
        "car_image_url": _mobile_asset_url(participant.car.image_url),
        "entered_at": _iso(participant.entered_at),
        "exited_at": _iso(participant.exited_at),
    }


def _event_live_payload(event, *, attendee=False):
    expire_stale_track_states(event.track_id)
    on_track = TrackCarStatus.query.filter_by(
        track_id=event.track_id, event_id=event.id, is_on_track=True
    )
    if attendee:
        on_track = on_track.filter_by(is_eligible=True)
    states = (
        on_track
        .order_by(TrackCarStatus.changed_at.asc())
        .all()
    )
    run_ids = active_run_ids(event.id)
    active_runs = TrackRun.query.filter_by(track_id=event.track_id, event_id=event.id, status="active").order_by(
        TrackRun.started_at.desc(), TrackRun.id.desc(),
    ).all()
    voting_enabled = attendee and bool(event.run_voting_enabled)
    voter_id = g.mobile_user.id if voting_enabled else None
    active_payloads = [_event_run_payload(run, attendee=attendee, voter_id=voter_id) for run in active_runs]
    completed_runs = (
        TrackRun.query.filter_by(track_id=event.track_id, event_id=event.id, status="completed")
        .order_by(TrackRun.ended_at.desc(), TrackRun.id.desc())
        .limit(12)
        .all()
    )
    return {
        "event": _event_payload(event),
        "live": {
            "count": len(states),
            "active_run": active_payloads[0] if active_payloads else None,
            "active_runs": active_payloads,
            "voting_enabled": voting_enabled,
            "cars": [
                {
                    "car_id": state.car_id,
                    "run_id": run_ids.get(state.car_id),
                    "car": _car_payload(state.car),
                    **_run_driver_payload(state.car.owner, attendee=attendee),
                    "car_image_url": _mobile_asset_url(state.car.image_url),
                    "entered_at": _iso(state.changed_at),
                    "scanner": state.last_scanner.name if not attendee and state.last_scanner else None,
                    "eligible": bool(state.is_eligible),
                    "eligibility_reason": state.eligibility_reason if not attendee else None,
                }
                for state in states
            ],
            "runs": [
                _event_run_payload(run, attendee=attendee, include_details=attendee, voter_id=voter_id)
                for run in completed_runs
            ],
        },
    }


def _event_run_payload(run, *, attendee, include_details=False, voter_id=None):
    payload = {
        "id": run.id,
        "status": run.status,
        "started_at": _iso(run.started_at),
        "ended_at": _iso(run.ended_at),
        "participants": [_run_participant_payload(participant, attendee=attendee) for participant in run.participants],
    }
    if voter_id is not None:
        payload["votes"] = run_vote_summary(run, voter_id)
    elif include_details:
        score = run_vote_summary(run)
        payload["votes"] = {"up": score["up"], "down": score["down"]}
    if include_details:
        payload["videos"] = [
            {
                "id": video.id,
                "name": video.source_name,
                "source_key": video.source_key,
                "status": video.status,
                "url": _mobile_asset_url(video.object_key) if video.status == "ready" else None,
            }
            for video in run.videos
        ]
    return payload


def _event_history_payload(event, *, attendee=False):
    expire_stale_track_states(event.track_id)
    query = TrackRun.query.options(
        selectinload(TrackRun.participants).selectinload(TrackRunParticipant.driver),
        selectinload(TrackRun.participants).selectinload(TrackRunParticipant.car),
        selectinload(TrackRun.videos),
        selectinload(TrackRun.votes),
    ).filter_by(track_id=event.track_id, event_id=event.id)
    if attendee:
        query = query.filter_by(status="completed")
    runs = query.order_by(TrackRun.started_at.desc(), TrackRun.id.desc()).all()
    voting_enabled = attendee and bool(event.run_voting_enabled)
    voter_id = g.mobile_user.id if voting_enabled else None
    return {
        "event": _event_payload(event),
        "history": {
            "voting_enabled": voting_enabled,
            "runs": [
                _event_run_payload(run, attendee=attendee, include_details=True, voter_id=voter_id)
                for run in runs
            ]
        },
    }


@mobile_api_bp.get("/staff/events/<int:event_id>/operations/<action>")
@mobile_login_required("employee")
def staff_event_operation(event_id, action):
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    if action in {"general", "analytics"} and g.mobile_user.role != "office_staff":
        return _json_error("Office staff access is required for this event tool.", 403, "office_staff_required")
    payloads = {
        "general": _staff_general_payload,
        "participants": _staff_participants_payload,
        "schedule": _staff_schedule_payload,
        "lanes": _staff_lanes_payload,
        "live": _event_live_payload,
        "history": _event_history_payload,
        "analytics": _staff_analytics_payload,
    }
    payload = payloads.get(action)
    if not payload:
        return _json_error("Unknown event tool.", 404, "event_tool_not_found")
    return jsonify(payload(event))


@mobile_api_bp.patch("/staff/events/<int:event_id>/operations/general")
@mobile_login_required("employee")
def staff_event_general_update(event_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    if event.event_type == "private":
        return _json_error("Private rental details are managed from rental availability.", 400, "private_event")
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()
    try:
        event_date = date.fromisoformat((body.get("date") or "").strip())
        start_time = datetime.strptime(body.get("start_time") or "", "%H:%M").time()
        end_time = datetime.strptime(body.get("end_time") or "", "%H:%M").time()
        prices = {
            category: int(round(float(body.get(f"{category}_price")) * 100))
            for category in ("driver", "spectator", "vendor")
        }
        capacities = {
            category: int(body.get(f"{category}_capacity"))
            for category in ("driver", "spectator", "vendor")
        }
    except (TypeError, ValueError):
        return _json_error("Enter valid dates, times, prices, and capacities.", 400, "invalid_event")
    if not name or len(name) > 200:
        return _json_error("Event name is required and must be 200 characters or fewer.", 400, "invalid_name")
    if end_time <= start_time:
        return _json_error("Event end time must be after the start time.", 400, "invalid_time")
    if any(value < 0 for value in (*prices.values(), *capacities.values())):
        return _json_error("Prices and capacities cannot be negative.", 400, "invalid_amount")
    layout_id = body.get("layout_id")
    layout = None
    if layout_id not in (None, "", 0, "0"):
        try:
            layout_id = int(layout_id)
        except (TypeError, ValueError):
            return _json_error("Choose a valid track layout.", 400, "invalid_layout")
        layout = TrackLayout.query.filter_by(id=layout_id, track_id=event.track_id).first()
        if not layout:
            return _json_error("Choose a valid track layout.", 400, "invalid_layout")
    lock_rental_track(event.track_id)
    try:
        automatic_days = prepare_public_event_date(event.track_id, event_date)
    except RentalInviteError as error:
        return _json_error(str(error), error.status, error.code)
    if not automatic_days and event_conflicts_with_rental_slot(event.track_id, event_date, start_time, end_time):
        return _json_error("This event overlaps private-rental availability.", 409, "rental_conflict")
    event.event_name = name
    event.event_date = event_date
    event.event_start_time = start_time
    event.event_end_time = end_time
    event.driver_price_cents = prices["driver"]
    event.spectator_price_cents = prices["spectator"]
    event.vendor_price_cents = prices["vendor"]
    event.driver_capacity = capacities["driver"]
    event.spectator_capacity = capacities["spectator"]
    event.vendor_capacity = capacities["vendor"]
    event.track_layout_id = layout.id if layout else None
    event.run_voting_enabled = bool(body.get("run_voting_enabled"))
    db.session.commit()
    return jsonify(_staff_general_payload(event))


@mobile_api_bp.patch("/staff/events/<int:event_id>/operations/waiver")
@mobile_login_required("employee")
def staff_event_waiver_update(event_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or type(body.get("waiver_id")) is not int:
        return _json_error("Choose a waiver from your track.", 400, "invalid_waiver")
    try:
        replace_event_waiver(
            event, body["waiver_id"], expected_revision=body.get("waiver_revision"),
            confirmed=body.get("confirm_waiver_reset") is True,
        )
        db.session.commit()
    except EventWaiverChangeError as exc:
        db.session.rollback()
        return _json_error(str(exc), exc.status, exc.code)
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Failed to replace driver waiver for event %s", event_id)
        return _json_error("The waiver could not be replaced. Please try again.", 503, "waiver_save_failed")
    return jsonify(_staff_general_payload(event))


@mobile_api_bp.post("/staff/events/<int:event_id>/participants/<int:registration_id>/check-in")
@mobile_login_required("employee")
def staff_event_participant_check_in(event_id, registration_id):
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    registration = _mobile_event_registrations(event).filter(
        EventRegistration.id == registration_id
    ).first()
    if not registration:
        return _json_error("Driver registration not found.", 404, "registration_not_found")
    waiver_status, _ = event_waiver_status(event, registration.user_id, lock=True)
    if waiver_status == "missing":
        return _json_error("The driver must complete the required waiver before check-in.", 409, "waiver_required")
    db.session.refresh(registration, with_for_update=True)
    if registration.checked_in_at:
        return _json_error("This driver is already checked in.", 409, "already_checked_in")
    registration.checked_in_at = datetime.utcnow()
    registration.checked_in_by_employee_id = g.mobile_user.id
    db.session.commit()
    return jsonify(_staff_participants_payload(event))


def _event_slot_values(event, body, slot_id=None):
    class_code = (body.get("class_code") or "").strip()
    if class_code not in _mobile_class_names(event.track_id):
        return None, "Choose a valid driver class."
    try:
        start_time = datetime.strptime(body.get("start_time") or "", "%H:%M").time()
        end_time = datetime.strptime(body.get("end_time") or "", "%H:%M").time()
    except ValueError:
        return None, "Enter start and end times as HH:MM."
    if end_time <= start_time:
        return None, "End time must be after start time."
    if not event.event_start_time or not event.event_end_time:
        return None, "Set the event start and end time in General first."
    if start_time < event.event_start_time or end_time > event.event_end_time:
        return None, "Class slots must stay within the event time window."
    overlap = EventClassSlot.query.filter(
        EventClassSlot.event_id == event.id,
        EventClassSlot.start_time < end_time,
        EventClassSlot.end_time > start_time,
    )
    if slot_id:
        overlap = overlap.filter(EventClassSlot.id != slot_id)
    if overlap.first():
        return None, "Class slots cannot overlap."
    return {"class_code": class_code, "start_time": start_time, "end_time": end_time}, None


@mobile_api_bp.post("/staff/events/<int:event_id>/operations/schedule")
@mobile_login_required("employee")
def staff_event_slot_save(event_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    body = request.get_json(silent=True) or {}
    try:
        slot_id = int(body.get("slot_id")) if body.get("slot_id") else None
    except (TypeError, ValueError):
        return _json_error("Choose a valid schedule slot.", 400, "invalid_slot")
    values, error = _event_slot_values(event, body, slot_id)
    if error:
        return _json_error(error, 400, "invalid_slot")
    slot = EventClassSlot.query.filter_by(id=slot_id, event_id=event.id).first() if slot_id else None
    if slot_id and not slot:
        return _json_error("Schedule slot not found.", 404, "slot_not_found")
    if not slot:
        slot = EventClassSlot(event_id=event.id)
        db.session.add(slot)
    slot.class_code = values["class_code"]
    slot.start_time = values["start_time"]
    slot.end_time = values["end_time"]
    db.session.commit()
    return jsonify(_staff_schedule_payload(event))


@mobile_api_bp.delete("/staff/events/<int:event_id>/operations/schedule/<int:slot_id>")
@mobile_login_required("employee")
def staff_event_slot_remove(event_id, slot_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    slot = EventClassSlot.query.filter_by(id=slot_id, event_id=event.id).first()
    if not slot:
        return _json_error("Schedule slot not found.", 404, "slot_not_found")
    db.session.delete(slot)
    db.session.commit()
    return jsonify(_staff_schedule_payload(event))


@mobile_api_bp.put("/staff/events/<int:event_id>/operations/lanes")
@mobile_login_required("employee")
def staff_event_lanes_update(event_id):
    event = _staff_event_for_mobile(event_id)
    if not event:
        return _json_error("That event is not part of your track.", 404, "event_not_found")
    raw_lanes = (request.get_json(silent=True) or {}).get("lanes")
    if not isinstance(raw_lanes, list):
        return _json_error("Send a valid lineup lane list.", 400, "invalid_lanes")
    lanes = []
    for raw_lane in raw_lanes:
        if not isinstance(raw_lane, dict):
            return _json_error("Send a valid lineup lane list.", 400, "invalid_lanes")
        name = (raw_lane.get("name") or "").strip()
        description = (raw_lane.get("description") or "").strip()
        if not name:
            continue
        if len(name) > 80 or len(description) > 240:
            return _json_error("Lane names are limited to 80 characters and instructions to 240.", 400, "invalid_lanes")
        lanes.append((name, description))
    if len(lanes) > 20:
        return _json_error("An event can have up to 20 lineup lanes.", 400, "too_many_lanes")
    EventLineupLane.query.filter_by(event_id=event.id).delete(synchronize_session=False)
    for index, (name, description) in enumerate(lanes):
        db.session.add(
            EventLineupLane(
                event_id=event.id,
                name=name,
                description=description or None,
                sort_order=index,
                updated_by_employee_id=g.mobile_user.id,
            )
        )
    db.session.commit()
    return jsonify(_staff_lanes_payload(event))


def _staff_driver_query(track_id):
    return (
        User.query.join(EventRegistration, EventRegistration.user_id == User.id)
        .join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == track_id, User.deleted_at.is_(None))
        .distinct()
    )


def _staff_driver_or_none(track_id, user_id):
    return _staff_driver_query(track_id).filter(User.id == user_id).first()


def _driver_directory_payload(driver, track_id):
    registrations = (
        EventRegistration.query.join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == track_id, EventRegistration.user_id == driver.id)
        .all()
    )
    registration_ids = [registration.id for registration in registrations]
    inspected_ids = {
        row[0]
        for row in db.session.query(Inspection.event_registration_id)
        .filter(Inspection.event_registration_id.in_(registration_ids or [-1]))
        .all()
    }
    class_record = TrackDriverClass.query.filter_by(
        track_id=track_id, user_id=driver.id
    ).first()
    attended = sum(
        1
        for registration in registrations
        if registration.checked_in_at or registration.id in inspected_ids
    )
    last_date = max((registration.event.event_date for registration in registrations), default=None)
    return {
        "id": driver.id,
        "name": f"{driver.first_name} {driver.last_name}".strip(),
        "username": driver.username,
        "email": driver.email,
        "phone": driver.phone,
        "profile_image_url": driver.profile_image_url,
        "driver_class": class_record.driver_class if class_record else "C",
        "registered_count": len(registrations),
        "attended_count": attended,
        "note_count": DriverNote.query.filter_by(track_id=track_id, user_id=driver.id).count(),
        "last_event_date": last_date.isoformat() if last_date else None,
    }


@mobile_api_bp.get("/staff/people")
@mobile_login_required("employee")
def staff_people():
    employee = g.mobile_user
    directory_view = (request.args.get("view") or "drivers").strip().lower()
    query_text = (request.args.get("q") or "").strip()
    if directory_view == "vendors":
        query = VendorAccount.query.filter(VendorAccount.deleted_at.is_(None))
        if query_text:
            like = f"%{query_text}%"
            filters = [
                VendorAccount.business_name.ilike(like),
                VendorAccount.website.ilike(like),
                VendorAccount.description.ilike(like),
            ]
            if employee.role == "office_staff":
                filters.extend(
                    [
                        VendorAccount.full_name.ilike(like),
                        VendorAccount.email.ilike(like),
                        VendorAccount.phone.ilike(like),
                    ]
                )
            query = query.filter(or_(*filters))
        vendors = query.order_by(VendorAccount.business_name.asc()).limit(200).all()
        return jsonify(
            {
                "view": "vendors",
                "vendors": [
                    {
                        "id": vendor.id,
                        "business_name": vendor.business_name,
                        "website": vendor.website,
                        "description": vendor.description,
                        "logo_url": vendor.logo_image_path,
                        **(
                            {
                                "contact_name": vendor.full_name,
                                "email": vendor.email,
                                "phone": vendor.phone,
                                "business_address": vendor.business_address,
                            }
                            if employee.role == "office_staff"
                            else {}
                        ),
                    }
                    for vendor in vendors
                ],
            }
        )
    query = _staff_driver_query(employee.track_id)
    if query_text:
        like = f"%{query_text}%"
        query = query.filter(
            or_(
                User.first_name.ilike(like),
                User.last_name.ilike(like),
                User.username.ilike(like),
                User.email.ilike(like),
                User.phone.ilike(like),
            )
        )
    drivers = query.order_by(User.last_name.asc(), User.first_name.asc()).limit(200).all()
    return jsonify(
        {
            "view": "drivers",
            "drivers": [
                _driver_directory_payload(driver, employee.track_id) for driver in drivers
            ],
        }
    )


@mobile_api_bp.get("/staff/people/drivers/<int:user_id>")
@mobile_login_required("employee")
def staff_driver_detail(user_id):
    employee = g.mobile_user
    driver = _staff_driver_or_none(employee.track_id, user_id)
    if not driver:
        return _json_error("Driver not found at your track.", 404, "driver_not_found")
    registrations = (
        EventRegistration.query.join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == employee.track_id, EventRegistration.user_id == driver.id)
        .order_by(Event.event_date.desc(), EventRegistration.created_at.desc())
        .all()
    )
    registration_ids = [registration.id for registration in registrations]
    inspections = {
        inspection.event_registration_id: inspection
        for inspection in Inspection.query.filter(
            Inspection.event_registration_id.in_(registration_ids or [-1])
        ).all()
    }
    notes = (
        DriverNote.query.filter_by(track_id=employee.track_id, user_id=driver.id)
        .order_by(DriverNote.created_at.desc())
        .all()
    )
    class_changes = (
        DriverClassChange.query.filter_by(track_id=employee.track_id, user_id=driver.id)
        .order_by(DriverClassChange.created_at.desc())
        .limit(25)
        .all()
    )
    class_options = (
        TrackDriverClassOption.query.filter_by(track_id=employee.track_id)
        .order_by(TrackDriverClassOption.sort_order.asc(), TrackDriverClassOption.name.asc())
        .all()
    )
    summary = _driver_directory_payload(driver, employee.track_id)
    return jsonify(
        {
            "driver": summary,
            "class_options": [option.name for option in class_options]
            or [summary["driver_class"]],
            "events": [
                {
                    "registration_id": registration.id,
                    "event": _event_payload(registration.event),
                    "car": _car_payload(registration.car),
                    "checked_in_at": _iso(registration.checked_in_at),
                    "inspection_state": (
                        "passed"
                        if inspections.get(registration.id) and inspections[registration.id].passed
                        else "needs_attention"
                        if inspections.get(registration.id)
                        else "not_started"
                    ),
                }
                for registration in registrations
            ],
            "notes": [
                {
                    "id": note.id,
                    "text": note.note_text,
                    "author": note.author_name,
                    "created_at": _iso(note.created_at),
                }
                for note in notes
            ],
            "class_changes": [
                {
                    "id": change.id,
                    "previous": change.previous_class,
                    "new": change.new_class,
                    "author": change.changed_by_name,
                    "created_at": _iso(change.created_at),
                }
                for change in class_changes
            ],
        }
    )


@mobile_api_bp.post("/staff/people/drivers/<int:user_id>/notes")
@mobile_login_required("employee")
def staff_driver_note_create(user_id):
    employee = g.mobile_user
    driver = _staff_driver_or_none(employee.track_id, user_id)
    if not driver:
        return _json_error("Driver not found at your track.", 404, "driver_not_found")
    text = ((request.get_json(silent=True) or {}).get("text") or "").strip()
    if not text or len(text) > 2000:
        return _json_error("Enter a note between 1 and 2,000 characters.", 400, "invalid_note")
    note = DriverNote(
        track_id=employee.track_id,
        user_id=driver.id,
        note_text=text,
        author_type="employee",
        author_id=employee.id,
        author_name=employee.full_name,
    )
    db.session.add(note)
    db.session.commit()
    return jsonify(
        {
            "note": {
                "id": note.id,
                "text": note.note_text,
                "author": note.author_name,
                "created_at": _iso(note.created_at),
            }
        }
    ), 201


@mobile_api_bp.put("/staff/people/drivers/<int:user_id>/class")
@mobile_login_required("employee")
def staff_driver_class_update(user_id):
    employee = g.mobile_user
    driver = _staff_driver_or_none(employee.track_id, user_id)
    if not driver:
        return _json_error("Driver not found at your track.", 404, "driver_not_found")
    selected = ((request.get_json(silent=True) or {}).get("driver_class") or "").strip()
    valid = {
        option.name
        for option in TrackDriverClassOption.query.filter_by(track_id=employee.track_id).all()
    }
    if selected not in valid:
        return _json_error("Choose a valid driver class.", 400, "invalid_driver_class")
    record = TrackDriverClass.query.filter_by(
        track_id=employee.track_id, user_id=driver.id
    ).first()
    if not record:
        record = TrackDriverClass(
            track_id=employee.track_id,
            user_id=driver.id,
            driver_class=selected,
            updated_by_employee_id=employee.id,
        )
        previous = driver.driver_class or "C"
        db.session.add(record)
    else:
        previous = record.driver_class
        record.driver_class = selected
        record.updated_by_employee_id = employee.id
    if previous != selected:
        db.session.add(
            DriverClassChange(
                track_id=employee.track_id,
                user_id=driver.id,
                previous_class=previous,
                new_class=selected,
                changed_by_type="employee",
                changed_by_id=employee.id,
                changed_by_name=employee.full_name,
            )
        )
    db.session.commit()
    return jsonify({"driver_class": selected})


def _staff_order_rows(employee):
    rows = load_order_rows(track_id=employee.track_id)
    if employee.role != "office_staff":
        rows = [row for row in rows if row["kind"] != "rental"]
        for row in rows:
            if "vendor" in row.get("ticket_categories", set()):
                row["buyer_name"] = row.get("vendor_business_name") or "Vendor"
                row["buyer_email"] = ""
    return rows


def _order_row_payload(row):
    return {
        "kind": row["kind"],
        "kind_label": row["kind_label"],
        "id": row["id"],
        "number": row["number"],
        "event_names": row["event_names"],
        "buyer_name": row["buyer_name"],
        "buyer_email": row["buyer_email"],
        "amount": _money(row["amount_cents"]),
        "provider": row["provider"],
        "mode": row["mode"],
        "payment_status": row["payment_status"],
        "transaction_id": row["transaction_id"],
        "created_at": _iso(row["created_at"]),
        "paid_at": _iso(row["paid_at"]),
    }


@mobile_api_bp.get("/staff/orders")
@mobile_login_required("employee")
def staff_orders():
    rows = _staff_order_rows(g.mobile_user)
    query_text = (request.args.get("q") or "").strip().lower()
    if query_text:
        rows = [
            row
            for row in rows
            if query_text
            in " ".join(
                [
                    row["number"],
                    row["buyer_name"],
                    row["buyer_email"],
                    row["provider"],
                    *row["event_names"],
                ]
            ).lower()
        ]
    summary = summarize_orders(rows)
    return jsonify(
        {
            "summary": {
                **summary,
                "paid_total": _money(summary["paid_cents"]),
            },
            "orders": [_order_row_payload(row) for row in rows[:200]],
        }
    )


def _staff_order_row_or_none(kind, order_id):
    return next(
        (
            row
            for row in _staff_order_rows(g.mobile_user)
            if row["kind"] == kind and row["id"] == order_id
        ),
        None,
    )


@mobile_api_bp.get("/staff/orders/<kind>/<int:order_id>")
@mobile_login_required("employee")
def staff_order_detail(kind, order_id):
    row = _staff_order_row_or_none(kind, order_id)
    if not row:
        return _json_error("Order not found at your track.", 404, "order_not_found")
    order = row["order"]
    payload = _order_row_payload(row)
    payload["items"] = []
    if kind == "spectator":
        payload["items"] = [
            {
                "id": item.id,
                "label": item.ticket_type_name,
                "category": item.ticket_category,
                "event": item.event.event_name,
                "quantity": item.quantity,
                "amount": _money(item.line_total_cents),
                "checked_in_at": _iso(item.checked_in_at),
            }
            for item in order.items
            if item.event.track_id == g.mobile_user.track_id
        ]
    elif kind == "driver":
        registration = EventRegistration.query.filter_by(
            event_id=order.event_id, user_id=order.user_id
        ).first()
        payload["items"] = [
            {
                "label": "Driver admission",
                "event": order.event.event_name,
                "car": _car_payload(order.car),
                "checked_in_at": _iso(registration.checked_in_at) if registration else None,
            }
        ]
    elif kind == "rental":
        payload["items"] = [
            {
                "label": order.slot.name,
                "event": order.event.event_name if order.event else None,
                "date": order.slot.slot_date.isoformat(),
                "car": _car_payload(order.car),
            }
        ]
    return jsonify({"order": payload})


@mobile_api_bp.post("/staff/orders/<kind>/<int:order_id>/resend")
@mobile_login_required("employee")
def staff_order_resend(kind, order_id):
    row = _staff_order_row_or_none(kind, order_id)
    if not row:
        return _json_error("Order not found at your track.", 404, "order_not_found")
    order = row["order"]
    if effective_payment_status(order) != "paid":
        return _json_error(
            "Payment must be confirmed before an email can be resent.",
            409,
            "payment_not_confirmed",
        )
    if kind == "spectator":
        if ensure_order_ticket_codes(order):
            db.session.commit()
        send_fn = send_spectator_order_receipt
    elif kind == "driver":
        send_fn = send_driver_purchase_receipt
    elif kind == "rental" and g.mobile_user.role == "office_staff":
        send_fn = send_private_rental_confirmation
    else:
        return _json_error("This order email cannot be resent.", 403, "forbidden")
    try:
        sent = send_fn(order)
    except Exception:
        current_app.logger.exception("Could not resend mobile order email")
        sent = False
    if not sent:
        return _json_error(
            "The email could not be sent. Check the track SMTP settings.",
            503,
            "email_failed",
        )
    return jsonify({"message": f"The {row['kind_label'].lower()} email was resent."})


@mobile_api_bp.get("/staff/hardware")
@mobile_login_required("employee")
def staff_hardware():
    track_id = g.mobile_user.track_id
    scanners = ScannerDevice.query.filter_by(track_id=track_id).order_by(ScannerDevice.name).all()
    cameras = CameraDevice.query.filter_by(track_id=track_id).order_by(CameraDevice.name).all()
    observations = (
        ScannerObservation.query.join(ScannerDevice)
        .filter(ScannerDevice.track_id == track_id)
        .order_by(ScannerObservation.received_at.desc())
        .limit(20)
        .all()
    )
    return jsonify(
        {
            "scanners": [
                {
                    "id": scanner.id,
                    "name": scanner.name,
                    "role": scanner.role,
                    "status": scanner.status,
                    "reader_connected": scanner.reader_connected,
                    "last_seen_at": _iso(scanner.last_seen_at),
                    "software_version": scanner.software_version,
                }
                for scanner in scanners
            ],
            "cameras": [
                {
                    "id": camera.id,
                    "name": camera.name,
                    "status": camera.status,
                    "camera_connected": camera.camera_connected,
                    "last_seen_at": _iso(camera.last_seen_at),
                    "software_version": camera.software_version,
                }
                for camera in cameras
            ],
            "observations": [
                {
                    "id": observation.id,
                    "scanner": observation.scanner.name,
                    "role": observation.scanner.role,
                    "result": observation.result,
                    "reason": observation.reason,
                    "epc": observation.epc,
                    "driver": (
                        f"{observation.car.owner.first_name} {observation.car.owner.last_name}".strip()
                        if observation.car
                        else None
                    ),
                    "car": _car_payload(observation.car) if observation.car else None,
                    "observed_at": _iso(observation.observed_at),
                }
                for observation in observations
            ],
        }
    )


@mobile_api_bp.put("/staff/hardware/scanners/<int:scanner_id>")
@mobile_login_required("employee")
def staff_scanner_update(scanner_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    scanner = ScannerDevice.query.filter_by(
        id=scanner_id, track_id=g.mobile_user.track_id
    ).first()
    if not scanner:
        return _json_error("Scanner not found.", 404, "scanner_not_found")
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or scanner.name).strip()[:120]
    role = (body.get("role") or scanner.role).strip()
    if role not in {"unassigned", "track_entrance", "track_exit"}:
        return _json_error("Choose a valid scanner zone.", 400, "invalid_scanner_role")
    if role != "unassigned":
        ScannerDevice.query.filter(
            ScannerDevice.track_id == g.mobile_user.track_id,
            ScannerDevice.role == role,
            ScannerDevice.id != scanner.id,
        ).update({"role": "unassigned"}, synchronize_session=False)
    scanner.name = name or scanner.name
    scanner.role = role
    db.session.commit()
    return jsonify({"message": "Scanner settings saved."})


@mobile_api_bp.post("/staff/hardware/scanners/register")
@mobile_login_required("employee")
def staff_scanner_register():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True) or {}
    pairing_code = (body.get("pairing_code") or "").strip().upper()
    name = (body.get("name") or "").strip()[:120]
    if not pairing_code or not name:
        return _json_error("Enter the scanner name and pairing code.", 400, "pairing_required")
    now = datetime.utcnow()
    pending = ScannerDevice.query.filter(
        ScannerDevice.status == "pending", ScannerDevice.pairing_expires_at >= now
    ).all()
    device = next(
        (
            item
            for item in pending
            if check_password_hash(item.pairing_code_hash or "", pairing_code)
        ),
        None,
    )
    if not device:
        return _json_error(
            "That pairing code is invalid or has expired.", 400, "invalid_pairing_code"
        )
    device.track_id = g.mobile_user.track_id
    device.name = name
    device.status = "active"
    device.claimed_at = now
    device.pairing_code_hash = None
    device.pairing_expires_at = None
    db.session.commit()
    return jsonify({"message": f"{device.name} is now registered to this track."}), 201


def _staff_settings_payload(employee):
    track = db.session.get(Track, employee.track_id)
    payment_records = {
        item.provider: item
        for item in TrackPaymentMethod.query.filter_by(track_id=track.id).all()
    }
    staff = Employee.query.filter_by(track_id=track.id, deleted_at=None).order_by(Employee.full_name).all()
    rules = InspectionRule.query.filter_by(track_id=track.id).order_by(
        InspectionRule.sort_order.asc(), InspectionRule.id.asc()
    ).all()
    waivers = TrackWaiverTemplate.query.filter_by(track_id=track.id).order_by(
        TrackWaiverTemplate.updated_at.desc()
    ).all()
    email_records = {
        item.template_key: item
        for item in TrackEmailTemplate.query.filter_by(track_id=track.id).all()
    }
    class_options = TrackDriverClassOption.query.filter_by(track_id=track.id).order_by(
        TrackDriverClassOption.sort_order.asc(), TrackDriverClassOption.name.asc()
    ).all()
    return {
        "track": {
            "id": track.id, "name": track.name, "city": track.city, "state": track.state,
            "logo_url": _mobile_asset_url(track.logo_image_path),
        },
        "payments": [
            {
                "provider": provider,
                "label": label,
                "enabled": bool(payment_records.get(provider) and payment_records[provider].is_enabled),
                "mode": payment_records[provider].mode if payment_records.get(provider) else "live",
                "live_configured": bool(
                    payment_records.get(provider)
                    and (
                        payment_records[provider].public_key
                        or payment_records[provider].secret_key
                        or payment_records[provider].merchant_id
                    )
                ),
                "test_configured": bool(
                    payment_records.get(provider)
                    and (
                        payment_records[provider].test_public_key
                        or payment_records[provider].test_secret_key
                        or payment_records[provider].test_merchant_id
                    )
                ),
            }
            for provider, label in MOBILE_PAYMENT_PROVIDERS.items()
        ],
        "staff": [
            {
                "id": member.id,
                "name": member.full_name,
                "email": member.email,
                "role": member.role,
                "must_change_password": member.must_change_password,
                "can_reset": member.id != employee.id,
            }
            for member in staff
        ],
        "inspection_rules": [
            {"id": rule.id, "text": rule.rule_text, "active": rule.active}
            for rule in rules
        ],
        "waivers": [
            {
                "id": waiver.id,
                "title": waiver.title,
                "active": waiver.is_active,
                "required_for_checkin": waiver.required_for_checkin,
            }
            for waiver in waivers
        ],
        "email_templates": [
            {
                "key": key,
                "label": label,
                "configured": key in email_records,
                "enabled": email_records[key].is_enabled if key in email_records else True,
                "ticket_design": email_records[key].ticket_design if key in email_records else "pit_pass",
            }
            for key, label in MOBILE_EMAIL_TEMPLATES.items()
        ],
        "driver_classes": [
            {"id": option.id, "name": option.name} for option in class_options
        ],
    }


@mobile_api_bp.route("/settings/coupons", methods=["GET", "POST"])
@mobile_login_required("employee", "admin")
def mobile_coupons():
    account = g.mobile_user
    if account.account_type == "employee":
        guard = _mobile_office_guard()
        if guard:
            return guard
    track_id = account.track_id if account.account_type == "employee" else None
    if request.method == "POST":
        values = request.get_json(silent=True)
        if not isinstance(values, dict):
            return _json_error("Enter the coupon details.", 400, "invalid_coupon")
        try:
            create_coupon(track_id, values)
        except CouponError as exc:
            return _json_error(str(exc), 400, "invalid_coupon")
    return jsonify(coupon_dashboard(track_id)), 201 if request.method == "POST" else 200


@mobile_api_bp.post("/settings/coupons/<int:coupon_id>/revoke")
@mobile_login_required("employee", "admin")
def mobile_coupon_revoke(coupon_id):
    account = g.mobile_user
    if account.account_type == "employee":
        guard = _mobile_office_guard()
        if guard:
            return guard
    track_id = account.track_id if account.account_type == "employee" else None
    revoke_coupon(track_id, coupon_id)
    return jsonify(coupon_dashboard(track_id))


@mobile_api_bp.get("/staff/settings")
@mobile_login_required("employee")
def staff_settings():
    guard = _mobile_office_guard()
    if guard:
        return guard
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)})


@mobile_api_bp.put("/staff/settings/track")
@mobile_login_required("employee")
def staff_settings_track_update():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()
    city = (body.get("city") or "").strip()
    state = (body.get("state") or "").strip()
    if not name or not city or not state:
        return _json_error("Track name, city, and state are required.", 400, "invalid_track")
    track = db.session.get(Track, g.mobile_user.track_id)
    duplicate = Track.query.filter(Track.name == name, Track.id != track.id).first()
    if duplicate:
        return _json_error("Another track already uses that name.", 409, "track_name_taken")
    track.name = name[:200]
    track.city = city[:100]
    track.state = state[:100]
    db.session.commit()
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)})


@mobile_api_bp.route("/staff/settings/track/logo", methods=["POST", "DELETE"])
@mobile_login_required("employee")
def staff_settings_track_logo():
    guard = _mobile_office_guard()
    if guard:
        return guard
    track = db.session.get(Track, g.mobile_user.track_id)
    if request.method == "DELETE":
        track.logo_image_path = None
        message = "Track logo removed."
    else:
        try:
            track.logo_image_path = store_track_logo(track.id, request.files.get("logo"))
        except InvalidTrackLogo as error:
            return _json_error(str(error), 400, "invalid_logo")
        except TrackLogoStorageError as error:
            return _json_error(str(error), 502, "logo_upload_failed")
        message = "Track logo saved."
    db.session.commit()
    return jsonify({"logo_url": _mobile_asset_url(track.logo_image_path), "message": message})


@mobile_api_bp.put("/staff/settings/payments/<provider>")
@mobile_login_required("employee")
def staff_settings_payment_update(provider):
    guard = _mobile_office_guard()
    if guard:
        return guard
    if provider not in MOBILE_PAYMENT_PROVIDERS:
        return _json_error("Unknown payment provider.", 404, "provider_not_found")
    body = request.get_json(silent=True) or {}
    record = TrackPaymentMethod.query.filter_by(
        track_id=g.mobile_user.track_id, provider=provider
    ).first()
    if body.get("enabled") is False:
        other_enabled = TrackPaymentMethod.query.filter(
            TrackPaymentMethod.track_id == g.mobile_user.track_id,
            TrackPaymentMethod.provider != provider,
            TrackPaymentMethod.is_enabled.is_(True),
        ).first()
        if not other_enabled:
            return _json_error(
                "Keep at least one payment provider enabled.",
                409,
                "payment_provider_required",
            )
    if not record:
        record = TrackPaymentMethod(track_id=g.mobile_user.track_id, provider=provider)
        db.session.add(record)
    if "enabled" in body:
        record.is_enabled = bool(body["enabled"])
    mode = (body.get("mode") or record.mode or "live").strip().lower()
    if mode not in {"live", "test"}:
        return _json_error("Payment mode must be live or test.", 400, "invalid_payment_mode")
    record.mode = mode
    for field in (
        "public_key",
        "secret_key",
        "webhook_secret",
        "merchant_id",
        "test_public_key",
        "test_secret_key",
        "test_webhook_secret",
        "test_merchant_id",
    ):
        if field in body:
            value = (body.get(field) or "").strip()
            setattr(record, field, value or None)
    db.session.flush()
    track = db.session.get(Track, g.mobile_user.track_id)
    enabled = TrackPaymentMethod.query.filter_by(
        track_id=g.mobile_user.track_id, is_enabled=True
    ).order_by(TrackPaymentMethod.id.asc()).all()
    enabled_names = {item.provider for item in enabled}
    if track.spectator_payment_provider not in enabled_names and enabled:
        track.spectator_payment_provider = enabled[0].provider
    db.session.commit()
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)})


@mobile_api_bp.post("/staff/settings/inspection-rules")
@mobile_login_required("employee")
def staff_settings_rule_create():
    guard = _mobile_office_guard()
    if guard:
        return guard
    text = ((request.get_json(silent=True) or {}).get("text") or "").strip()
    if not text or len(text) > 255:
        return _json_error("Enter a checklist item up to 255 characters.", 400, "invalid_rule")
    max_order = db.session.query(func.max(InspectionRule.sort_order)).filter_by(
        track_id=g.mobile_user.track_id
    ).scalar() or 0
    db.session.add(
        InspectionRule(
            track_id=g.mobile_user.track_id,
            rule_text=text,
            active=True,
            sort_order=max_order + 1,
        )
    )
    db.session.commit()
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)}), 201


@mobile_api_bp.put("/staff/settings/inspection-rules/<int:rule_id>")
@mobile_login_required("employee")
def staff_settings_rule_update(rule_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    rule = InspectionRule.query.filter_by(
        id=rule_id, track_id=g.mobile_user.track_id
    ).first()
    if not rule:
        return _json_error("Inspection rule not found.", 404, "rule_not_found")
    body = request.get_json(silent=True) or {}
    if "active" in body:
        rule.active = bool(body["active"])
    db.session.commit()
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)})


@mobile_api_bp.post("/staff/settings/staff")
@mobile_login_required("employee")
def staff_settings_staff_create():
    guard = _mobile_office_guard()
    if guard:
        return guard
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()
    email = (body.get("email") or "").strip().lower()
    role = (body.get("role") or "track_staff").strip()
    if not name or "@" not in email or role not in {"track_staff", "office_staff"}:
        return _json_error("Enter a name, valid email, and staff role.", 400, "invalid_staff")
    if Employee.query.filter(
        func.lower(Employee.email) == email, Employee.deleted_at.is_(None)
    ).first():
        return _json_error("An employee already uses that email.", 409, "email_exists")
    password = generate_random_password()
    track = db.session.get(Track, g.mobile_user.track_id)
    employee = Employee(
        track_id=track.id,
        full_name=name[:150],
        email=email[:255],
        password_hash=generate_password_hash(password),
        must_change_password=True,
        role=role,
    )
    db.session.add(employee)
    try:
        db.session.flush()
        sent = send_employee_login_email(
            employee,
            password,
            track,
            url_for("auth.user_login", _external=True),
        )
    except Exception:
        current_app.logger.exception("Could not send mobile employee welcome email")
        sent = False
    if not sent:
        db.session.rollback()
        return _json_error(
            "The account was not created because the welcome email could not be delivered.",
            503,
            "email_failed",
        )
    db.session.commit()
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)}), 201


@mobile_api_bp.post("/staff/settings/staff/<int:employee_id>/reset-password")
@mobile_login_required("employee")
def staff_settings_staff_reset(employee_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    employee = Employee.query.filter_by(
        id=employee_id, track_id=g.mobile_user.track_id, deleted_at=None
    ).first()
    if not employee or employee.id == g.mobile_user.id:
        return _json_error("That staff account cannot be reset here.", 404, "staff_not_found")
    password = generate_random_password()
    employee.password_hash = generate_password_hash(password)
    employee.must_change_password = True
    try:
        db.session.flush()
        sent = send_employee_login_email(
            employee,
            password,
            employee.track,
            url_for("auth.user_login", _external=True),
            is_reset=True,
        )
    except Exception:
        current_app.logger.exception("Could not send mobile employee reset email")
        sent = False
    if not sent:
        db.session.rollback()
        return _json_error(
            "The password was not changed because the reset email could not be delivered.",
            503,
            "email_failed",
        )
    db.session.commit()
    return jsonify({"message": f"A new password was emailed to {employee.email}."})


@mobile_api_bp.put("/staff/settings/staff/<int:employee_id>/role")
@mobile_login_required("employee")
def staff_settings_staff_role(employee_id):
    guard = _mobile_office_guard()
    if guard:
        return guard
    employee = Employee.query.filter_by(
        id=employee_id, track_id=g.mobile_user.track_id, deleted_at=None
    ).first()
    if not employee:
        return _json_error("Staff account not found.", 404, "staff_not_found")
    role = ((request.get_json(silent=True) or {}).get("role") or "").strip()
    if role not in {"track_staff", "office_staff"}:
        return _json_error("Choose a valid staff role.", 400, "invalid_staff_role")
    if employee.role == "office_staff" and role == "track_staff":
        office_count = Employee.query.filter_by(
            track_id=g.mobile_user.track_id, role="office_staff", deleted_at=None
        ).count()
        if office_count <= 1:
            return _json_error(
                "Every track must keep at least one office staff account.",
                409,
                "office_staff_required",
            )
    employee.role = role
    db.session.commit()
    return jsonify({"settings": _staff_settings_payload(g.mobile_user)})


def _mobile_gate_ticket(ticket):
    payload = {
        "code": ticket.code,
        "kind": ticket.kind,
        "ticket_type": ticket.ticket_type,
        "name": ticket.name,
        "state": ticket.state,
        "event": _event_payload(ticket.event),
        "checked_in_at": _iso(ticket.record.checked_in_at),
    }
    if ticket.kind == "driver":
        payload.update(car=_car_payload(ticket.record.car), registration_id=ticket.record.id,
                       inspection_state=registration_inspection_status(ticket.record))
    return payload


@mobile_api_bp.get("/staff/tickets/events")
@mobile_login_required("employee")
def staff_gate_events():
    today = rental_today()
    track_id = g.mobile_user.track_id
    events = gate_events(track_id, today).all()
    requested = request.args.get("event_id", type=int)
    requested_event = Event.query.filter_by(track_id=track_id, id=requested).first() if requested else None
    return jsonify({
        "today": today.isoformat(),
        "events": [_event_payload(event) for event in events],
        "requested_event": _event_payload(requested_event) if requested_event else None,
    })


def _staff_gate_lookup(*, history):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_error("Enter a name, email, or ticket code.")
    lookup = body.get("query")
    if not isinstance(lookup, str) or not lookup.strip():
        return _json_error("Enter a name, email, or ticket code.")
    today = rental_today()
    track_id = g.mobile_user.track_id
    try:
        event = gate_event(track_id, body.get("event_id"), today, history=history)
        day = gate_history_date(body.get("date"), today) if history else None
        tickets, _ = gate_ticket_lookup(track_id, lookup.strip()[:160], event=event, before=today if history else None, day=day)
    except GateError as exc:
        return _json_error(str(exc), exc.status, exc.code)
    return jsonify({"results": [_mobile_gate_ticket(ticket) for ticket in tickets]})


@mobile_api_bp.post("/staff/tickets/lookup")
@mobile_login_required("employee")
def staff_ticket_lookup():
    return _staff_gate_lookup(history=False)


@mobile_api_bp.post("/staff/tickets/history")
@mobile_login_required("employee")
def staff_ticket_history():
    return _staff_gate_lookup(history=True)


@mobile_api_bp.post("/staff/tickets/<path:raw_code>/check-in")
@mobile_login_required("employee")
def staff_ticket_check_in(raw_code):
    code = normalize_ticket_code(raw_code)
    employee = g.mobile_user
    body = request.get_json(silent=True)
    try:
        event = gate_event(employee.track_id, body.get("event_id") if isinstance(body, dict) else None, rental_today())
    except GateError as exc:
        return _json_error(str(exc), exc.status, exc.code)
    db.session.refresh(event, with_for_update=True)
    if event.event_date != rental_today():
        return _json_error("Check-in is only available for today's events.", 409, "event_not_today")
    now = datetime.utcnow()

    item = SpectatorOrderItem.query.filter_by(event_id=event.id, qr_code=code).with_for_update().first()
    if item:
        state = spectator_gate_state(item)
        if state == "unpaid":
            return _json_error("Payment has not been confirmed for this ticket.", 409, "unpaid_ticket")
        if state == "used":
            return _json_error("STOP — this ticket was already used.", 409, "ticket_already_used")
        item.checked_in_at = now
        item.checked_in_by_employee_id = employee.id
        db.session.commit()
        return jsonify({"ticket": _mobile_gate_ticket(spectator_gate_ticket(item))})

    registration = EventRegistration.query.filter_by(event_id=event.id, checkin_code=code).first()
    if not registration:
        return _json_error("No ticket for this event matches that code.", 404, "ticket_not_found")
    order = driver_gate_order(registration)
    if driver_gate_state(registration, order) == "unpaid":
        return _json_error("Payment has not been confirmed for this driver ticket.", 409, "unpaid_ticket")
    waiver_state, _ = event_waiver_status(
        event, registration.user_id, lock=True, replacement_only=event.event_type != "private",
    )
    if waiver_state == "missing":
        return _json_error("The driver must complete the required waiver before check-in.", 409, "waiver_required")
    db.session.refresh(registration, with_for_update=True)
    if registration.checked_in_at:
        return _json_error("STOP — this ticket was already used.", 409, "ticket_already_used")
    registration.checked_in_at = now
    registration.checked_in_by_employee_id = employee.id
    db.session.commit()
    return jsonify({"ticket": _mobile_gate_ticket(driver_gate_ticket(registration))})


def _staff_registration(registration_id):
    return (
        EventRegistration.query.join(Event)
        .filter(
            EventRegistration.id == registration_id,
            Event.track_id == g.mobile_user.track_id,
        )
        .first()
    )


def _inspection_detail(registration):
    rules = (
        InspectionRule.query.filter_by(track_id=g.mobile_user.track_id, active=True)
        .order_by(InspectionRule.sort_order.asc(), InspectionRule.id.asc())
        .all()
    )
    inspection = Inspection.query.filter_by(event_registration_id=registration.id).first()
    checked_ids = {
        item.inspection_rule_id for item in inspection.items if item.checked
    } if inspection else set()
    return {
        "registration_id": registration.id,
        "driver": f"{registration.user.first_name} {registration.user.last_name}".strip(),
        "car": _car_payload(registration.car),
        "event": _event_payload(registration.event),
        "checked_in": bool(registration.checked_in_at),
        "rules": [
            {"id": rule.id, "text": rule.rule_text, "checked": rule.id in checked_ids}
            for rule in rules
        ],
        "notes": inspection.notes if inspection else "",
        "status": registration_inspection_status(registration),
    }


@mobile_api_bp.get("/staff/inspections/<int:registration_id>")
@mobile_login_required("employee")
def staff_inspection(registration_id):
    registration = _staff_registration(registration_id)
    if not registration:
        return _json_error("Driver registration not found at your track.", 404, "registration_not_found")
    return jsonify({"inspection": _inspection_detail(registration)})


@mobile_api_bp.put("/staff/inspections/<int:registration_id>")
@mobile_login_required("employee")
def staff_inspection_save(registration_id):
    registration = _staff_registration(registration_id)
    if not registration:
        return _json_error("Driver registration not found at your track.", 404, "registration_not_found")
    if not registration.checked_in_at:
        return _json_error("Check the driver in before starting inspection.", 409, "check_in_required")
    waiver_state, _ = event_waiver_status(
        registration.event, registration.user_id, lock=True, replacement_only=True,
    )
    if waiver_state == "missing":
        return _json_error("The driver must sign the new event waiver before inspection.", 409, "waiver_required")
    rules = InspectionRule.query.filter_by(track_id=g.mobile_user.track_id, active=True).all()
    if not rules:
        return _json_error("Your track has no active inspection checklist.", 409, "checklist_required")
    body = request.get_json(silent=True) or {}
    try:
        checked_ids = {int(value) for value in body.get("checked_rule_ids", [])}
    except (TypeError, ValueError):
        return _json_error("The inspection checklist is invalid.", 400, "invalid_checklist")
    valid_ids = {rule.id for rule in rules}
    if checked_ids - valid_ids:
        return _json_error("The inspection checklist is out of date. Reload it and try again.", 409, "checklist_changed")
    notes = (body.get("notes") or "").strip()
    if len(notes) > 500:
        return _json_error("Inspection notes must be 500 characters or fewer.", 400, "notes_too_long")
    inspection = Inspection.query.filter_by(event_registration_id=registration.id).first()
    if not inspection:
        inspection = Inspection(
            event_registration_id=registration.id,
            inspected_by_employee_id=g.mobile_user.id,
        )
        db.session.add(inspection)
        db.session.flush()
    else:
        inspection.inspected_by_employee_id = g.mobile_user.id
    existing = {item.inspection_rule_id: item for item in inspection.items}
    for rule in rules:
        item = existing.get(rule.id)
        if item:
            item.checked = rule.id in checked_ids
        else:
            db.session.add(
                InspectionItem(
                    inspection_id=inspection.id,
                    inspection_rule_id=rule.id,
                    checked=rule.id in checked_ids,
                )
            )
    inspection.passed = checked_ids == valid_ids
    inspection.notes = notes or None
    db.session.commit()
    return jsonify({"inspection": _inspection_detail(registration)})
