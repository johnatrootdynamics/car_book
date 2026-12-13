from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import String, cast, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from email_validator import EmailNotValidError, validate_email
from werkzeug.security import generate_password_hash
import secrets
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .forms import TrackCreateForm, WaiverTemplateForm
from .models import (
    Car,
    CommunityGroup,
    CommunityReport,
    DriverTicketOrder,
    DriverWaiver,
    Employee,
    EnterpriseAdmin,
    EnterprisePaymentMethod,
    Event,
    EventRegistration,
    PrivateRentalBooking,
    RfidTag,
    RfidTagOrder,
    RfidTagOrderItem,
    RfidTagSettings,
    SpectatorOrder,
    SocialComment,
    SocialPost,
    SocialShare,
    SystemEmailSettings,
    SystemWalletSettings,
    Track,
    TrackRun,
    TrackWaiverTemplate,
    User,
    VendorAccount,
    db,
)
from .services.coupon_service import CouponError, coupon_dashboard, create_coupon, revoke_coupon
from .services.admin_deletion import delete_record
from .security import generate_random_password
from .services.boldsign_service import list_templates
from .services.email_service import (
    encrypt_secret,
    encrypt_smtp_password,
    get_email_configuration,
    send_email,
    send_admin_login_email,
    send_driver_purchase_receipt,
    send_employee_login_email,
    send_private_rental_confirmation,
    send_spectator_order_receipt,
    send_user_login_email,
    send_vendor_login_email,
)
from .services.wallet_service import get_wallet_configuration
from .services.order_service import filter_order_rows, format_money, load_order_rows, summarize_orders
from .services.payment_service import effective_payment_status, payment_webhook_url
from .services.ticket_service import ensure_order_ticket_codes


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

ENTERPRISE_PAYMENT_PROVIDERS = {
    "stripe": "Stripe",
    "paypal": "PayPal",
}

ENTERPRISE_PAYMENT_DOCS = {
    "stripe": "https://docs.stripe.com/keys",
    "paypal": "https://developer.paypal.com/api/rest/",
}


@admin_bp.route("/rfid-tags", methods=["GET", "POST"])
@login_required
def rfid_tags():
    guard = require_admin()
    if guard:
        return guard
    issued_code = None
    if request.method == "POST" and request.form.get("action") == "price":
        try:
            price_cents = int((Decimal(request.form.get("price") or "0") * 100).quantize(Decimal("1")))
        except (InvalidOperation, ValueError):
            price_cents = -1
        if price_cents < 0:
            flash("Enter a valid non-negative tag price.", "error")
        else:
            settings = RfidTagSettings.query.get(1)
            if not settings:
                settings = RfidTagSettings(id=1)
                db.session.add(settings)
            settings.price_cents = price_cents
            db.session.commit()
            flash("RFID tag price updated.", "success")
        return redirect(url_for("admin.rfid_tags"))
    if request.method == "POST":
        epc = "".join(ch for ch in (request.form.get("epc") or "").upper() if ch.isalnum())
        tid = "".join(ch for ch in (request.form.get("tid") or "").upper() if ch.isalnum()) or None
        if not epc or RfidTag.query.filter_by(epc=epc).first():
            flash("Enter a unique EPC value.", "error")
        else:
            serial = "TAG-" + secrets.token_hex(4).upper()
            issued_code = "-".join([secrets.token_hex(2).upper(), secrets.token_hex(2).upper(), secrets.token_hex(2).upper()])
            db.session.add(RfidTag(epc=epc, tid=tid, public_serial=serial,
                                   activation_code_hash=generate_password_hash(issued_code)))
            db.session.commit()
            flash("Tag added to inventory. Record the activation code now; it cannot be shown again.", "success")
    tags = (
        RfidTag.query.options(selectinload(RfidTag.car).selectinload(Car.owner))
        .order_by(RfidTag.created_at.desc()).limit(100).all()
    )
    settings = RfidTagSettings.query.get(1) or RfidTagSettings(price_cents=0)
    return render_template("admin/rfid_tags.html", tags=tags, issued_code=issued_code,
                           settings=settings, pending_orders=RfidTagOrder.query.filter_by(fulfillment_status="pending").count())


@admin_bp.get("/drivers/<int:user_id>")
@login_required
def driver_profile(user_id):
    guard = require_admin()
    if guard:
        return guard
    driver = User.query.filter_by(id=user_id, deleted_at=None).first_or_404()
    cars = Car.query.filter_by(user_id=driver.id).order_by(Car.created_at.desc()).all()
    return render_template("admin/driver_profile.html", driver=driver, cars=cars)


@admin_bp.route("/rfid-tag-orders")
@login_required
def rfid_tag_orders():
    guard = require_admin()
    if guard:
        return guard
    orders = RfidTagOrder.query.order_by(RfidTagOrder.created_at.desc()).all()
    return render_template("admin/rfid_tag_orders.html", orders=orders, money=format_money)


@admin_bp.route("/rfid-tag-orders/<int:order_id>", methods=["GET", "POST"])
@login_required
def rfid_tag_order_detail(order_id):
    guard = require_admin()
    if guard:
        return guard
    order = RfidTagOrder.query.get_or_404(order_id)
    available_tags = (
        RfidTag.query.outerjoin(RfidTagOrderItem)
        .filter(RfidTag.status == "inventory", RfidTag.car_id.is_(None), RfidTagOrderItem.id.is_(None))
        .order_by(RfidTag.created_at.asc()).all()
    )
    if request.method == "POST":
        if order.payment_status != "paid":
            flash("This order must be paid before fulfillment.", "error")
            return redirect(url_for("admin.rfid_tag_order_detail", order_id=order.id))
        chosen = []
        for item in order.items:
            tag_id = request.form.get(f"tag_{item.id}", type=int)
            tag = RfidTag.query.filter_by(id=tag_id, status="inventory", car_id=None).first() if tag_id else None
            already_assigned = RfidTagOrderItem.query.filter_by(rfid_tag_id=tag_id).first() if tag_id else None
            if not tag or already_assigned or tag.id in [row[1].id for row in chosen]:
                flash("Select a different available inventory tag for every car.", "error")
                return redirect(url_for("admin.rfid_tag_order_detail", order_id=order.id))
            code = "-".join([secrets.token_hex(2).upper() for _ in range(3)])
            chosen.append((item, tag, code))
        lines = [f"Your CarBook RFID order {order.order_number} has been fulfilled.", ""]
        for item, tag, code in chosen:
            lines.extend([f"{item.car.car_year} {item.car.make} {item.car.model}",
                          f"Tag serial: {tag.public_serial}", f"Activation code: {code}", ""])
        lines.append("Sign in to CarBook, open RFID Tags, and enter the serial and activation code for the matching car.")
        now = datetime.utcnow()
        for item, tag, code in chosen:
            tag.activation_code_hash = generate_password_hash(code)
            item.rfid_tag_id = tag.id
            item.fulfilled_at = now
        order.fulfillment_status = "fulfilled"
        order.fulfilled_at = now
        db.session.flush()
        try:
            sent = send_email(order.buyer.email, f"Your RFID tags are ready — {order.order_number}", "\n".join(lines))
        except Exception:
            current_app.logger.exception("RFID fulfillment email failed")
            sent = False
        if not sent:
            db.session.rollback()
            flash("The fulfillment email could not be sent, so the order was not marked fulfilled.", "error")
            return redirect(url_for("admin.rfid_tag_order_detail", order_id=order.id))
        db.session.commit()
        flash("Order fulfilled and activation information emailed to the driver.", "success")
        return redirect(url_for("admin.rfid_tag_order_detail", order_id=order.id))
    return render_template("admin/rfid_tag_order_detail.html", order=order,
                           available_tags=available_tags, money=format_money)


def require_admin():
    if not current_user.is_authenticated:
        flash("Please sign in as enterprise admin.", "error")
        return redirect(url_for("auth.user_login"))
    if current_user.account_type != "admin":
        flash("Enterprise admin access required.", "error")
        return redirect(url_for("auth.home"))
    return None


DELETABLE_RECORDS = {
    "posts": ("Posts", SocialPost, ("title",)),
    "comments": ("Comments", SocialComment, ("body",)),
    "shares": ("Shares", SocialShare, ()),
    "groups": ("Community groups", CommunityGroup, ("name",)),
    "drivers": ("Drivers", User, ("first_name", "last_name", "email")),
    "employees": ("Track employees", Employee, ("full_name", "email")),
    "vendors": ("Vendors", VendorAccount, ("business_name", "email")),
    "admins": ("Enterprise admins", EnterpriseAdmin, ("full_name", "email")),
    "tracks": ("Race tracks", Track, ("name",)),
    "events": ("Events", Event, ("event_name",)),
    "runs": ("Runs", TrackRun, ("status", "started_at", "track_id", "event_id")),
    "cars": ("Cars", Car, ("make", "model", "car_year")),
    "registrations": ("Registrations", EventRegistration, ("event_id", "user_id")),
    "waivers": ("Driver waivers", DriverWaiver, ("status", "driver_id", "event_id")),
    "waiver-templates": ("Waiver templates", TrackWaiverTemplate, ("title", "track_id")),
    "driver-orders": ("Driver ticket orders", DriverTicketOrder, ("event_id", "user_id", "payment_status")),
    "spectator-orders": ("Spectator orders", SpectatorOrder, ("order_number",)),
    "rentals": ("Rental bookings", PrivateRentalBooking, ("status", "user_id")),
}


@admin_bp.get("/records")
@login_required
def manage_records():
    guard = require_admin()
    if guard:
        return guard
    category = request.args.get("category", "posts")
    if category not in DELETABLE_RECORDS:
        abort(404)
    _, model, fields = DELETABLE_RECORDS[category]
    search = request.args.get("q", "").strip()[:255]
    query = model.query
    if search:
        query = query.filter(or_(
            cast(model.id, String).contains(search, autoescape=True),
            *(cast(getattr(model, field), String).icontains(search, autoescape=True) for field in fields),
        ))
    page = query.order_by(model.id.desc()).paginate(per_page=30, error_out=False)
    if page.page > max(1, page.pages):
        return redirect(url_for("admin.manage_records", category=category, q=search, page=max(1, page.pages)))
    return render_template(
        "admin/manage_records.html", categories=DELETABLE_RECORDS,
        category=category, fields=fields, search=search, page=page,
    )


@admin_bp.post("/records/<category>/<int:record_id>/delete")
@login_required
def remove_record(category, record_id):
    guard = require_admin()
    if guard:
        return guard
    if category not in DELETABLE_RECORDS:
        abort(404)
    label, model, _ = DELETABLE_RECORDS[category]
    if model is EnterpriseAdmin and current_user.id == record_id:
        abort(403)
    model.query.filter_by(id=record_id).with_for_update().first_or_404()
    try:
        delete_record(model.__table__, record_id)
        db.session.commit()
    except (IntegrityError, ValueError):
        db.session.rollback()
        current_app.logger.exception("Deletion failed for %s #%s", category, record_id)
        flash("Related records prevented deletion. No changes were saved.", "error")
    else:
        if model is Track and session.get("impersonate_track_id") == record_id:
            session.pop("impersonate_track_id", None)
        current_app.logger.info(
            "Enterprise admin %s deleted %s #%s", current_user.id, category, record_id
        )
        flash(f"Deleted record #{record_id} from {label}.", "success")
    return redirect(url_for(
        "admin.manage_records", category=category,
        q=request.args.get("q", "")[:255], page=request.args.get("page", 1, type=int),
    ), code=303)


def _available_waiver_templates_for_track(provider_templates, track_id):
    provider_ids = {
        template["template_id"] for template in provider_templates
        if template.get("template_id")
    }
    if not provider_ids:
        return []
    linked_templates = TrackWaiverTemplate.query.filter(
        TrackWaiverTemplate.boldsign_template_id.in_(provider_ids)
    ).all()
    linked_track_ids = {}
    for template in linked_templates:
        linked_track_ids.setdefault(template.boldsign_template_id, set()).add(template.track_id)
    return [
        template for template in provider_templates
        if not linked_track_ids.get(template["template_id"])
        or track_id in linked_track_ids[template["template_id"]]
    ]


@admin_bp.route("/dashboard")
@login_required
def dashboard():
    guard = require_admin()
    if guard:
        return guard
    tracks = Track.query.order_by(Track.name.asc()).all()
    impersonating_track_id = session.get("impersonate_track_id")
    create_form = TrackCreateForm()
    return render_template(
        "admin/dashboard.html",
        tracks=tracks,
        impersonating_track_id=impersonating_track_id,
        create_form=create_form,
        track_count=len(tracks),
        staff_count=Employee.query.filter(Employee.deleted_at.is_(None)).count(),
        driver_count=User.query.filter(User.deleted_at.is_(None)).count(),
        vendor_count=VendorAccount.query.filter(VendorAccount.deleted_at.is_(None)).count(),
        open_report_count=CommunityReport.query.filter_by(status="open").count(),
    )


@admin_bp.route("/demo-data", methods=["GET", "POST"])
@login_required
def demo_data():
    guard = require_admin()
    if guard:
        return guard
    from .services.demo_data_service import DEMO_TRACK_NAME, create_demo_track, create_test_event, publish_demo_events
    from zoneinfo import ZoneInfo
    from sqlalchemy.exc import IntegrityError

    today = datetime.now(ZoneInfo(current_app.config.get("TRACK_TIMEZONE", "America/New_York"))).date()
    result = None
    if request.method == "POST" and request.form.get("action") == "publish":
        track = Track.query.filter_by(name=DEMO_TRACK_NAME).first_or_404()
        count = publish_demo_events(track)
        db.session.commit()
        flash(f"Made {count} demo events public.", "success")
        return redirect(url_for("admin.demo_data"))
    if request.method == "POST" and request.form.get("action") == "event":
        track = Track.query.filter_by(name=DEMO_TRACK_NAME).first_or_404()
        try:
            event = create_test_event(track, request.form.get("name", ""),
                                      datetime.strptime(request.form.get("date", ""), "%Y-%m-%d").date(),
                                      int(request.form.get("drivers", "0")), request.form.get("workflow"))
            db.session.commit()
            flash(f"Created {event.event_name} for {event.event_date:%b %d, %Y}.", "success")
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "error")
        return redirect(url_for("admin.demo_data"))
    if request.method == "POST":
        try:
            result = create_demo_track(today)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            # A simultaneous request may have created the unique demo track.
            track = Track.query.filter_by(name=DEMO_TRACK_NAME).first()
            if not track:
                raise
            result = {"track": track, "created": False, "password": None}
    track = Track.query.filter_by(name=DEMO_TRACK_NAME).first()
    response = current_app.make_response(render_template("admin/demo_data.html", track=track, result=result, today=today))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@admin_bp.route("/community-reports")
@login_required
def community_reports():
    guard = require_admin()
    if guard:
        return guard
    selected_status = (request.args.get("status") or "open").strip().lower()
    if selected_status not in {"open", "actioned", "resolved", "dismissed", "all"}:
        selected_status = "open"
    query = CommunityReport.query.order_by(CommunityReport.created_at.desc())
    if selected_status != "all":
        query = query.filter(CommunityReport.status == selected_status)
    reports = query.limit(250).all()
    counts = {
        status: CommunityReport.query.filter_by(status=status).count()
        for status in ("open", "actioned", "resolved", "dismissed")
    }
    return render_template(
        "admin/community_reports.html",
        reports=reports,
        selected_status=selected_status,
        counts=counts,
    )


@admin_bp.route("/community-reports/<int:report_id>", methods=["POST"])
@login_required
def review_community_report(report_id):
    guard = require_admin()
    if guard:
        return guard
    report = CommunityReport.query.get_or_404(report_id)
    action = (request.form.get("action") or "").strip().lower()
    resolution_note = (request.form.get("resolution_note") or "").strip()[:500]
    if action == "remove_content":
        if report.share:
            CommunityReport.query.filter_by(share_id=report.share.id).update(
                {"share_id": None, "post_id": None}, synchronize_session=False
            )
            db.session.delete(report.share)
        elif report.comment:
            CommunityReport.query.filter_by(comment_id=report.comment.id).update(
                {"comment_id": None}, synchronize_session=False
            )
            db.session.delete(report.comment)
        elif report.post:
            CommunityReport.query.filter_by(post_id=report.post.id).update(
                {"post_id": None, "comment_id": None, "share_id": None},
                synchronize_session=False,
            )
            db.session.delete(report.post)
        report.status = "actioned"
        default_note = "Reported content removed."
    elif action == "suspend_user" and report.reported_user:
        report.reported_user.community_suspended_at = datetime.utcnow()
        report.status = "actioned"
        default_note = "Reported user suspended from Community."
    elif action == "restore_user" and report.reported_user:
        report.reported_user.community_suspended_at = None
        report.status = "resolved"
        default_note = "Community access restored after review."
    elif action == "dismiss":
        report.status = "dismissed"
        default_note = "Report reviewed; no violation found."
    elif action == "resolve":
        report.status = "resolved"
        default_note = "Report resolved."
    else:
        flash("Choose a valid moderation action.", "error")
        return redirect(url_for("admin.community_reports"))
    report.resolution_note = resolution_note or default_note
    report.reviewed_by_admin_id = current_user.id
    report.reviewed_at = datetime.utcnow()
    db.session.commit()
    flash("Community report updated.", "success")
    return redirect(url_for("admin.community_reports", status="open"))


@admin_bp.route("/settings/coupons", methods=["GET", "POST"])
@login_required
def coupons():
    guard = require_admin()
    if guard:
        return guard
    track_id = None
    submitted = {}
    if request.method == "POST":
        submitted = request.form.to_dict()
        submitted["products"] = request.form.getlist("products")
        try:
            create_coupon(track_id, submitted)
        except CouponError as exc:
            flash(str(exc), "error")
        else:
            flash("Coupon created.", "success")
            return redirect(url_for("admin.coupons"))
    return render_template(
        "shared/coupons.html", dashboard=coupon_dashboard(track_id), submitted=submitted,
        settings_url=url_for("admin.settings"), revoke_endpoint="admin.coupon_revoke",
        enterprise=track_id is None,
    )


@admin_bp.post("/settings/coupons/<int:coupon_id>/revoke")
@login_required
def coupon_revoke(coupon_id):
    guard = require_admin()
    if guard:
        return guard
    revoke_coupon(None, coupon_id)
    flash("Coupon revoked.", "success")
    return redirect(url_for("admin.coupons"))


@admin_bp.route("/settings")
@login_required
def settings():
    guard = require_admin()
    if guard:
        return guard
    smtp_settings = SystemEmailSettings.query.get(1)
    email_config = get_email_configuration(include_password=False)
    wallet_config = get_wallet_configuration(include_secrets=False)
    enterprise_payment_methods = {
        method.provider: method
        for method in EnterprisePaymentMethod.query.all()
    }
    enterprise_env_status = {
        "stripe": {
            "public_key": False,
            "secret_key": bool(current_app.config.get("STRIPE_SECRET_KEY")),
            "webhook_secret": bool(current_app.config.get("STRIPE_WEBHOOK_SECRET")),
            "mode": "live",
        },
        "paypal": {
            "public_key": bool(current_app.config.get("PAYPAL_CLIENT_ID")),
            "secret_key": bool(current_app.config.get("PAYPAL_SECRET_KEY")),
            "webhook_secret": bool(current_app.config.get("PAYPAL_WEBHOOK_ID")),
            "mode": current_app.config.get("PAYPAL_MODE", "live"),
        },
    }
    return render_template(
        "admin/settings.html",
        smtp_settings=smtp_settings,
        email_config=email_config,
        wallet_config=wallet_config,
        enterprise_payment_methods=enterprise_payment_methods,
        enterprise_payment_providers=ENTERPRISE_PAYMENT_PROVIDERS,
        enterprise_payment_docs=ENTERPRISE_PAYMENT_DOCS,
        enterprise_env_status=enterprise_env_status,
        stripe_webhook_url=payment_webhook_url("stripe"),
        paypal_webhook_url=payment_webhook_url("paypal"),
    )


@admin_bp.route("/settings/wallets", methods=["POST"])
@login_required
def update_wallet_settings():
    guard = require_admin()
    if guard:
        return guard

    settings = SystemWalletSettings.query.get(1)
    if not settings:
        settings = SystemWalletSettings(id=1)
        db.session.add(settings)

    apple_enabled = request.form.get("apple_enabled") == "1"
    google_enabled = request.form.get("google_enabled") == "1"
    apple_pass_type_id = (request.form.get("apple_pass_type_id") or "").strip()
    apple_team_id = (request.form.get("apple_team_id") or "").strip()
    apple_password = request.form.get("apple_certificate_password") or ""
    google_issuer_id = (request.form.get("google_issuer_id") or "").strip()
    apple_file = request.files.get("apple_certificate")
    google_file = request.files.get("google_service_account")
    apple_bytes = apple_file.read() if apple_file and apple_file.filename else b""
    google_bytes = google_file.read() if google_file and google_file.filename else b""

    if request.form.get("clear_apple_certificate") == "1":
        settings.apple_certificate_encrypted = None
        settings.apple_certificate_password_encrypted = None
    if request.form.get("clear_google_service_account") == "1":
        settings.google_service_account_encrypted = None

    errors = []
    if apple_bytes:
        if len(apple_bytes) > 1_500_000:
            errors.append("The Apple Wallet certificate must be smaller than 1.5 MB.")
        else:
            try:
                from cryptography.x509.oid import NameOID
                from cryptography.hazmat.primitives.serialization import pkcs12

                key, certificate, _ = pkcs12.load_key_and_certificates(
                    apple_bytes, apple_password.encode() or None
                )
                if not key or not certificate:
                    raise ValueError("Signing identity missing")
                certificate_pass_ids = certificate.subject.get_attributes_for_oid(
                    NameOID.USER_ID
                )
                if (
                    apple_pass_type_id
                    and certificate_pass_ids
                    and certificate_pass_ids[0].value != apple_pass_type_id
                ):
                    errors.append(
                        "The Apple certificate does not match the entered Pass Type ID."
                    )
                certificate_team_ids = certificate.subject.get_attributes_for_oid(
                    NameOID.ORGANIZATIONAL_UNIT_NAME
                )
                if (
                    apple_team_id
                    and certificate_team_ids
                    and certificate_team_ids[0].value != apple_team_id
                ):
                    errors.append("The Apple certificate does not match the entered Team ID.")
            except Exception:
                errors.append("The Apple certificate or its password is not valid.")
    if google_bytes:
        if len(google_bytes) > 500_000:
            errors.append("The Google service-account file must be smaller than 500 KB.")
        else:
            try:
                google_data = json.loads(google_bytes.decode("utf-8"))
                if not google_data.get("client_email") or not google_data.get("private_key"):
                    raise ValueError("Required service-account fields are missing")
                from cryptography.hazmat.primitives import serialization

                serialization.load_pem_private_key(
                    google_data["private_key"].encode("utf-8"), password=None
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                errors.append("Upload a valid Google service-account JSON file.")

    apple_certificate_will_exist = bool(
        apple_bytes or settings.apple_certificate_encrypted
    )
    google_account_will_exist = bool(
        google_bytes or settings.google_service_account_encrypted
    )
    if apple_enabled:
        if not apple_pass_type_id or not apple_team_id:
            errors.append("Apple Pass Type ID and Team ID are required.")
        if not apple_certificate_will_exist:
            errors.append("Upload an Apple Wallet signing certificate (.p12).")
    if google_enabled:
        if not google_issuer_id:
            errors.append("Google Wallet Issuer ID is required.")
        if not google_account_will_exist:
            errors.append("Upload a Google Wallet service-account JSON file.")

    if errors:
        db.session.rollback()
        for error in errors:
            flash(error, "error")
        return redirect(url_for("admin.settings") + "#wallet-passes")

    settings.apple_enabled = apple_enabled
    settings.apple_pass_type_id = apple_pass_type_id or None
    settings.apple_team_id = apple_team_id or None
    settings.google_enabled = google_enabled
    settings.google_issuer_id = google_issuer_id or None
    settings.updated_by_admin_id = current_user.id
    if apple_bytes:
        settings.apple_certificate_encrypted = encrypt_secret(apple_bytes)
        settings.apple_certificate_password_encrypted = encrypt_secret(apple_password)
    elif apple_password:
        settings.apple_certificate_password_encrypted = encrypt_secret(apple_password)
    if google_bytes:
        settings.google_service_account_encrypted = encrypt_secret(
            google_bytes.decode("utf-8")
        )
    db.session.commit()
    flash("Wallet pass settings updated.", "success")
    return redirect(url_for("admin.settings") + "#wallet-passes")


@admin_bp.route("/settings/store-payments", methods=["POST"])
@login_required
def update_enterprise_payment_settings():
    guard = require_admin()
    if guard:
        return guard

    selected = {
        provider
        for provider in ENTERPRISE_PAYMENT_PROVIDERS
        if request.form.get(f"provider_enabled_{provider}") == "1"
    }
    if not selected:
        flash("Enable at least one enterprise store payment provider.", "error")
        return redirect(url_for("admin.settings") + "#enterprise-payments")

    for provider in ENTERPRISE_PAYMENT_PROVIDERS:
        method = EnterprisePaymentMethod.query.filter_by(provider=provider).first()
        if not method:
            method = EnterprisePaymentMethod(provider=provider)
            db.session.add(method)
        method.is_enabled = provider in selected
        requested_mode = (request.form.get(f"provider_mode_{provider}") or "live").strip().lower()
        method.mode = requested_mode if requested_mode in {"live", "test"} else "live"
        for field in ("public_key", "secret_key", "webhook_secret"):
            value = (request.form.get(f"{provider}_{field}") or "").strip()
            if value:
                setattr(method, field, value)
            if request.form.get(f"{provider}_clear_{field}") == "1":
                setattr(method, field, None)

            test_field = f"test_{field}"
            test_value = (request.form.get(f"{provider}_{test_field}") or "").strip()
            if test_value:
                setattr(method, test_field, test_value)
            if request.form.get(f"{provider}_clear_{test_field}") == "1":
                setattr(method, test_field, None)

    db.session.commit()
    flash("Enterprise store payment settings updated.", "success")
    return redirect(url_for("admin.settings") + "#enterprise-payments")


@admin_bp.route("/settings/smtp", methods=["POST"])
@login_required
def update_smtp_settings():
    guard = require_admin()
    if guard:
        return guard

    smtp_settings = SystemEmailSettings.query.get(1)
    if not smtp_settings:
        smtp_settings = SystemEmailSettings(id=1)
        db.session.add(smtp_settings)

    server = (request.form.get("server") or "").strip()
    username = (request.form.get("username") or "").strip()
    sender_name = (request.form.get("sender_name") or "").strip()
    sender_email = (request.form.get("sender_email") or "").strip()
    security = (request.form.get("security") or "starttls").strip().lower()
    password = request.form.get("password") or ""
    is_enabled = request.form.get("is_enabled") == "1"

    try:
        port = int(request.form.get("port") or "587")
    except ValueError:
        port = 0

    errors = []
    if not server:
        errors.append("SMTP server is required.")
    if not 1 <= port <= 65535:
        errors.append("SMTP port must be between 1 and 65535.")
    if security not in {"starttls", "ssl", "none"}:
        errors.append("Select a valid SMTP security method.")
    if not sender_email:
        errors.append("Sender email is required.")
    else:
        try:
            sender_email = validate_email(
                sender_email,
                check_deliverability=False,
            ).normalized
        except EmailNotValidError:
            errors.append("Enter a valid sender email address.")
    password_will_exist = bool(password or smtp_settings.password_encrypted)
    if username and not password_will_exist:
        errors.append("Enter the SMTP password for this username.")

    if errors:
        for error in errors:
            flash(error, "error")
        return redirect(url_for("admin.settings"))

    smtp_settings.is_enabled = is_enabled
    smtp_settings.server = server
    smtp_settings.port = port
    smtp_settings.security = security
    smtp_settings.username = username or None
    smtp_settings.sender_name = sender_name or "Track Ops"
    smtp_settings.sender_email = sender_email
    smtp_settings.updated_by_admin_id = current_user.id
    if password:
        smtp_settings.password_encrypted = encrypt_smtp_password(password)

    db.session.commit()
    flash(
        "SMTP settings saved. Send a test email to verify delivery."
        if is_enabled
        else "SMTP settings saved with email delivery disabled.",
        "success",
    )
    return redirect(url_for("admin.settings"))


@admin_bp.route("/settings/smtp/test", methods=["POST"])
@login_required
def test_smtp_settings():
    guard = require_admin()
    if guard:
        return guard
    recipient = (request.form.get("test_email") or current_user.email or "").strip()
    try:
        recipient = validate_email(recipient, check_deliverability=False).normalized
    except EmailNotValidError:
        flash("Enter a valid test recipient email address.", "error")
        return redirect(url_for("admin.settings"))

    try:
        sent = send_email(
            recipient,
            "Track Ops SMTP test",
            "Your Track Ops SMTP configuration is working.\n\nYou can now send account credentials, order receipts, and other platform emails.",
        )
    except Exception as exc:
        current_app.logger.exception("SMTP test email failed")
        flash(f"SMTP test failed: {exc}", "error")
        return redirect(url_for("admin.settings"))
    if not sent:
        flash("SMTP test was not sent. Enable email delivery and complete the settings first.", "error")
        return redirect(url_for("admin.settings"))
    flash(f"Test email sent to {recipient}.", "success")
    return redirect(url_for("admin.settings"))


@admin_bp.route("/orders")
@login_required
def orders():
    guard = require_admin()
    if guard:
        return guard
    all_rows = load_order_rows()
    search = (request.args.get("q") or "").strip()
    payment_status = (request.args.get("status") or "").strip().lower()
    kind = (request.args.get("kind") or "").strip().lower()
    provider = (request.args.get("provider") or "").strip().lower()
    selected_track_id = request.args.get("track_id", type=int)
    rows = filter_order_rows(
        all_rows,
        search=search,
        payment_status=payment_status,
        kind=kind,
        provider=provider,
        track_id=selected_track_id,
    )
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 50
    total_pages = max(1, (len(rows) + per_page - 1) // per_page)
    page = min(page, total_pages)
    page_rows = rows[(page - 1) * per_page : page * per_page]
    return render_template(
        "shared/orders.html",
        title="All Orders",
        subtitle="Driver tickets, event tickets, and private rentals across every track.",
        rows=page_rows,
        summary=summarize_orders(rows),
        providers=sorted({row["provider"] for row in all_rows}),
        tracks=Track.query.order_by(Track.name.asc()).all(),
        selected_track_id=selected_track_id,
        search=search,
        selected_status=payment_status,
        selected_kind=kind,
        selected_provider=provider,
        page=page,
        total_pages=total_pages,
        list_endpoint="admin.orders",
        detail_endpoint="admin.order_detail",
        show_track=True,
        money=format_money,
    )


@admin_bp.route("/orders/<kind>/<int:order_id>")
@login_required
def order_detail(kind, order_id):
    guard = require_admin()
    if guard:
        return guard
    if kind == "spectator":
        order = SpectatorOrder.query.get_or_404(order_id)
        if not order.items:
            return "Order has no event items", 404
        if ensure_order_ticket_codes(order):
            db.session.commit()
        track = order.items[0].event.track
        items = list(order.items)
        registration = None
    elif kind == "driver":
        order = DriverTicketOrder.query.get_or_404(order_id)
        track = order.event.track
        registration = EventRegistration.query.filter_by(
            event_id=order.event_id,
            user_id=order.user_id,
        ).first()
    elif kind == "rental":
        order = PrivateRentalBooking.query.get_or_404(order_id)
        track = order.slot.track
        registration = (
            EventRegistration.query.filter_by(
                event_id=order.event_id,
                user_id=order.user_id,
            ).first()
            if order.event_id
            else None
        )
    else:
        return "Unknown order type", 404
    return render_template(
        "shared/order_detail.html",
        title="Order Details",
        kind=kind,
        order=order,
        track=track,
        registration=registration,
        items=items if kind == "spectator" else [],
        payment_status=effective_payment_status(order),
        money=format_money,
        back_endpoint="admin.orders",
        resend_endpoint="admin.resend_order_email",
    )


@admin_bp.route("/orders/<kind>/<int:order_id>/resend-email", methods=["POST"])
@login_required
def resend_order_email(kind, order_id):
    guard = require_admin()
    if guard:
        return guard
    if kind == "spectator":
        order = SpectatorOrder.query.get_or_404(order_id)
        if ensure_order_ticket_codes(order):
            db.session.commit()
        recipient = order.guest_email
        send_fn = send_spectator_order_receipt
        success_message = f"Tickets were resent to {recipient}."
    elif kind == "driver":
        order = DriverTicketOrder.query.get_or_404(order_id)
        recipient = order.buyer.email
        send_fn = send_driver_purchase_receipt
        success_message = f"Driver confirmation was resent to {recipient}."
    elif kind == "rental":
        order = PrivateRentalBooking.query.get_or_404(order_id)
        recipient = order.buyer.email
        send_fn = send_private_rental_confirmation
        success_message = f"Private rental confirmation was resent to {recipient}."
    else:
        return "Unknown order type", 404

    if effective_payment_status(order) != "paid":
        flash("This email cannot be resent until payment is confirmed.", "error")
        return redirect(url_for("admin.order_detail", kind=kind, order_id=order_id))
    try:
        sent = send_fn(order)
    except Exception:
        current_app.logger.exception("Could not resend %s order email for order %s", kind, order_id)
        sent = False
    if not sent:
        flash("The email could not be sent. Check the SMTP settings and try again.", "error")
    else:
        flash(success_message, "success")
    return redirect(url_for("admin.order_detail", kind=kind, order_id=order_id))


@admin_bp.route("/accounts")
@login_required
def accounts():
    guard = require_admin()
    if guard:
        return guard
    query = (request.args.get("q") or "").strip()
    employees_query = Employee.query.join(Track).filter(Employee.deleted_at.is_(None))
    users_query = User.query.filter(User.deleted_at.is_(None))
    admins_query = EnterpriseAdmin.query.filter(EnterpriseAdmin.deleted_at.is_(None))
    vendors_query = VendorAccount.query.filter(VendorAccount.deleted_at.is_(None))
    if query:
        pattern = f"%{query}%"
        employees_query = employees_query.filter(
            or_(
                Employee.full_name.ilike(pattern),
                Employee.email.ilike(pattern),
                Track.name.ilike(pattern),
            )
        )
        users_query = users_query.filter(
            or_(
                User.first_name.ilike(pattern),
                User.last_name.ilike(pattern),
                User.username.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
        admins_query = admins_query.filter(
            or_(
                EnterpriseAdmin.full_name.ilike(pattern),
                EnterpriseAdmin.email.ilike(pattern),
            )
        )
        vendors_query = vendors_query.filter(
            or_(
                VendorAccount.business_name.ilike(pattern),
                VendorAccount.full_name.ilike(pattern),
                VendorAccount.email.ilike(pattern),
            )
        )
    employees = employees_query.order_by(Employee.created_at.desc()).limit(100).all()
    users = users_query.order_by(User.created_at.desc()).limit(100).all()
    admins = admins_query.order_by(EnterpriseAdmin.created_at.desc()).limit(100).all()
    vendors = vendors_query.order_by(VendorAccount.created_at.desc()).limit(100).all()
    return render_template(
        "admin/accounts.html",
        employees=employees,
        users=users,
        admins=admins,
        vendors=vendors,
        query=query,
    )


@admin_bp.route(
    "/accounts/<account_type>/<int:account_id>/reset-password",
    methods=["POST"],
)
@login_required
def reset_account_password(account_type, account_id):
    guard = require_admin()
    if guard:
        return guard
    account_models = {
        "driver": User,
        "employee": Employee,
        "admin": EnterpriseAdmin,
        "vendor": VendorAccount,
    }
    model = account_models.get(account_type)
    if not model:
        flash("Unknown account type.", "error")
        return redirect(url_for("admin.accounts"))
    account = model.query.filter_by(id=account_id, deleted_at=None).first_or_404()
    plaintext_password = generate_random_password()
    account.password_hash = generate_password_hash(plaintext_password)
    account.must_change_password = True
    try:
        db.session.flush()
        if account_type == "driver":
            sent = send_user_login_email(
                account,
                plaintext_password,
                url_for("auth.user_login", _external=True),
                is_reset=True,
            )
        elif account_type == "employee":
            sent = send_employee_login_email(
                account,
                plaintext_password,
                account.track,
                url_for("auth.user_login", _external=True),
                is_reset=True,
            )
        elif account_type == "admin":
            sent = send_admin_login_email(
                account,
                plaintext_password,
                url_for("auth.user_login", _external=True),
                is_reset=True,
            )
        else:
            sent = send_vendor_login_email(
                account,
                plaintext_password,
                url_for("auth.user_login", _external=True),
                is_reset=True,
            )
    except Exception:
        current_app.logger.exception("Could not send enterprise password reset email")
        sent = False
    if not sent:
        db.session.rollback()
        flash("Password was not changed because the reset email could not be delivered.", "error")
        return redirect(url_for("admin.accounts", q=(request.form.get("q") or "").strip()))
    db.session.commit()
    flash(f"A new password was emailed to {account.email}.", "success")
    return redirect(url_for("admin.accounts", q=(request.form.get("q") or "").strip()))


@admin_bp.route("/tracks/new", methods=["POST"])
@login_required
def create_track():
    guard = require_admin()
    if guard:
        return guard
    form = TrackCreateForm()
    if form.validate_on_submit():
        existing = Track.query.filter_by(name=form.name.data.strip()).first()
        if existing:
            flash("Track name already exists.", "error")
        else:
            owner_email = form.owner_email.data.lower().strip()
            email_in_use = any(
                model.query.filter_by(email=owner_email, deleted_at=None).first()
                for model in (User, Employee, EnterpriseAdmin, VendorAccount)
            )
            if email_in_use:
                flash("That onboarding email is already used by another Track Ops account.", "error")
                return redirect(url_for("admin.dashboard"))
            plaintext_password = generate_random_password()
            track = Track(
                name=form.name.data.strip(),
                city=form.city.data.strip(),
                state=form.state.data.strip(),
            )
            db.session.add(track)
            try:
                db.session.flush()
                owner = Employee(
                    track_id=track.id,
                    full_name=form.owner_name.data.strip(),
                    email=owner_email,
                    password_hash=generate_password_hash(plaintext_password),
                    must_change_password=True,
                    role="office_staff",
                )
                db.session.add(owner)
                db.session.flush()
                sent = send_employee_login_email(
                    owner,
                    plaintext_password,
                    track,
                    url_for("auth.user_login", _external=True),
                )
            except Exception:
                current_app.logger.exception("Could not onboard the first office user")
                sent = False
            if not sent:
                db.session.rollback()
                flash(
                    "The track was not created because the first user’s welcome email could not be delivered.",
                    "error",
                )
                return redirect(url_for("admin.dashboard"))
            db.session.commit()
            flash(f"{track.name} was created and a welcome email was sent to {owner.email}.", "success")
    else:
        errors = [error for field in form for error in field.errors]
        flash(errors[0] if errors else "Could not create track.", "error")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/impersonate/<int:track_id>", methods=["POST"])
@login_required
def impersonate_track(track_id):
    guard = require_admin()
    if guard:
        return guard
    track = Track.query.get_or_404(track_id)
    session["impersonate_track_id"] = track.id
    flash(f"Now impersonating track: {track.name}", "success")
    return redirect(url_for("employee.dashboard"))


@admin_bp.route("/impersonate/clear", methods=["POST"])
@login_required
def clear_impersonation():
    guard = require_admin()
    if guard:
        return guard
    session.pop("impersonate_track_id", None)
    flash("Impersonation cleared.", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/waivers")
@login_required
def waivers():
    guard = require_admin()
    if guard:
        return guard
    track_id = session.get("impersonate_track_id")
    track = Track.query.get(track_id) if track_id else None
    templates = []
    waiver_records = []
    boldsign_templates = []
    if track_id:
        templates = (
            TrackWaiverTemplate.query.filter_by(track_id=track_id)
            .order_by(TrackWaiverTemplate.updated_at.desc())
            .all()
        )
        waiver_records = (
            DriverWaiver.query.filter_by(track_id=track_id)
            .order_by(DriverWaiver.updated_at.desc())
            .limit(100)
            .all()
        )
        try:
            boldsign_templates = _available_waiver_templates_for_track(
                list_templates(), track_id
            )
        except Exception as exc:
            flash(f"Could not load BoldSign templates: {exc}", "error")
    return render_template(
        "admin/waivers.html",
        templates=templates,
        waiver_records=waiver_records,
        boldsign_templates=boldsign_templates,
        track_id=track_id,
        track=track,
    )


@admin_bp.route("/waivers/new", methods=["GET", "POST"])
@login_required
def waivers_new():
    guard = require_admin()
    if guard:
        return guard
    track_id = session.get("impersonate_track_id")
    if not track_id:
        flash("Select a track to impersonate first.", "error")
        return redirect(url_for("admin.dashboard"))
    form = WaiverTemplateForm()
    if request.method == "GET":
        pref_template_id = request.args.get("template_id", "").strip()
        pref_title = request.args.get("title", "").strip()
        if pref_template_id and not form.boldsign_template_id.data:
            form.boldsign_template_id.data = pref_template_id
        if pref_title and not form.title.data:
            form.title.data = pref_title
    if form.validate_on_submit():
        provider_template_id = form.boldsign_template_id.data.strip()
        claimed_by_another_track = TrackWaiverTemplate.query.filter(
            TrackWaiverTemplate.boldsign_template_id == provider_template_id,
            TrackWaiverTemplate.track_id != track_id,
        ).first()
        if claimed_by_another_track:
            flash("That BoldSign template is already assigned to another track.", "error")
            return render_template("admin/waivers_new.html", form=form)
        existing = TrackWaiverTemplate.query.filter_by(
            track_id=track_id, boldsign_template_id=provider_template_id
        ).first()
        if existing:
            flash("That BoldSign template is already linked for this track.", "error")
            return render_template("admin/waivers_new.html", form=form)
        if form.is_active.data and form.required_for_checkin.data:
            TrackWaiverTemplate.query.filter_by(
                track_id=track_id, is_active=True, required_for_checkin=True
            ).update({"is_active": False, "required_for_checkin": False})
        template = TrackWaiverTemplate(
            track_id=track_id,
            title=form.title.data.strip(),
            boldsign_template_id=provider_template_id,
            is_active=bool(form.is_active.data),
            required_for_checkin=bool(form.required_for_checkin.data),
        )
        db.session.add(template)
        db.session.commit()
        flash("Waiver template saved.", "success")
        return redirect(url_for("admin.waivers"))
    return render_template("admin/waivers_new.html", form=form)


@admin_bp.route("/waivers/templates/<int:template_id>/delete", methods=["POST"])
@login_required
def waivers_delete_template(template_id):
    guard = require_admin()
    if guard:
        return guard
    track_id = session.get("impersonate_track_id")
    template = TrackWaiverTemplate.query.get_or_404(template_id)
    if not track_id or template.track_id != track_id:
        flash("Template does not belong to the impersonated track.", "error")
        return redirect(url_for("admin.waivers"))
    if Event.query.filter_by(track_id=track_id, waiver_template_id=template.id).first():
        flash("This waiver is assigned to an event and cannot be deleted.", "error")
        return redirect(url_for("admin.waivers"))
    db.session.delete(template)
    db.session.commit()
    flash("Waiver template deleted.", "success")
    return redirect(url_for("admin.waivers"))


@admin_bp.route("/waivers/records/<int:waiver_id>/delete", methods=["POST"])
@login_required
def waivers_delete_record(waiver_id):
    guard = require_admin()
    if guard:
        return guard
    track_id = session.get("impersonate_track_id")
    waiver = DriverWaiver.query.get_or_404(waiver_id)
    if not track_id or waiver.track_id != track_id:
        flash("Waiver record does not belong to the impersonated track.", "error")
        return redirect(url_for("admin.waivers"))
    db.session.delete(waiver)
    db.session.commit()
    flash("Driver waiver record deleted.", "success")
    return redirect(url_for("admin.waivers"))
