from datetime import date, datetime, timedelta
import base64
import json
import secrets
from io import BytesIO
from decimal import Decimal

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from .forms import EmployeeCreateForm, EventForm, InspectionForm, InspectionRuleForm, PrivateRentalSlotForm, TrackEmailTemplateForm, TrackProfileForm
from .models import (
    Car,
    CameraDevice,
    DriverClassChange,
    DriverNote,
    DriverTicketOrder,
    DriverWaiver,
    Employee,
    Event,
    EventClassSlot,
    EventLineupLane,
    EventRegistration,
    Inspection,
    InspectionItem,
    InspectionRule,
    PrivateRentalBooking,
    PrivateRentalSlot,
    RunGroup,
    RunGroupAssignment,
    ScannerDevice,
    ScannerObservation,
    SpectatorOrder,
    SpectatorOrderItem,
    SpectatorTicketType,
    SpectatorTicketOrder,
    Track,
    TrackCarStatus,
    TrackRun,
    TrackRunParticipant,
    TrackRunVideo,
    TrackDriverClass,
    TrackDriverClassOption,
    TrackEmailTemplate,
    TrackLayout,
    TrackPaymentMethod,
    TrackWaiverTemplate,
    User,
    VendorAccount,
    db,
)
from .services.coupon_service import CouponError, coupon_dashboard, create_coupon, revoke_coupon
from .services.boldsign_service import (
    create_embedded_template_url,
    get_embedded_template_edit_url,
    list_templates,
)
from .services.boldsign_service import delete_template as boldsign_delete_template
from .security import generate_random_password
from .services.email_service import (
    send_driver_purchase_receipt,
    send_employee_login_email,
    send_private_rental_confirmation,
    send_spectator_order_receipt,
)
from .services.storage_service import upload_public_image
from .services.storage_service import build_presigned_read_url
from .services.capacity_service import driver_order_fits_capacity, ticket_availability
from .services.event_removal_service import (
    clear_reviewed_calendar, remove_reviewed_events, review_event_removal, review_rental_removal,
)
from .services.order_service import filter_order_rows, format_money, load_order_rows, summarize_orders
from .services.payment_service import effective_payment_status, payment_is_confirmed, payment_webhook_url
from .services.rental_calendar_service import (
    RentalScheduleApprovalRequired, closed_rental_dates, create_private_opening, customer_rental_slots,
    lock_rental_track, office_rental_booking, prepare_public_event_date,
    refresh_rental_calendar, rental_date, reopen_rental_dates,
    rental_policy_payload, rental_today, reschedule_private_day, save_rental_override, save_rental_policy, save_rental_schedule,
)
from .services.rental_operations_service import can_refund_rental, notify_private_day_move, refund_private_day
from .services.rental_service import (
    MAX_RENTAL_BATCH_DAYS,
    RentalInviteError,
    active_bookings_by_slot,
    confirmed_private_rental,
    event_conflicts_with_rental_slot,
    publish_rental_availability,
    rental_month_context,
)
from .services.run_service import expire_stale_track_states
from .services.ticket_service import ensure_order_ticket_codes, normalize_ticket_code
from .services.track_logo_service import InvalidTrackLogo, TrackLogoStorageError, store_track_logo
from .services.waiver_service import (
    WAIVER_REPLACEMENT_WARNING, EventWaiverChangeError, event_waiver_options,
    event_waiver_status, replace_event_waiver, required_waiver_template_for_event,
)


employee_bp = Blueprint("employee", __name__, url_prefix="/employee")

EMAIL_TEMPLATE_DEFINITIONS = {
    "spectator_purchase_receipt": {
        "label": "Event Ticket Purchase Receipt",
        "description": "Sent after a spectator or vendor ticket order is paid or recorded.",
        "subject": "Your tickets for {track_name}",
        "body": "Hi {buyer_name},\n\nYour event ticket order {order_number} is confirmed.\n\nEvent tickets:\n{ticket_lines}\n\nTotal: {order_total}\n\nPresent each ticket's QR code at the gate.\n\nThanks,\n{track_name}",
    },
    "driver_purchase_receipt": {
        "label": "Driver Purchase Receipt",
        "description": "Sent after a driver ticket is paid or recorded.",
        "subject": "Driver ticket confirmed for {event_name}",
        "body": "Hi {driver_name},\n\nYour driver ticket for {event_name} at {track_name} is confirmed.\n\nCar: {car_name}\nTotal: {order_total}\nTicket code: {ticket_code}\nQR link: {ticket_qr_link}\n\nPresent the QR code below at driver check-in. Complete any required waiver and inspection before you are ready to race.\n\nThanks,\n{track_name}",
    },
}

PAYMENT_PROVIDER_CHOICES = {
    "stripe": "Stripe",
    "paypal": "PayPal",
    "toast": "Toast",
    "quickbooks": "QuickBooks Payments",
    "other": "Other / Manual",
}

PAYMENT_PROVIDER_DOCS = {
    "stripe": "https://docs.stripe.com/keys",
    "paypal": "https://developer.paypal.com/api/rest/",
    "toast": "https://doc.toasttab.com/doc/devguide/authentication.html",
    "quickbooks": "https://developer.intuit.com/app/developer/qbpayments/docs/develop",
}

STAFF_ROLE_LABELS = {
    "track_staff": "Track staff",
    "office_staff": "Office staff",
}


def require_employee():
    if not current_user.is_authenticated:
        flash("Please sign in as a track employee.", "error")
        return redirect(url_for("auth.user_login"))
    if current_user.account_type == "admin":
        if session.get("impersonate_track_id"):
            return None
        flash("Choose a track to impersonate first.", "error")
        return redirect(url_for("admin.dashboard"))
    if current_user.account_type != "employee":
        flash("Employee access required for that page.", "error")
        return redirect(url_for("user.dashboard"))
    return None


def has_office_access():
    """Office staff and impersonating enterprise admins can manage the back office."""
    if current_user.account_type == "admin":
        return bool(session.get("impersonate_track_id"))
    return current_user.account_type == "employee" and getattr(current_user, "role", None) == "office_staff"


def require_office_staff():
    guard = require_employee()
    if guard:
        return guard
    if not has_office_access():
        flash("Office staff access required for that page.", "error")
        return redirect(url_for("employee.dashboard"))
    return None


def active_track_id():
    if current_user.account_type == "admin":
        return int(session.get("impersonate_track_id"))
    return current_user.track_id


def _available_waiver_templates_for_track(provider_templates, track_id):
    """Return templates that are unclaimed or already linked to this track."""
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


def _waiver_editor_complete_url():
    configured_base = (current_app.config.get("APP_BASE_URL") or "").rstrip("/")
    callback_path = url_for("employee.waiver_template_complete")
    return f"{configured_base}{callback_path}" if configured_base else url_for(
        "employee.waiver_template_complete", _external=True
    )


def _configure_event_waiver_choices(form, event=None):
    track_id = active_track_id()
    local_templates = TrackWaiverTemplate.query.filter_by(track_id=track_id).all()
    titles_by_provider_id = {
        template.boldsign_template_id: template.title for template in local_templates
    }
    form.waiver_template_id.choices = [("", "Select a driver waiver")] + sorted(
        titles_by_provider_id.items(), key=lambda item: item[1].lower()
    )
    if request.method == "GET":
        selected = required_waiver_template_for_event(event) if event else (
            TrackWaiverTemplate.query.filter_by(
                track_id=track_id, is_active=True, required_for_checkin=True
            ).order_by(TrackWaiverTemplate.updated_at.desc(), TrackWaiverTemplate.id.desc()).first()
        )
        form.waiver_template_id.data = selected.boldsign_template_id if selected else ""
    return titles_by_provider_id


def _resolve_event_waiver(provider_template_id, titles_by_provider_id):
    provider_template_id = (provider_template_id or "").strip()
    if not provider_template_id or provider_template_id not in titles_by_provider_id:
        return None
    template = TrackWaiverTemplate.query.filter_by(
        track_id=active_track_id(), boldsign_template_id=provider_template_id
    ).first()
    return template


def _get_or_create_track_driver_class(track_id, user_id):
    record = TrackDriverClass.query.filter_by(track_id=track_id, user_id=user_id).first()
    if not record:
        class_names = _track_class_names(track_id)
        default_class = "C" if "C" in class_names else class_names[0]
        record = TrackDriverClass(track_id=track_id, user_id=user_id, driver_class=default_class)
        db.session.add(record)
        db.session.flush()
    return record


def _track_class_options(track_id):
    options = TrackDriverClassOption.query.filter_by(track_id=track_id).order_by(
        TrackDriverClassOption.sort_order.asc(), TrackDriverClassOption.id.asc()
    ).all()
    if not options:
        options = [
            TrackDriverClassOption(track_id=track_id, name=name, sort_order=index)
            for index, name in enumerate(("A", "B", "C"))
        ]
        db.session.add_all(options)
        db.session.commit()
    return options


def _track_class_names(track_id):
    return [option.name for option in _track_class_options(track_id)]


def _current_staff_actor():
    if current_user.account_type == "admin":
        return "admin", current_user.id, current_user.full_name
    return "employee", current_user.id, current_user.full_name


def _scanner_asset_url(stored_value):
    if not stored_value:
        return None
    if stored_value.startswith("uploads/"):
        return url_for("static", filename=stored_value)
    read_key = current_app.config.get("S3_READ_ACCESS_KEY")
    read_secret = current_app.config.get("S3_READ_SECRET_KEY")
    if read_key and read_secret:
        return build_presigned_read_url(
            stored_value,
            bucket=current_app.config["S3_BUCKET"],
            endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
            access_key=read_key,
            secret_key=read_secret,
        )
    return None


@employee_bp.route("/scanners")
@login_required
def scanners():
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    devices = ScannerDevice.query.filter_by(track_id=track_id, status="active").order_by(ScannerDevice.name.asc()).all()
    return render_template("employee/scanners.html", devices=devices)


@employee_bp.post("/scanners/register")
@login_required
def scanner_register():
    guard = require_office_staff()
    if guard:
        return guard
    code = (request.form.get("pairing_code") or "").strip().upper()
    name = (request.form.get("name") or "").strip()
    now = datetime.utcnow()
    pending = ScannerDevice.query.filter(
        ScannerDevice.status == "pending", ScannerDevice.pairing_expires_at >= now
    ).all()
    device = next((item for item in pending if check_password_hash(item.pairing_code_hash or "", code)), None)
    if not device:
        flash("That pairing code is invalid or has expired.", "error")
        return redirect(url_for("employee.scanners"))
    device.track_id = active_track_id()
    device.name = name or f"Scanner {device.id}"
    device.status = "active"
    device.claimed_at = now
    device.pairing_code_hash = None
    device.pairing_expires_at = None
    db.session.commit()
    flash(f"{device.name} is now registered to this track.", "success")
    return redirect(url_for("employee.scanners"))


@employee_bp.post("/scanners/<int:scanner_id>/settings")
@login_required
def scanner_update(scanner_id):
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    device = ScannerDevice.query.filter_by(id=scanner_id, track_id=track_id, status="active").first_or_404()
    role = (request.form.get("role") or "unassigned").strip()
    if role not in {"unassigned", "track_entrance", "track_exit"}:
        role = "unassigned"
    if role != "unassigned":
        ScannerDevice.query.filter(
            ScannerDevice.track_id == track_id,
            ScannerDevice.status == "active",
            ScannerDevice.role == role,
            ScannerDevice.id != device.id,
        ).update({"role": "unassigned"}, synchronize_session=False)
    device.name = (request.form.get("name") or "").strip()[:120] or device.name
    device.role = role
    db.session.commit()
    flash("Scanner settings saved.", "success")
    return redirect(url_for("employee.scanners"))


@employee_bp.post("/scanners/<int:scanner_id>/remove")
@login_required
def scanner_remove(scanner_id):
    guard = require_office_staff()
    if guard:
        return guard
    device = ScannerDevice.query.filter_by(
        id=scanner_id, track_id=active_track_id(), status="active"
    ).with_for_update().first_or_404()
    device.status = "removed"
    # Keep the historical record at this track and free the hardware ID for a new pairing.
    device.device_uuid = f"removed-{secrets.token_hex(24)}"
    device.reader_connected = False
    device.api_token_hash = None
    device.poll_token_hash = None
    device.pairing_code_hash = None
    device.pairing_expires_at = None
    db.session.commit()
    flash(f"{device.name} was removed from this track.", "success")
    return redirect(url_for("employee.scanners", _anchor="registered-scanners"))


@employee_bp.get("/scanners/data")
@login_required
def scanner_data():
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    rows = (
        ScannerObservation.query.join(ScannerDevice)
        .filter(ScannerDevice.track_id == track_id)
        .order_by(ScannerObservation.received_at.desc()).limit(50).all()
    )
    return jsonify(observations=[{
        "id": row.id, "scanner": row.scanner.name, "role": row.scanner.role,
        "epc": row.epc, "result": row.result, "reason": row.reason,
        "car": f"{row.car.car_year} {row.car.make} {row.car.model}" if row.car else None,
        "driver": f"{row.car.owner.first_name} {row.car.owner.last_name}" if row.car else None,
        "observed_at": row.observed_at.isoformat() + "Z",
    } for row in rows])


@employee_bp.route("/live-track")
@login_required
def live_track_legacy():
    guard = require_employee()
    if guard:
        return guard
    return redirect(url_for("employee.events_index"))


@employee_bp.route("/events/<int:event_id>/live-track")
@login_required
def live_track(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    return render_template("employee/live_track.html", event=event, today=date.today())


@employee_bp.route("/cameras")
@login_required
def cameras():
    guard = require_employee()
    if guard:
        return guard
    devices = CameraDevice.query.filter_by(track_id=active_track_id()).order_by(CameraDevice.name.asc()).all()
    return render_template("employee/cameras.html", devices=devices)


@employee_bp.post("/cameras/register")
@login_required
def camera_register():
    guard = require_office_staff()
    if guard:
        return guard
    code = (request.form.get("pairing_code") or "").strip().upper()
    name = (request.form.get("name") or "").strip()[:120]
    pending = CameraDevice.query.filter(
        CameraDevice.status == "pending", CameraDevice.pairing_expires_at >= datetime.utcnow()
    ).all()
    device = next((item for item in pending if check_password_hash(item.pairing_code_hash or "", code)), None)
    if not device:
        flash("That camera pairing code is invalid or has expired.", "error")
        return redirect(url_for("employee.cameras"))
    device.track_id = active_track_id()
    device.name = name or f"Track Camera {device.id}"
    device.status = "active"
    device.claimed_at = datetime.utcnow()
    device.pairing_code_hash = None
    device.pairing_expires_at = None
    db.session.commit()
    flash(f"{device.name} is now registered to this track.", "success")
    return redirect(url_for("employee.cameras"))


@employee_bp.post("/cameras/<int:camera_id>/settings")
@login_required
def camera_update(camera_id):
    guard = require_office_staff()
    if guard:
        return guard
    device = CameraDevice.query.filter_by(id=camera_id, track_id=active_track_id()).first_or_404()
    device.name = (request.form.get("name") or "").strip()[:120] or device.name
    db.session.commit()
    flash("Camera settings saved.", "success")
    return redirect(url_for("employee.cameras"))


@employee_bp.get("/run-history")
@login_required
def run_history_legacy():
    guard = require_employee()
    if guard:
        return guard
    legacy_event_id = request.args.get("event_id", type=int)
    if legacy_event_id:
        event = Event.query.filter_by(id=legacy_event_id, track_id=active_track_id()).first_or_404()
        return redirect(url_for("employee.run_history", event_id=event.id))
    return redirect(url_for("employee.events_index"))


@employee_bp.get("/events/<int:event_id>/run-history")
@login_required
def run_history(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    runs = TrackRun.query.filter_by(
        track_id=active_track_id(), event_id=event.id
    ).order_by(TrackRun.started_at.asc()).all()
    return render_template(
        "employee/run_history.html", event=event, runs=runs, today=date.today(),
    )


@employee_bp.post("/events/<int:event_id>/run-voting")
@login_required
def event_run_voting(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    event.run_voting_enabled = request.form.get("enabled") == "1"
    db.session.commit()
    if request.accept_mimetypes.best == "application/json":
        return {
            "enabled": event.run_voting_enabled,
            "message": f"Run voting {'enabled' if event.run_voting_enabled else 'disabled'}.",
        }
    flash(f"Run voting {'enabled' if event.run_voting_enabled else 'disabled'} for {event.event_name}.", "success")
    return redirect(url_for("employee.event_detail", event_id=event.id, view="general"))


@employee_bp.get("/events/<int:event_id>/live-track/data")
@login_required
def live_track_data(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    expire_stale_track_states(active_track_id())
    states = TrackCarStatus.query.filter_by(
        track_id=active_track_id(), event_id=event.id, is_on_track=True
    ).order_by(TrackCarStatus.changed_at.asc()).all()
    completed_runs = TrackRun.query.filter_by(
        track_id=active_track_id(), event_id=event.id, status="completed"
    ).order_by(TrackRun.ended_at.desc()).limit(12).all()
    return jsonify(count=len(states), cars=[{
        "car_id": state.car_id,
        "car": f"{state.car.car_year} {state.car.make} {state.car.model}",
        "color": state.car.color,
        "driver": f"{state.car.owner.first_name} {state.car.owner.last_name}",
        "driver_initials": f"{state.car.owner.first_name[:1]}{state.car.owner.last_name[:1]}",
        "driver_image": _scanner_asset_url(state.car.owner.profile_image_url),
        "car_image": _scanner_asset_url(state.car.image_url),
        "entered_at": state.changed_at.isoformat() + "Z",
        "scanner": state.last_scanner.name if state.last_scanner else None,
        "eligible": state.is_eligible,
        "eligibility_reason": state.eligibility_reason,
    } for state in states], runs=[{
        "id": run.id,
        "event_id": run.event_id,
        "event_name": run.event.event_name if run.event else "Unassigned run",
        "started_at": run.started_at.isoformat() + "Z",
        "ended_at": run.ended_at.isoformat() + "Z" if run.ended_at else None,
        "participants": [{
            "car_id": participant.car_id,
            "car": f"{participant.car.car_year} {participant.car.make} {participant.car.model}",
            "driver": f"{participant.driver.first_name} {participant.driver.last_name}",
            "driver_initials": f"{participant.driver.first_name[:1]}{participant.driver.last_name[:1]}",
            "driver_image": _scanner_asset_url(participant.driver.profile_image_url),
            "car_image": _scanner_asset_url(participant.car.image_url),
        } for participant in run.participants],
    } for run in completed_runs])


def _track_driver_query(track_id):
    registered_driver_ids = (
        db.session.query(EventRegistration.user_id)
        .join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == track_id)
    )
    classified_driver_ids = db.session.query(TrackDriverClass.user_id).filter(
        TrackDriverClass.track_id == track_id
    )
    return User.query.filter(
        (User.id.in_(registered_driver_ids)) | (User.id.in_(classified_driver_ids)),
        User.deleted_at.is_(None),
    )


def _load_track_driver(track_id, user_id):
    return _track_driver_query(track_id).filter(User.id == user_id).first_or_404()


def _create_track_layout_from_upload(track_id, name, file_storage):
    layout = TrackLayout(track_id=track_id, name=name)
    clean_name = secure_filename(file_storage.filename)
    file_storage.filename = clean_name
    layout.image_path = upload_public_image(
        file_storage,
        bucket=current_app.config["S3_BUCKET"],
        endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
        access_key=current_app.config["S3_ACCESS_KEY"],
        secret_key=current_app.config["S3_SECRET_KEY"],
        key_prefix=f"track_layouts/{track_id}",
    )
    db.session.add(layout)
    db.session.flush()
    return layout


def _apply_event_layout_selection(event, track_id):
    mode = (request.form.get("layout_mode") or "default").strip().lower()
    if mode == "default":
        event.track_layout_id = None
        return None
    if mode == "existing":
        layout_id = request.form.get("track_layout_id", type=int) or 0
        if not layout_id:
            event.track_layout_id = None
            return None
        selected = TrackLayout.query.filter_by(id=layout_id, track_id=track_id).first()
        if not selected:
            return "Selected layout is invalid."
        event.track_layout_id = selected.id
        return None
    if mode == "upload":
        upload = request.files.get("event_layout_upload")
        if not upload or not getattr(upload, "filename", ""):
            return "Please upload a layout image."
        event_name_fallback = (request.form.get("event_name") or "").strip()
        name = (request.form.get("event_layout_name_upload") or "").strip() or event_name_fallback or f"Uploaded Layout {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        layout = _create_track_layout_from_upload(track_id, name, upload)
        event.track_layout_id = layout.id
        return None
    if mode == "draw":
        drawing_data = (request.form.get("event_layout_drawing") or "").strip()
        if not drawing_data.startswith("data:image/png;base64,"):
            return "Please draw a layout before saving."
        try:
            raw = base64.b64decode(drawing_data.split(",", 1)[1])
        except Exception:
            return "Could not process drawn layout image."
        drawing_file = FileStorage(
            stream=BytesIO(raw),
            filename="drawn_layout.png",
            content_type="image/png",
        )
        event_name_fallback = (request.form.get("event_name") or "").strip()
        name = (request.form.get("event_layout_name_draw") or "").strip() or event_name_fallback or f"Drawn Layout {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        layout = _create_track_layout_from_upload(track_id, name, drawing_file)
        event.track_layout_id = layout.id
        return None
    return "Invalid layout selection mode."


def _to_cents(value):
    if value is None:
        return 0
    return int((Decimal(value) * 100).quantize(Decimal("1")))


def _sync_default_spectator_ticket_type(event):
    configurations = (
        ("spectator", "General Admission", event.spectator_price_cents, 10),
        ("vendor", "Vendor Admission", event.vendor_price_cents, 20),
    )
    for category, default_name, price_cents, max_per_order in configurations:
        ticket_type = (
            SpectatorTicketType.query.filter_by(
                event_id=event.id,
                ticket_category=category,
            )
            .order_by(SpectatorTicketType.created_at.asc())
            .first()
        )
        if ticket_type:
            ticket_type.name = ticket_type.name or default_name
            ticket_type.price_cents = max(0, price_cents or 0)
            ticket_type.is_active = True
            ticket_type.max_per_order = ticket_type.max_per_order or max_per_order
            continue
        db.session.add(
            SpectatorTicketType(
                event_id=event.id,
                name=default_name,
                ticket_category=category,
                price_cents=max(0, price_cents or 0),
                is_active=True,
                max_per_order=max_per_order,
            )
        )


@employee_bp.route("/dashboard")
@login_required
def dashboard():
    guard = require_employee()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    upcoming_events = (
        Event.query.filter(
            Event.track_id == active_track_id(),
            Event.event_date >= date.today(),
        )
        .order_by(Event.event_date.asc())
        .all()
    )
    last_event = (
        Event.query.filter(
            Event.track_id == active_track_id(),
            Event.event_date < date.today(),
        )
        .order_by(Event.event_date.desc())
        .first()
    )
    signup_counts_raw = (
        db.session.query(EventRegistration.event_id, func.count(EventRegistration.id))
        .join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == active_track_id())
        .group_by(EventRegistration.event_id)
        .all()
    )
    signup_counts = {event_id: count for event_id, count in signup_counts_raw}
    upcoming_driver_count = sum(signup_counts.get(event.id, 0) for event in upcoming_events)
    last_event_participants = signup_counts.get(last_event.id, 0) if last_event else 0
    last_event_spectator_tickets = 0
    last_event_vendor_tickets = 0
    if last_event:
        spectator_sum = (
            db.session.query(func.coalesce(func.sum(SpectatorTicketOrder.quantity), 0))
            .filter(SpectatorTicketOrder.event_id == last_event.id)
            .filter(SpectatorTicketOrder.ticket_category == "spectator")
            .scalar()
        )
        vendor_sum = (
            db.session.query(func.coalesce(func.sum(SpectatorTicketOrder.quantity), 0))
            .filter(SpectatorTicketOrder.event_id == last_event.id)
            .filter(SpectatorTicketOrder.ticket_category == "vendor")
            .scalar()
        )
        last_event_spectator_tickets = int(spectator_sum or 0)
        last_event_vendor_tickets = int(vendor_sum or 0)
    return render_template(
        "employee/dashboard.html",
        upcoming_events=upcoming_events,
        track=track,
        signup_counts=signup_counts,
        upcoming_driver_count=upcoming_driver_count,
        today=date.today(),
        last_event=last_event,
        last_event_participants=last_event_participants,
        last_event_spectator_tickets=last_event_spectator_tickets,
        last_event_vendor_tickets=last_event_vendor_tickets,
    )


@employee_bp.route("/events")
@login_required
def events_index():
    guard = require_employee()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    refresh_rental_calendar(track.id)
    today = rental_today()
    upcoming_events = (
        Event.query.filter(
            Event.track_id == active_track_id(),
            Event.event_date >= today,
        )
        .order_by(Event.event_date.asc())
        .all()
    )
    past_events = (
        Event.query.filter(
            Event.track_id == active_track_id(),
            Event.event_date < today,
        )
        .order_by(Event.event_date.desc())
        .all()
    )
    signup_counts_raw = (
        db.session.query(EventRegistration.event_id, func.count(EventRegistration.id))
        .join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == active_track_id())
        .group_by(EventRegistration.event_id)
        .all()
    )
    signup_counts = {event_id: count for event_id, count in signup_counts_raw}
    calendar = rental_month_context(request.args.get("month"), today=today)
    calendar_events = Event.query.filter(
        Event.track_id == active_track_id(),
        Event.event_date >= calendar["range_start"],
        Event.event_date <= calendar["range_end"],
    ).order_by(Event.event_date.asc(), Event.event_start_time.asc()).all()
    calendar_slots = PrivateRentalSlot.query.filter(
        PrivateRentalSlot.track_id == active_track_id(),
        PrivateRentalSlot.slot_date >= calendar["range_start"],
        PrivateRentalSlot.slot_date <= calendar["range_end"],
        PrivateRentalSlot.is_active.is_(True),
    ).order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc()).all()
    calendar_items_by_date = {}
    for event in calendar_events:
        calendar_items_by_date.setdefault(event.event_date, []).append({"kind": "event", "event": event})
    bookings_by_slot = active_bookings_by_slot([slot.id for slot in calendar_slots])
    calendar_slots = customer_rental_slots(calendar_slots, bookings_by_slot)
    for slot in calendar_slots:
        if bookings_by_slot.get(slot.id) and bookings_by_slot[slot.id].event_id:
            continue
        calendar_items_by_date.setdefault(slot.slot_date, []).append({
            "kind": "rental", "slot": slot, "booking": bookings_by_slot.get(slot.id)
        })
    can_select = has_office_access()
    overrides = rental_policy_payload(track.id, calendar["month_value"])["overrides"] if can_select else {}
    reopenable_dates = closed_rental_dates(track.id, today) if can_select else []
    return render_template(
        "employee/events_index.html",
        track=track,
        upcoming_events=upcoming_events,
        past_events=past_events,
        signup_counts=signup_counts,
        calendar=calendar,
        calendar_items_by_date=calendar_items_by_date,
        calendar_bulk_select=can_select,
        calendar_closed_dates={day for day, rule in overrides.items() if rule["blocked"]},
        calendar_reopenable_dates=reopenable_dates,
        today=today,
    )


def _calendar_selected_dates(raw):
    values = raw.split(",")
    if not 1 <= len(values) <= MAX_RENTAL_BATCH_DAYS:
        raise ValueError
    dates = [date.fromisoformat(value) for value in values]
    if any(day.isoformat() != value for day, value in zip(dates, values)):
        raise ValueError
    return sorted(set(dates))


@employee_bp.post("/events/calendar-actions")
@login_required
def events_calendar_actions():
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    month = rental_month_context(request.args.get("month"))["month_value"]
    back = url_for("employee.events_index", month=month)
    serializer = URLSafeTimedSerializer(current_app.secret_key, salt="office-calendar-action")
    reviewed = request.form.get("review")
    if reviewed:
        try:
            payload = serializer.loads(reviewed, max_age=900)
        except BadData:
            flash("This review expired. Select the dates again.", "error")
            return redirect(back)
        if payload["track"] != track_id or payload["account"] != current_user.get_id():
            return redirect(back)
        if payload["action"] != "remove":
            flash("That action is no longer available on the Events calendar.", "info")
            return redirect(back)
        selected = set(request.form.getlist("target"))
        targets = {int(key): value for key, value in payload["targets"].items() if key in selected}
        rentals = {int(key): value for key, value in payload.get("rentals", {}).items() if f"rental-{key}" in selected}
        total = len(targets) + len(rentals)
        if not total:
            flash("No items were selected for the action.", "info")
            return redirect(back)
        try:
            event_count, rental_count = clear_reviewed_calendar(track_id, targets, rentals)
        except (IntegrityError, OperationalError) as error:
            db.session.rollback()
            if isinstance(error, OperationalError) and (not error.orig.args or error.orig.args[0] not in (1205, 1213)):
                raise
            flash("The calendar changed before the action could finish. Review your selection again.", "error")
        else:
            cleared = []
            if event_count:
                cleared.append(f"{event_count} {'event' if event_count == 1 else 'events'}")
            if rental_count:
                cleared.append(f"{rental_count} private rental {'opening' if rental_count == 1 else 'openings'}")
            changed = event_count + rental_count
            message = f"Cleared {' and '.join(cleared)}." if cleared else "No selected items were cleared."
            if changed < total:
                message += f" {total - changed} changed after review and were skipped."
            flash(message, "success" if changed else "info")
        return redirect(back)

    try:
        dates = _calendar_selected_dates(request.form.get("dates", ""))
    except ValueError:
        flash(f"Select 1 to {MAX_RENTAL_BATCH_DAYS} dates on the calendar.", "error")
        return redirect(back)
    action = request.form.get("action")
    if action == "create-public":
        if len(dates) != 1 or dates[0] < rental_today():
            flash("Select one upcoming date to create a public event.", "error")
            return redirect(back)
        return redirect(url_for("employee.event_new", date=dates[0].isoformat()))
    if action == "reopen":
        try:
            reopened = reopen_rental_dates(track_id, dates)
        except OperationalError as error:
            db.session.rollback()
            if not error.orig.args or error.orig.args[0] not in (1205, 1213):
                raise
            flash("The calendar is being updated. Try reopening those dates again.", "error")
        else:
            _flash_reopened_dates(reopened)
    elif action == "open":
        today = rental_today()
        upcoming = [day.isoformat() for day in dates if today <= day <= today + timedelta(days=366)]
        if not upcoming:
            flash("Select dates within the next year to add availability.", "error")
        else:
            if len(upcoming) < len(dates):
                flash("Only dates within the next year were added to the wizard.", "info")
            return redirect(url_for("employee.private_rental_schedule", month=month, day=upcoming[0],
                                    dates=",".join(upcoming)))
    elif action == "remove":
        events = review_event_removal(track_id, dates=dates)
        event_ids = {event.id for event, _reason in events}
        rentals = [(slot, reason) for slot, reason, event_id in review_rental_removal(track_id, dates=dates)
                   if event_id not in event_ids]
        rows = [(event.event_date, event.event_name, reason, event.id) for event, reason in events]
        for slot, reason in rentals:
            start = slot.start_time.strftime("%-I:%M %p")
            end = slot.end_time.strftime("%-I:%M %p")
            rows.append((slot.slot_date, f"{slot.name} · {start}–{end}", reason, f"rental-{slot.id}"))
        rows.sort(key=lambda row: row[0])
        targets = {str(event.id): event.event_date.isoformat() for event, reason in events if not reason}
        rental_targets = {str(slot.id): slot.slot_date.isoformat() for slot, reason in rentals if not reason}
        token = serializer.dumps({"track": track_id, "account": current_user.get_id(), "action": action,
                                  "targets": targets, "rentals": rental_targets})
        return render_template("employee/event_calendar_review.html", rows=rows, count=len(targets) + len(rental_targets),
                               token=token, month=month, dates=",".join(day.isoformat() for day in dates))
    return redirect(back)


@employee_bp.route("/private-rentals", methods=["GET", "POST"])
@login_required
def private_rentals():
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    track = Track.query.get_or_404(track_id)
    refresh_rental_calendar(track_id)
    today = rental_today()
    calendar = rental_month_context(request.args.get("month"), today=today)
    try:
        selected_day = date.fromisoformat(request.args.get("day", ""))
        if selected_day.strftime("%Y-%m") != calendar["month_value"]:
            raise ValueError
    except ValueError:
        selected_day = today if today.replace(day=1) == calendar["first"] else calendar["first"]
    policy = rental_policy_payload(track_id, calendar["month_value"])
    form = PrivateRentalSlotForm()
    skipped_dates = {}
    if request.method == "GET":
        form.slot_date.data = selected_day
        form.start_time.data = datetime.strptime(policy["start_time"], "%H:%M").time()
        form.end_time.data = datetime.strptime(policy["end_time"], "%H:%M").time()
        form.price.data = Decimal(policy["price"])
        form.driver_limit.data = policy["driver_limit"]

    if form.validate_on_submit():
        if form.end_time.data <= form.start_time.data:
            flash("Rental end time must be after the start time.", "error")
        else:
            first = form.slot_date.data
            last = form.slot_end_date.data or first
            dates = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
            try:
                created_dates, conflicts = publish_rental_availability(
                    track_id, dates,
                    name=form.name.data.strip(),
                    start_time=form.start_time.data,
                    end_time=form.end_time.data,
                    price_cents=_to_cents(form.price.data),
                    driver_limit=form.driver_limit.data,
                    created_by_employee_id=current_user.id if current_user.account_type == "employee" else None,
                )
            except IntegrityError:
                db.session.rollback()
                flash("The rental calendar changed. Try publishing again.", "error")
            except OperationalError as error:
                db.session.rollback()
                if not error.orig.args or error.orig.args[0] not in (1205, 1213):
                    raise
                flash("The rental calendar is being updated. Try publishing again.", "error")
            else:
                if len(dates) == 1:
                    if conflicts:
                        flash(conflicts[first][1], "error")
                    else:
                        flash("Private rental availability added.", "success")
                else:
                    skipped_dates = {day: conflicts[day][1] for day in dates if day in conflicts}
                    if created_dates:
                        added = len(created_dates)
                        flash(f"Published availability for {added} {'date' if added == 1 else 'dates'}.", "success")
                    else:
                        flash("All dates in this range were skipped.", "error")
                if not conflicts:
                    return redirect(url_for("employee.private_rentals", month=first.strftime("%Y-%m"), day=first.isoformat()))

    slots = (
        PrivateRentalSlot.query.filter(
            PrivateRentalSlot.track_id == track_id,
            PrivateRentalSlot.slot_date >= calendar["range_start"],
            PrivateRentalSlot.slot_date <= calendar["range_end"],
            PrivateRentalSlot.is_active.is_(True),
        )
        .order_by(PrivateRentalSlot.slot_date.asc(), PrivateRentalSlot.start_time.asc())
        .all()
    )
    bookings_by_slot = active_bookings_by_slot([slot.id for slot in slots])
    slots = customer_rental_slots(slots, bookings_by_slot)
    slots_by_date = {}
    for slot in slots:
        slots_by_date.setdefault(slot.slot_date, []).append(slot)
    calendar_events = Event.query.filter(
        Event.track_id == track_id, Event.event_date >= calendar["range_start"],
        Event.event_date <= calendar["range_end"],
    ).order_by(Event.event_date, Event.id).all()
    events_by_date = {}
    for event in calendar_events:
        events_by_date.setdefault(event.event_date, event)
    blocked_days = (date.fromisoformat(value) for value, rule in policy["overrides"].items() if rule["blocked"])
    closed_dates = sorted(day for day in blocked_days if day >= today and day.replace(day=1) == calendar["first"])
    return render_template(
        "employee/private_rentals.html",
        track=track,
        form=form,
        calendar=calendar,
        slots_by_date=slots_by_date,
        bookings_by_slot=bookings_by_slot,
        skipped_dates=skipped_dates,
        rental_policy=policy,
        closed_dates=closed_dates,
        selected_day=selected_day,
        events_by_date=events_by_date,
        today=today,
        last_selectable_day=today + timedelta(days=366),
        panel=request.args.get("panel"),
        money=format_money,
    )


@employee_bp.post("/private-rentals/reopen-dates")
@login_required
def private_rental_reopen_dates():
    guard = require_office_staff()
    if guard:
        return guard
    today = rental_today()
    calendar = rental_month_context(request.args.get("month"), today=today)
    back = url_for("employee.private_rentals", month=calendar["month_value"])
    try:
        dates = _calendar_selected_dates(",".join(request.form.getlist("date")))
        if any(day < today or day.replace(day=1) != calendar["first"] for day in dates):
            raise ValueError
    except ValueError:
        flash("Select closed dates from this month.", "error")
        return redirect(back)
    try:
        count = reopen_rental_dates(active_track_id(), dates)
    except OperationalError as error:
        db.session.rollback()
        if not error.orig.args or error.orig.args[0] not in (1205, 1213):
            raise
        flash("The calendar is being updated. Try reopening those dates again.", "error")
        return redirect(back)
    _flash_reopened_dates(count)
    return redirect(back)


def _flash_reopened_dates(count):
    if count:
        flash(f"Reopened private availability on {count} {'date' if count == 1 else 'dates'}.", "success")
    else:
        flash("None of the selected dates are closed to private rentals.", "info")


@employee_bp.post("/private-rentals/automatic")
@login_required
def private_rental_automatic():
    guard = require_office_staff()
    if guard:
        return guard
    try:
        save_rental_policy(active_track_id(), request.form, enabled=request.form.get("enabled") == "yes")
        flash("Automatic private day availability updated.", "success")
    except RentalInviteError as error:
        flash(str(error), "error")
    return redirect(url_for("employee.private_rentals", month=request.args.get("month"), day=request.args.get("day")))


@employee_bp.route("/private-rentals/schedule", methods=["GET", "POST"])
@login_required
def private_rental_schedule():
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    today = rental_today()
    month = rental_month_context(request.args.get("month"), today=today)["month_value"]
    try:
        selected = rental_date(request.args.get("day")).isoformat()
    except RentalInviteError:
        selected = today.isoformat()
    policy = rental_policy_payload(track_id, month)
    mode = "rolling" if request.args.get("mode") == "rolling" else "dates"
    draft = None
    try:
        picked_dates = _calendar_selected_dates(request.args.get("dates", ""))
    except ValueError:
        picked_dates = []
    picked_dates = [day.isoformat() for day in picked_dates if today <= day <= today + timedelta(days=366)]
    result = None
    error = None
    closed_dates = []
    if request.method == "POST":
        intent = request.form.get("intent")
        try:
            draft = json.loads(request.form.get("schedule", ""))
            if intent != "edit":
                result = save_rental_schedule(
                    track_id, draft, created_by_employee_id=current_user.id if current_user.account_type == "employee" else None,
                    approved_closed_dates=request.form.getlist("approved_date") if intent == "reopen" else (),
                )
        except json.JSONDecodeError:
            error = "Enter your private-day schedule."
        except RentalScheduleApprovalRequired as approval:
            closed_dates = [date.fromisoformat(value) for value in approval.closed_dates]
        except RentalInviteError as invalid:
            error = str(invalid)
        except (IntegrityError, OperationalError) as conflict:
            db.session.rollback()
            if isinstance(conflict, OperationalError) and (not conflict.orig.args or conflict.orig.args[0] not in (1205, 1213)):
                raise
            error = "The calendar changed. Try saving again."
        else:
            if intent != "edit":
                if result is None:
                    flash("Automatic private day availability updated.", "success")
                    return redirect(url_for("employee.private_rentals", month=month, day=selected))
                if not result["skipped"]:
                    count = result["added"]
                    flash(f"Added {count} {'opening' if count == 1 else 'openings'}.", "success")
                    if result["reopened"]:
                        _flash_reopened_dates(result["reopened"])
                    return redirect(url_for("employee.private_rentals", month=result["first_date"][:7], day=result["first_date"]))
    return render_template(
        "employee/private_rental_schedule.html", month=month, selected=selected, policy=policy, mode=mode,
        today=today, last_day=today + timedelta(days=366), draft=draft, result=result, error=error, picked_dates=picked_dates,
        closed_dates=closed_dates,
    )


@employee_bp.post("/private-rentals/override")
@login_required
def private_rental_override():
    guard = require_office_staff()
    if guard:
        return guard
    raw_date = request.form.get("date")
    action = request.form.get("action")
    panel = None
    try:
        day = rental_date(raw_date, max_days=None) if action == "reopen" else rental_date(raw_date)
        if action == "reopen":
            reopen_rental_dates(active_track_id(), [day])
        else:
            save_rental_override(active_track_id(), day, action, request.form)
        flash("Private day availability updated.", "success")
    except RentalInviteError as error:
        flash(str(error), "error")
        if action == "custom":
            panel = "edit"
    return redirect(url_for("employee.private_rentals", month=request.args.get("month"), day=raw_date,
                            panel=panel))


@employee_bp.route("/private-rentals/bookings/<int:booking_id>/manage", methods=["GET", "POST"])
@login_required
def private_rental_manage_booking(booking_id):
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    try:
        booking = office_rental_booking(track_id, booking_id)
    except RentalInviteError as error:
        return str(error), error.status
    if request.method == "POST":
        try:
            if request.form.get("action") == "move":
                booking, previous, recipients = reschedule_private_day(
                    track_id, booking_id, rental_date(request.form.get("date")), current_user.full_name,
                )
                notify_private_day_move(booking, previous, recipients)
                flash("Private day date saved.", "success")
            elif request.form.get("action") == "refund" and request.form.get("confirm") == "yes":
                refund = refund_private_day(track_id, booking_id, current_user.full_name)
                tone = {"succeeded": "success", "failed": "error", "unverified": "error"}.get(refund.status, "info")
                flash(f"Refund status: {refund.status.capitalize()}.", tone)
            else:
                flash("Confirm the requested change.", "error")
        except RentalInviteError as error:
            flash(str(error), "error")
        return redirect(url_for("employee.private_rental_manage_booking", booking_id=booking_id))
    return render_template(
        "employee/private_rental_booking.html", booking=booking, refund=booking.refund,
        can_refund=can_refund_rental(booking), today=date.today(), money=format_money,
    )


@employee_bp.route("/private-rentals/<int:slot_id>/remove", methods=["POST"])
@login_required
def private_rental_slot_remove(slot_id):
    guard = require_office_staff()
    if guard:
        return guard
    lock_rental_track(active_track_id())
    slot = PrivateRentalSlot.query.filter_by(
        id=slot_id,
        track_id=active_track_id(),
    ).with_for_update().first_or_404()
    active_booking = active_bookings_by_slot([slot.id], for_update=True).get(slot.id)
    if active_booking:
        flash("Booked or held rental slots cannot be removed.", "error")
    elif slot.automatic:
        try:
            save_rental_override(slot.track_id, slot.slot_date, "block", {})
            flash("This date was blocked from private rentals.", "success")
        except RentalInviteError as error:
            flash(str(error), "error")
    else:
        slot.is_active = False
        db.session.commit()
        flash("Private rental slot removed from the calendar.", "success")
    return redirect(
        url_for("employee.private_rentals", month=slot.slot_date.strftime("%Y-%m"), day=slot.slot_date.isoformat())
    )


@employee_bp.route("/inspections")
@login_required
def inspections_hub():
    guard = require_employee()
    if guard:
        return guard

    track_id = active_track_id()
    track = Track.query.get_or_404(track_id)
    active_rule_count = InspectionRule.query.filter_by(
        track_id=track_id,
        active=True,
    ).count()
    events = (
        Event.query.filter(
            Event.track_id == track_id,
            Event.event_date >= date.today(),
        )
        .order_by(Event.event_date.asc(), Event.id.asc())
        .all()
    )

    selected_event = None
    selected_event_id = request.args.get("event_id", type=int)
    if selected_event_id:
        selected_event = Event.query.filter_by(
            id=selected_event_id,
            track_id=track_id,
        ).first_or_404()
        if selected_event.event_date < date.today():
            flash("Past events are not available in the inspection workspace.", "error")
            return redirect(url_for("employee.inspections_hub"))
    elif events:
        selected_event = events[0]

    scanner_active = request.args.get("scanner") == "1"
    raw_lookup = request.args.get("lookup")
    if raw_lookup is None:
        # Keep old links/bookmarks working while the page moves to one lookup field.
        raw_lookup = request.args.get("scan_code") or request.args.get("q")
    query = (raw_lookup or "").strip()
    scan_code = normalize_ticket_code(query)
    code_lookup = query.lower().startswith(("http://", "https://")) or scan_code.startswith(
        ("DRV-", "CAR-", "DRT-")
    )
    work_items = []
    counts = {
        "total": 0,
        "pending": 0,
        "needs_work": 0,
        "passed": 0,
    }

    if selected_event and query:
        scanned_registration = (
            EventRegistration.query.join(User, User.id == EventRegistration.user_id)
            .join(Car, Car.id == EventRegistration.car_id)
            .filter(
                EventRegistration.event_id == selected_event.id,
                or_(
                    EventRegistration.checkin_code == scan_code,
                    User.static_qr_code == scan_code,
                    Car.static_qr_code == scan_code,
                ),
            )
            .first()
        )
        if scanned_registration:
            from .waiver_routes import get_required_waiver_status

            waiver_state, _ = get_required_waiver_status(
                selected_event.track_id,
                scanned_registration.user_id,
                selected_event.id,
            )
            if waiver_state not in {"signed", "not_required"}:
                flash("This driver's waiver must be completed before inspection.", "error")
            elif scanned_registration.checked_in_at and not active_rule_count:
                flash("Inspection setup is required before this vehicle can be inspected.", "error")
            elif scanned_registration.checked_in_at:
                return redirect(
                    url_for(
                        "employee.inspect_registration",
                        event_id=selected_event.id,
                        registration_id=scanned_registration.id,
                        return_to="hub",
                        **({"scanner": 1} if scanner_active else {}),
                    )
                )
            query = f"{scanned_registration.user.first_name} {scanned_registration.user.last_name}".strip()
        elif code_lookup:
            flash("That QR code does not match a driver registered for this event.", "error")

    if selected_event:
        registrations = (
            EventRegistration.query.filter_by(event_id=selected_event.id)
            .order_by(EventRegistration.created_at.asc())
            .all()
        )
        inspections = {
            inspection.event_registration_id: inspection
            for inspection in Inspection.query.join(
                EventRegistration,
                EventRegistration.id == Inspection.event_registration_id,
            )
            .filter(EventRegistration.event_id == selected_event.id)
            .all()
        }

        from .waiver_routes import get_required_waiver_status

        for registration in registrations:
            inspection = inspections.get(registration.id)
            waiver_state, _ = get_required_waiver_status(
                selected_event.track_id,
                registration.user_id,
                selected_event.id,
            )
            work_items.append(
                {
                    "registration": registration,
                    "inspection": inspection,
                    "waiver_state": waiver_state,
                    "waiver_ok": waiver_state in {"signed", "not_required"},
                }
            )

        counts["total"] = len(work_items)
        counts["pending"] = sum(1 for item in work_items if item["inspection"] is None)
        counts["needs_work"] = sum(
            1
            for item in work_items
            if item["inspection"] is not None and not item["inspection"].passed
        )
        counts["passed"] = sum(
            1
            for item in work_items
            if item["inspection"] is not None and item["inspection"].passed
        )
        if query:
            needle = query.casefold()
            work_items = [
                item
                for item in work_items
                if needle
                in " ".join(
                    [
                        item["registration"].user.first_name or "",
                        item["registration"].user.last_name or "",
                        item["registration"].user.username or "",
                        item["registration"].user.email or "",
                        item["registration"].user.static_qr_code or "",
                        item["registration"].checkin_code or "",
                        item["registration"].car.static_qr_code or "",
                        str(item["registration"].car.car_year or ""),
                        item["registration"].car.make or "",
                        item["registration"].car.model or "",
                    ]
                ).casefold()
            ]

        def inspection_priority(item):
            registration = item["registration"]
            inspection = item["inspection"]
            is_complete = bool(inspection and inspection.passed)
            if registration.checked_in_at and not is_complete:
                queue_rank = 0
            elif not is_complete:
                queue_rank = 1
            else:
                queue_rank = 2
            return (
                queue_rank,
                registration.user.last_name.casefold(),
                registration.user.first_name.casefold(),
            )

        work_items.sort(key=inspection_priority)

    return render_template(
        "employee/inspections_hub.html",
        track=track,
        events=events,
        selected_event=selected_event,
        work_items=work_items,
        counts=counts,
        query=query,
        scan_code=scan_code,
        code_lookup=code_lookup,
        scanner_active=scanner_active,
        today=date.today(),
        active_rule_count=active_rule_count,
    )


@employee_bp.route("/track-profile", methods=["GET"])
@login_required
def track_profile():
    guard = require_office_staff()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    form = TrackProfileForm(obj=track)
    layouts = TrackLayout.query.filter_by(track_id=track.id).order_by(TrackLayout.name.asc()).all()
    return render_template("employee/track_profile.html", track=track, form=form, layouts=layouts)


@employee_bp.post("/track-profile/logo")
@login_required
def update_track_logo():
    guard = require_office_staff()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    profile = url_for("employee.track_profile")
    if request.form.get("action") == "remove":
        track.logo_image_path = None
        message = "Track logo removed."
    else:
        try:
            track.logo_image_path = store_track_logo(track.id, request.files.get("logo"))
        except (InvalidTrackLogo, TrackLogoStorageError) as error:
            flash(str(error), "error")
            return redirect(profile)
        message = "Track logo saved."
    db.session.commit()
    flash(message, "success")
    return redirect(profile)


@employee_bp.route("/tickets/verify", methods=["GET", "POST"])
@login_required
def ticket_verification():
    guard = require_employee()
    if guard:
        return guard
    scanner_active = (
        request.form.get("scanner_active") == "1"
        if request.method == "POST"
        else request.args.get("scanner") == "1"
    )
    raw_lookup = request.form.get("code") if request.method == "POST" else request.args.get("code")
    lookup = (raw_lookup or "").strip()
    code = normalize_ticket_code(lookup)
    item = None
    driver_registration = None
    driver_order = None
    lookup_results = []
    verification_state = None

    def spectator_ticket_state(ticket_item):
        if not payment_is_confirmed(
            ticket_item.order.payment_status,
            ticket_item.order.payment_method,
            ticket_item.order.total_cents,
            ticket_item.order.provider_transaction_id,
        ):
            return "unpaid"
        return "used" if ticket_item.checked_in_at else "valid"

    def driver_ticket_state(registration, order):
        if confirmed_private_rental(registration.event):
            return "used" if registration.checked_in_at else "valid"
        if not order or not payment_is_confirmed(
            order.payment_status,
            order.payment_method,
            order.amount_cents,
            order.provider_transaction_id,
        ):
            return "unpaid"
        return "used" if registration.checked_in_at else "valid"

    if code:
        item = (
            SpectatorOrderItem.query.join(Event, Event.id == SpectatorOrderItem.event_id)
            .filter(
                SpectatorOrderItem.qr_code == code,
                Event.track_id == active_track_id(),
            )
            .first()
        )
        if not item:
            driver_registration = (
                EventRegistration.query.join(
                    Event,
                    Event.id == EventRegistration.event_id,
                )
                .filter(
                    EventRegistration.checkin_code == code,
                    Event.track_id == active_track_id(),
                )
                .first()
            )
            if driver_registration:
                driver_order = (
                    DriverTicketOrder.query.filter_by(
                        event_id=driver_registration.event_id,
                        user_id=driver_registration.user_id,
                    )
                    .order_by(DriverTicketOrder.created_at.desc())
                    .first()
                )
        if item:
            verification_state = spectator_ticket_state(item)
        elif driver_registration:
            verification_state = driver_ticket_state(driver_registration, driver_order)
        else:
            is_ticket_code = lookup.lower().startswith(("http://", "https://")) or code.startswith(
                ("TKT-", "DRT-")
            )
            if is_ticket_code:
                verification_state = "invalid"
            else:
                terms = [term for term in lookup.split() if term][:5]
                driver_query = (
                    EventRegistration.query.join(User, User.id == EventRegistration.user_id)
                    .join(Event, Event.id == EventRegistration.event_id)
                    .filter(Event.track_id == active_track_id())
                )
                spectator_query = (
                    SpectatorOrderItem.query.join(
                        SpectatorOrder,
                        SpectatorOrder.id == SpectatorOrderItem.order_id,
                    )
                    .join(Event, Event.id == SpectatorOrderItem.event_id)
                    .outerjoin(User, User.id == SpectatorOrder.user_id)
                    .outerjoin(VendorAccount, VendorAccount.id == SpectatorOrder.vendor_id)
                    .filter(
                        Event.track_id == active_track_id(),
                        SpectatorOrderItem.qr_code.isnot(None),
                    )
                )
                for term in terms:
                    like = f"%{term}%"
                    driver_query = driver_query.filter(
                        or_(
                            User.first_name.ilike(like),
                            User.last_name.ilike(like),
                            User.username.ilike(like),
                        )
                    )
                    spectator_query = spectator_query.filter(
                        or_(
                            SpectatorOrder.guest_full_name.ilike(like),
                            SpectatorOrder.vendor_business_name.ilike(like),
                            User.first_name.ilike(like),
                            User.last_name.ilike(like),
                            User.username.ilike(like),
                            VendorAccount.full_name.ilike(like),
                            VendorAccount.business_name.ilike(like),
                        )
                    )

                for registration in driver_query.limit(25).all():
                    order = (
                        DriverTicketOrder.query.filter_by(
                            event_id=registration.event_id,
                            user_id=registration.user_id,
                        )
                        .order_by(DriverTicketOrder.created_at.desc())
                        .first()
                    )
                    lookup_results.append(
                        {
                            "code": registration.checkin_code,
                            "event": registration.event,
                            "name": f"{registration.user.first_name} {registration.user.last_name}".strip(),
                            "ticket_label": "Driver admission",
                            "state": driver_ticket_state(registration, order),
                        }
                    )

                for ticket_item in spectator_query.limit(25).all():
                    order = ticket_item.order
                    if ticket_item.ticket_category == "vendor":
                        result_name = (
                            order.vendor.business_name
                            if order.vendor else (order.vendor_business_name or order.guest_full_name or "Vendor")
                        )
                        category_label = "Vendor"
                    else:
                        result_name = order.guest_full_name or (
                            f"{order.buyer.first_name} {order.buyer.last_name}".strip()
                            if order.buyer else "Guest"
                        )
                        category_label = "Spectator"
                    lookup_results.append(
                        {
                            "code": ticket_item.qr_code,
                            "event": ticket_item.event,
                            "name": result_name,
                            "ticket_label": f"{category_label} · {ticket_item.ticket_type_name}",
                            "state": spectator_ticket_state(ticket_item),
                        }
                    )

                today = date.today()
                lookup_results.sort(
                    key=lambda result: (
                        0 if result["event"].event_date == today else (
                            1 if result["event"].event_date > today else 2
                        ),
                        abs((result["event"].event_date - today).days),
                        result["name"].casefold(),
                    )
                )
                lookup_results = lookup_results[:30]
                verification_state = "matches" if lookup_results else "no_matches"
    return render_template(
        "employee/ticket_verification.html",
        lookup=lookup,
        code=code,
        item=item,
        driver_registration=driver_registration,
        driver_order=driver_order,
        lookup_results=lookup_results,
        verification_state=verification_state,
        scanner_active=scanner_active,
    )


@employee_bp.route("/vendors")
@login_required
def vendors():
    guard = require_employee()
    if guard:
        return guard
    return redirect(url_for("employee.ticket_verification"))


@employee_bp.route("/vendor-directory")
@login_required
def vendor_directory():
    guard = require_employee()
    if guard:
        return guard
    query_text = (request.args.get("q") or "").strip()
    return redirect(
        url_for("employee.drivers", view="vendors", **({"q": query_text} if query_text else {}))
    )


@employee_bp.route("/orders")
@login_required
def orders():
    guard = require_employee()
    if guard:
        return guard
    scoped_rows = load_order_rows(track_id=active_track_id())
    if not has_office_access():
        scoped_rows = [row for row in scoped_rows if row["kind"] != "rental"]
        for row in scoped_rows:
            if "vendor" in row.get("ticket_categories", set()):
                row["buyer_name"] = row.get("vendor_business_name") or "Vendor"
                row["buyer_email"] = ""
    search = (request.args.get("q") or "").strip()
    payment_status = (request.args.get("status") or "").strip().lower()
    kind = (request.args.get("kind") or "").strip().lower()
    provider = (request.args.get("provider") or "").strip().lower()
    rows = filter_order_rows(
        scoped_rows,
        search=search,
        payment_status=payment_status,
        kind=kind,
        provider=provider,
    )
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 50
    total_pages = max(1, (len(rows) + per_page - 1) // per_page)
    page = min(page, total_pages)
    page_rows = rows[(page - 1) * per_page : page * per_page]
    return render_template(
        "shared/orders.html",
        title="Track Orders",
        subtitle="Driver tickets, event tickets, and private rentals for your track.",
        rows=page_rows,
        summary=summarize_orders(rows),
        providers=sorted({row["provider"] for row in scoped_rows}),
        tracks=[],
        selected_track_id=None,
        search=search,
        selected_status=payment_status,
        selected_kind=kind,
        selected_provider=provider,
        page=page,
        total_pages=total_pages,
        list_endpoint="employee.orders",
        detail_endpoint="employee.order_detail",
        show_track=False,
        money=format_money,
    )


@employee_bp.route("/orders/<kind>/<int:order_id>")
@login_required
def order_detail(kind, order_id):
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    if kind == "spectator":
        order = (
            SpectatorOrder.query.join(
                SpectatorOrderItem,
                SpectatorOrderItem.order_id == SpectatorOrder.id,
            )
            .join(Event, Event.id == SpectatorOrderItem.event_id)
            .filter(SpectatorOrder.id == order_id, Event.track_id == track_id)
            .distinct()
            .first_or_404()
        )
        if ensure_order_ticket_codes(order):
            db.session.commit()
        items = [item for item in order.items if item.event.track_id == track_id]
        track = items[0].event.track
        registration = None
    elif kind == "driver":
        order = (
            DriverTicketOrder.query.join(Event, Event.id == DriverTicketOrder.event_id)
            .filter(DriverTicketOrder.id == order_id, Event.track_id == track_id)
            .first_or_404()
        )
        track = order.event.track
        registration = EventRegistration.query.filter_by(
            event_id=order.event_id,
            user_id=order.user_id,
        ).first()
    elif kind == "rental":
        guard = require_office_staff()
        if guard:
            return guard
        order = (
            PrivateRentalBooking.query.join(
                PrivateRentalSlot,
                PrivateRentalSlot.id == PrivateRentalBooking.slot_id,
            )
            .filter(
                PrivateRentalBooking.id == order_id,
                PrivateRentalSlot.track_id == track_id,
            )
            .first_or_404()
        )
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
        back_endpoint="employee.orders",
        resend_endpoint="employee.resend_order_email",
        resolve_endpoint="employee.resolve_driver_order",
        rental_manage_url=url_for("employee.private_rental_manage_booking", booking_id=order.id) if kind == "rental" else None,
    )


@employee_bp.route("/orders/driver/<int:order_id>/resolve", methods=["POST"])
@login_required
def resolve_driver_order(order_id):
    guard = require_employee()
    if guard:
        return guard
    order = (
        DriverTicketOrder.query.join(Event, Event.id == DriverTicketOrder.event_id)
        .filter(DriverTicketOrder.id == order_id, Event.track_id == active_track_id())
        .first_or_404()
    )
    if effective_payment_status(order) == "paid":
        flash("This driver order is already fulfilled.", "success")
        return redirect(url_for("employee.order_detail", kind="driver", order_id=order.id))
    if not order.provider_transaction_id or not order.paid_at:
        flash("This order cannot be resolved because no completed provider payment is recorded.", "error")
        return redirect(url_for("employee.order_detail", kind="driver", order_id=order.id))

    Event.query.filter_by(id=order.event_id).with_for_update().one()
    registration = EventRegistration.query.filter_by(
        event_id=order.event_id, user_id=order.user_id
    ).first()
    if not registration and not driver_order_fits_capacity(order):
        flash("The order cannot be fulfilled because driver capacity is currently full.", "error")
        return redirect(url_for("employee.order_detail", kind="driver", order_id=order.id))

    order.payment_status = "pending"
    order.status = "pending"
    order.failure_reason = None
    from .user_routes import _finalize_driver_ticket_order
    _finalize_driver_ticket_order(order, transaction_id=order.provider_transaction_id)
    flash("Payment confirmed and the driver registration was restored.", "success")
    return redirect(url_for("employee.order_detail", kind="driver", order_id=order.id))


@employee_bp.route("/orders/<kind>/<int:order_id>/resend-email", methods=["POST"])
@login_required
def resend_order_email(kind, order_id):
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    if kind == "spectator":
        order = (
            SpectatorOrder.query.join(
                SpectatorOrderItem,
                SpectatorOrderItem.order_id == SpectatorOrder.id,
            )
            .join(Event, Event.id == SpectatorOrderItem.event_id)
            .filter(SpectatorOrder.id == order_id, Event.track_id == track_id)
            .distinct()
            .first_or_404()
        )
        if ensure_order_ticket_codes(order):
            db.session.commit()
        recipient = order.guest_email
        send_fn = send_spectator_order_receipt
        success_message = f"Tickets were resent to {recipient}."
    elif kind == "driver":
        order = (
            DriverTicketOrder.query.join(Event, Event.id == DriverTicketOrder.event_id)
            .filter(DriverTicketOrder.id == order_id, Event.track_id == track_id)
            .first_or_404()
        )
        recipient = order.buyer.email
        send_fn = send_driver_purchase_receipt
        success_message = f"Driver confirmation was resent to {recipient}."
    elif kind == "rental":
        guard = require_office_staff()
        if guard:
            return guard
        order = (
            PrivateRentalBooking.query.join(
                PrivateRentalSlot,
                PrivateRentalSlot.id == PrivateRentalBooking.slot_id,
            )
            .filter(
                PrivateRentalBooking.id == order_id,
                PrivateRentalSlot.track_id == track_id,
            )
            .first_or_404()
        )
        recipient = order.buyer.email
        send_fn = send_private_rental_confirmation
        success_message = f"Private rental confirmation was resent to {recipient}."
    else:
        return "Unknown order type", 404

    if effective_payment_status(order) != "paid":
        flash("This email cannot be resent until payment is confirmed.", "error")
        return redirect(url_for("employee.order_detail", kind=kind, order_id=order_id))
    try:
        sent = send_fn(order)
    except Exception:
        current_app.logger.exception("Could not resend %s order email for order %s", kind, order_id)
        sent = False
    if not sent:
        flash("The email could not be sent. Check the SMTP settings and try again.", "error")
    else:
        flash(success_message, "success")
    return redirect(url_for("employee.order_detail", kind=kind, order_id=order_id))


@employee_bp.route("/settings/coupons", methods=["GET", "POST"])
@login_required
def coupons():
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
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
            return redirect(url_for("employee.coupons"))
    return render_template(
        "shared/coupons.html", dashboard=coupon_dashboard(track_id), submitted=submitted,
        settings_url=url_for("employee.settings"), revoke_endpoint="employee.coupon_revoke",
        enterprise=track_id is None,
    )


@employee_bp.post("/settings/coupons/<int:coupon_id>/revoke")
@login_required
def coupon_revoke(coupon_id):
    guard = require_office_staff()
    if guard:
        return guard
    revoke_coupon(active_track_id(), coupon_id)
    flash("Coupon revoked.", "success")
    return redirect(url_for("employee.coupons"))


@employee_bp.route("/settings", methods=["GET"])
@login_required
def settings():
    guard = require_employee()
    if guard:
        return guard
    can_manage_settings = has_office_access()
    settings_section = (request.args.get("section") or "").strip().lower()
    if not can_manage_settings or settings_section not in {"classes", "email", "payments"}:
        settings_section = ""
    track = Track.query.get_or_404(active_track_id())
    templates = {}
    payment_methods = {}
    if settings_section == "email":
        templates = {
            item.template_key: item
            for item in TrackEmailTemplate.query.filter_by(track_id=track.id).all()
        }
    if settings_section == "payments":
        payment_methods = {
            item.provider: item
            for item in TrackPaymentMethod.query.filter_by(track_id=track.id).all()
        }
    return render_template(
        "employee/settings.html",
        track=track,
        templates=templates,
        template_definitions=EMAIL_TEMPLATE_DEFINITIONS,
        payment_methods=payment_methods,
        payment_provider_choices=PAYMENT_PROVIDER_CHOICES,
        payment_provider_docs=PAYMENT_PROVIDER_DOCS,
        paypal_webhook_url=payment_webhook_url("paypal"),
        can_manage_settings=can_manage_settings,
        settings_section=settings_section,
        class_options=_track_class_options(track.id) if can_manage_settings else [],
    )


@employee_bp.route("/settings/payments", methods=["POST"])
@login_required
def payment_methods_update():
    guard = require_office_staff()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    selected = {
        provider
        for provider in PAYMENT_PROVIDER_CHOICES
        if request.form.get(f"provider_enabled_{provider}") == "1"
    }
    if not selected:
        flash("Select at least one payment method.", "error")
        return redirect(url_for("employee.settings", section="payments"))

    for provider in PAYMENT_PROVIDER_CHOICES:
        method = TrackPaymentMethod.query.filter_by(track_id=track.id, provider=provider).first()
        if not method:
            method = TrackPaymentMethod(track_id=track.id, provider=provider)
            db.session.add(method)
        method.is_enabled = provider in selected
        requested_mode = (request.form.get(f"provider_mode_{provider}") or "live").strip().lower()
        method.mode = requested_mode if requested_mode in {"live", "test"} else "live"
        for field in ("public_key", "secret_key", "webhook_secret", "merchant_id", "extra_config"):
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
    if track.spectator_payment_provider not in selected:
        track.spectator_payment_provider = sorted(selected)[0]
    stripe_method = TrackPaymentMethod.query.filter_by(track_id=track.id, provider="stripe").first()
    if stripe_method and stripe_method.secret_key:
        track.stripe_secret_key = stripe_method.secret_key
    if stripe_method and stripe_method.webhook_secret:
        track.stripe_webhook_secret = stripe_method.webhook_secret
    if request.form.get("stripe_clear_secret_key") == "1":
        track.stripe_secret_key = None
    if request.form.get("stripe_clear_webhook_secret") == "1":
        track.stripe_webhook_secret = None
    db.session.commit()
    flash("Payment settings updated.", "success")
    return redirect(url_for("employee.settings", section="payments"))


@employee_bp.route("/settings/email-templates/<template_key>", methods=["GET", "POST"])
@login_required
def email_template_edit(template_key):
    guard = require_office_staff()
    if guard:
        return guard
    if template_key not in EMAIL_TEMPLATE_DEFINITIONS:
        flash("Unknown email template.", "error")
        return redirect(url_for("employee.settings", section="email"))
    track = Track.query.get_or_404(active_track_id())
    definition = EMAIL_TEMPLATE_DEFINITIONS[template_key]
    template = TrackEmailTemplate.query.filter_by(track_id=track.id, template_key=template_key).first()
    form = TrackEmailTemplateForm(obj=template)
    if request.method == "GET" and not template:
        form.subject.data = definition["subject"]
        form.body.data = definition["body"]
        form.ticket_design.data = "pit_pass"
        form.is_enabled.data = True
    if form.validate_on_submit():
        if not template:
            template = TrackEmailTemplate(track_id=track.id, template_key=template_key)
            db.session.add(template)
        template.subject = form.subject.data.strip()
        template.body = form.body.data.strip()
        template.ticket_design = form.ticket_design.data
        template.is_enabled = bool(form.is_enabled.data)
        db.session.commit()
        flash("Email template saved.", "success")
        return redirect(url_for("employee.settings", section="email"))
    return render_template(
        "employee/email_template_form.html",
        track=track,
        form=form,
        template=template,
        template_key=template_key,
        definition=definition,
    )


@employee_bp.route("/staff-accounts", methods=["GET"])
@login_required
def staff_accounts():
    guard = require_employee()
    if guard:
        return guard
    can_manage_staff = has_office_access()
    form = EmployeeCreateForm() if can_manage_staff else None
    staff = Employee.query.filter_by(track_id=active_track_id(), deleted_at=None).order_by(Employee.created_at.desc()).all()
    if current_user.account_type == "admin" or can_manage_staff:
        resettable_employee_ids = {member.id for member in staff}
    else:
        resettable_employee_ids = {
            member.id
            for member in staff
            if member.role == "track_staff" and member.id != current_user.id
        }
    return render_template(
        "employee/staff_accounts.html",
        form=form,
        staff=staff,
        staff_role_labels=STAFF_ROLE_LABELS,
        can_manage_staff=can_manage_staff,
        resettable_employee_ids=resettable_employee_ids,
    )


@employee_bp.route("/track", methods=["POST"])
@login_required
def update_track():
    guard = require_office_staff()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    form = TrackProfileForm()
    if form.validate_on_submit():
        track.name = form.name.data.strip()
        track.city = form.city.data.strip()
        track.state = form.state.data.strip()
        upload = form.layout_image.data
        if upload:
            clean_name = secure_filename(upload.filename)
            upload.filename = clean_name
            track.layout_image_path = upload_public_image(
                upload,
                bucket=current_app.config["S3_BUCKET"],
                endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
                access_key=current_app.config["S3_ACCESS_KEY"],
                secret_key=current_app.config["S3_SECRET_KEY"],
                key_prefix=f"tracks/{track.id}",
            )
        db.session.commit()
        flash("Track profile updated.", "success")
    else:
        flash("Could not update track profile. Check form fields.", "error")
    return redirect(url_for("employee.dashboard"))


@employee_bp.route("/track-layouts/new", methods=["POST"])
@login_required
def track_layout_new():
    guard = require_office_staff()
    if guard:
        return guard
    track = Track.query.get_or_404(active_track_id())
    name = (request.form.get("name") or "").strip()
    mode = (request.form.get("layout_mode") or "upload").strip().lower()
    upload = request.files.get("image")
    drawing_data = (request.form.get("layout_drawing") or "").strip()
    if not name:
        flash("Layout name is required.", "error")
        return redirect(url_for("employee.track_profile"))
    existing = TrackLayout.query.filter_by(track_id=track.id, name=name).first()
    if existing:
        flash("A layout with that name already exists.", "error")
        return redirect(url_for("employee.track_profile"))
    layout = TrackLayout(track_id=track.id, name=name)
    if mode == "draw":
        if not drawing_data.startswith("data:image/png;base64,"):
            flash("Please draw a layout before saving.", "error")
            return redirect(url_for("employee.track_profile"))
        try:
            raw = base64.b64decode(drawing_data.split(",", 1)[1])
        except Exception:
            flash("Could not process drawn layout image.", "error")
            return redirect(url_for("employee.track_profile"))
        draw_file = FileStorage(
            stream=BytesIO(raw),
            filename="drawn_layout.png",
            content_type="image/png",
        )
        clean_name = secure_filename(draw_file.filename)
        draw_file.filename = clean_name
        layout.image_path = upload_public_image(
            draw_file,
            bucket=current_app.config["S3_BUCKET"],
            endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
            access_key=current_app.config["S3_ACCESS_KEY"],
            secret_key=current_app.config["S3_SECRET_KEY"],
            key_prefix=f"track_layouts/{track.id}",
        )
    elif mode == "default":
        if not track.layout_image_path:
            flash("No default track layout image available to copy.", "error")
            return redirect(url_for("employee.track_profile"))
        layout.image_path = track.layout_image_path
    else:
        if not upload or not getattr(upload, "filename", ""):
            flash("Please upload a layout image.", "error")
            return redirect(url_for("employee.track_profile"))
        clean_name = secure_filename(upload.filename)
        upload.filename = clean_name
        layout.image_path = upload_public_image(
            upload,
            bucket=current_app.config["S3_BUCKET"],
            endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
            access_key=current_app.config["S3_ACCESS_KEY"],
            secret_key=current_app.config["S3_SECRET_KEY"],
            key_prefix=f"track_layouts/{track.id}",
        )
    db.session.add(layout)
    db.session.commit()
    flash("Track layout created.", "success")
    return redirect(url_for("employee.track_profile"))


@employee_bp.route("/track-layouts/<int:layout_id>/delete", methods=["POST"])
@login_required
def track_layout_delete(layout_id):
    guard = require_office_staff()
    if guard:
        return guard
    layout = TrackLayout.query.filter_by(id=layout_id, track_id=active_track_id()).first_or_404()
    events_using_layout = Event.query.filter_by(track_layout_id=layout.id).count()
    if events_using_layout:
        flash("Cannot delete this layout while events use it.", "error")
        return redirect(url_for("employee.track_profile"))
    db.session.delete(layout)
    db.session.commit()
    flash("Track layout deleted.", "success")
    return redirect(url_for("employee.track_profile"))


@employee_bp.route("/employees/new", methods=["POST"])
@login_required
def create_employee():
    guard = require_office_staff()
    if guard:
        return guard
    form = EmployeeCreateForm()
    if form.validate_on_submit():
        existing = Employee.query.filter_by(
            email=form.email.data.lower().strip(), deleted_at=None
        ).first()
        if existing:
            flash("Employee email already exists.", "error")
        else:
            plaintext_password = generate_random_password()
            track = Track.query.get_or_404(active_track_id())
            employee = Employee(
                track_id=track.id,
                full_name=form.full_name.data.strip(),
                email=form.email.data.lower().strip(),
                password_hash=generate_password_hash(plaintext_password),
                must_change_password=True,
                role=form.role.data,
            )
            db.session.add(employee)
            try:
                db.session.flush()
                sent = send_employee_login_email(
                    employee,
                    plaintext_password,
                    track,
                    url_for("auth.user_login", _external=True),
                )
            except Exception:
                current_app.logger.exception("Could not send employee login email")
                sent = False
            if not sent:
                db.session.rollback()
                flash(
                    "Employee account was not created because the login email could not be delivered.",
                    "error",
                )
                return redirect(url_for("employee.staff_accounts"))
            db.session.commit()
            flash("Employee account created and login details emailed.", "success")
    else:
        flash("Could not create employee account.", "error")
    return redirect(url_for("employee.staff_accounts"))


@employee_bp.route("/employees/<int:employee_id>/role", methods=["POST"])
@login_required
def update_employee_role(employee_id):
    guard = require_office_staff()
    if guard:
        return guard
    employee = Employee.query.filter_by(
        id=employee_id,
        track_id=active_track_id(),
        deleted_at=None,
    ).first_or_404()
    role = (request.form.get("role") or "").strip()
    if role not in STAFF_ROLE_LABELS:
        flash("Choose a valid staff role.", "error")
        return redirect(url_for("employee.staff_accounts"))
    if employee.role == "office_staff" and role == "track_staff":
        office_count = Employee.query.filter_by(
            track_id=active_track_id(),
            role="office_staff",
            deleted_at=None,
        ).count()
        if office_count <= 1:
            flash("Every track must keep at least one office staff account.", "error")
            return redirect(url_for("employee.staff_accounts"))
    employee.role = role
    db.session.commit()
    flash(f"{employee.full_name} is now {STAFF_ROLE_LABELS[role].lower()}.", "success")
    return redirect(url_for("employee.staff_accounts"))


@employee_bp.route("/employees/<int:employee_id>/reset-password", methods=["POST"])
@login_required
def reset_employee_password(employee_id):
    guard = require_employee()
    if guard:
        return guard
    employee = Employee.query.filter_by(
        id=employee_id,
        track_id=active_track_id(),
        deleted_at=None,
    ).first_or_404()

    is_enterprise_admin = current_user.account_type == "admin"
    is_office_staff = has_office_access()
    is_allowed_track_reset = (
        current_user.account_type == "employee"
        and current_user.role == "track_staff"
        and employee.role == "track_staff"
        and employee.id != current_user.id
    )
    if not (is_enterprise_admin or is_office_staff or is_allowed_track_reset):
        flash("You do not have permission to reset that employee’s password.", "error")
        return redirect(url_for("employee.staff_accounts"))

    plaintext_password = generate_random_password()
    employee.password_hash = generate_password_hash(plaintext_password)
    employee.must_change_password = True
    try:
        db.session.flush()
        sent = send_employee_login_email(
            employee,
            plaintext_password,
            employee.track,
            url_for("auth.user_login", _external=True),
            is_reset=True,
        )
    except Exception:
        current_app.logger.exception("Could not send employee password reset email")
        sent = False
    if not sent:
        db.session.rollback()
        flash("Password was not changed because the reset email could not be delivered.", "error")
        return redirect(url_for("employee.staff_accounts"))
    db.session.commit()
    flash(f"A new password was emailed to {employee.email}.", "success")
    return redirect(url_for("employee.staff_accounts"))


@employee_bp.route("/events/new", methods=["GET", "POST"])
@login_required
def event_new():
    guard = require_office_staff()
    if guard:
        return guard
    form = EventForm()
    waiver_titles = _configure_event_waiver_choices(form)
    layouts = TrackLayout.query.filter_by(track_id=active_track_id()).order_by(TrackLayout.name.asc()).all()
    form.track_layout_id.choices = [(0, "Default Track Layout")] + [
        (layout.id, layout.name) for layout in layouts
    ]
    if request.method == "GET":
        calendar_date = request.args.get("date")
        if calendar_date:
            try:
                form.event_date.data = rental_date(calendar_date, max_days=None)
            except RentalInviteError:
                flash("Choose an upcoming event date.", "info")
        form.driver_price.data = Decimal("0.00")
        form.spectator_price.data = Decimal("25.00")
        form.vendor_price.data = Decimal("100.00")
        form.driver_capacity.data = 50
        form.spectator_capacity.data = 100
        form.vendor_capacity.data = 4
    if form.validate_on_submit():
        if form.event_type.data == "private":
            if not form.event_start_time.data or not form.event_end_time.data:
                flash("Private rentals require a start and end time.", "error")
                return render_template(
                    "employee/event_form.html", form=form, title="Create Event",
                    track_layouts=layouts, event=None,
                )
            if form.event_end_time.data <= form.event_start_time.data:
                flash("Rental end time must be after its start time.", "error")
                return render_template(
                    "employee/event_form.html", form=form, title="Create Event",
                    track_layouts=layouts, event=None,
                )
            try:
                create_private_opening(
                    active_track_id(), form.event_date.data, name=form.event_name.data.strip(),
                    start_time=form.event_start_time.data, end_time=form.event_end_time.data,
                    price_cents=_to_cents(form.driver_price.data), driver_limit=max(1, form.driver_capacity.data or 1),
                    created_by_employee_id=current_user.id if current_user.account_type == "employee" else None,
                    approved_closed_dates=request.form.getlist("approved_closed_date"),
                )
            except RentalScheduleApprovalRequired:
                return render_template(
                    "employee/event_form.html", form=form, title="Create Event", track_layouts=layouts, event=None,
                    closed_rental_day=form.event_date.data,
                )
            except RentalInviteError as error:
                flash(str(error), "error")
                return render_template(
                    "employee/event_form.html", form=form, title="Create Event",
                    track_layouts=layouts, event=None,
                )
            flash("Private rental availability created.", "success")
            return redirect(url_for("employee.events_index"))
        waiver_template = _resolve_event_waiver(form.waiver_template_id.data, waiver_titles)
        if not waiver_template:
            flash("Select the driver waiver required for this event.", "error")
            return render_template(
                "employee/event_form.html", form=form, title="Create Event",
                track_layouts=layouts, event=None,
            )
        if form.event_start_time.data and form.event_end_time.data:
            if form.event_end_time.data <= form.event_start_time.data:
                flash("Event end time must be after start time.", "error")
                return render_template("employee/event_form.html", form=form, title="Create Event")
        lock_rental_track(active_track_id())
        try:
            automatic_days = prepare_public_event_date(active_track_id(), form.event_date.data)
        except RentalInviteError as error:
            flash(str(error), "error")
            return render_template(
                "employee/event_form.html", form=form, title="Create Event", track_layouts=layouts, event=None,
            )
        rental_conflict = not automatic_days and event_conflicts_with_rental_slot(
            active_track_id(),
            form.event_date.data,
            form.event_start_time.data,
            form.event_end_time.data,
        )
        if rental_conflict:
            flash(
                "This event overlaps private-rental availability. Remove that slot or choose another date and time.",
                "error",
            )
            return render_template(
                "employee/event_form.html",
                form=form,
                title="Create Event",
                track_layouts=layouts,
                event=None,
            )
        event = Event(
            track_id=active_track_id(),
            event_type="public",
            event_name=form.event_name.data.strip(),
            event_date=form.event_date.data,
            driver_price_cents=_to_cents(form.driver_price.data),
            spectator_price_cents=_to_cents(form.spectator_price.data),
            vendor_price_cents=_to_cents(form.vendor_price.data),
            driver_capacity=form.driver_capacity.data,
            spectator_capacity=form.spectator_capacity.data,
            vendor_capacity=form.vendor_capacity.data,
            event_start_time=form.event_start_time.data,
            event_end_time=form.event_end_time.data,
            waiver_template_id=waiver_template.id,
        )
        layout_error = _apply_event_layout_selection(event, active_track_id())
        if layout_error:
            flash(layout_error, "error")
            return render_template("employee/event_form.html", form=form, title="Create Event", track_layouts=layouts, event=None)
        upload = form.thumbnail_image.data
        if upload:
            clean_name = secure_filename(upload.filename)
            upload.filename = clean_name
            event.thumbnail_image_path = upload_public_image(
                upload,
                bucket=current_app.config["S3_BUCKET"],
                endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
                access_key=current_app.config["S3_ACCESS_KEY"],
                secret_key=current_app.config["S3_SECRET_KEY"],
                key_prefix=f"events/{active_track_id()}",
            )
        db.session.add(event)
        db.session.flush()
        _sync_default_spectator_ticket_type(event)
        db.session.commit()
        flash("Event created.", "success")
        return redirect(url_for("employee.dashboard"))
    return render_template("employee/event_form.html", form=form, title="Create Event", track_layouts=layouts, event=None)


@employee_bp.route("/events/<int:event_id>/edit", methods=["GET", "POST"])
@login_required
def event_edit(event_id):
    guard = require_office_staff()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    if event.event_type == "private" and request.method == "POST":
        flash("Private rental dates and times are managed from the rental calendar.", "error")
        return redirect(url_for("employee.private_rentals", month=event.event_date.strftime("%Y-%m")))
    form = EventForm(obj=event)
    del form.waiver_template_id
    layouts = TrackLayout.query.filter_by(track_id=active_track_id()).order_by(TrackLayout.name.asc()).all()
    form.track_layout_id.choices = [(0, "Default Track Layout")] + [
        (layout.id, layout.name) for layout in layouts
    ]
    if request.method == "GET":
        form.track_layout_id.data = event.track_layout_id or 0
        form.driver_price.data = Decimal(event.driver_price_cents or 0) / Decimal(100)
        form.spectator_price.data = Decimal(event.spectator_price_cents or 0) / Decimal(100)
        form.vendor_price.data = Decimal(event.vendor_price_cents or 0) / Decimal(100)
        form.driver_capacity.data = event.driver_capacity or 0
        form.spectator_capacity.data = event.spectator_capacity or 0
        form.vendor_capacity.data = event.vendor_capacity or 0
    if form.validate_on_submit():
        if form.event_start_time.data and form.event_end_time.data:
            if form.event_end_time.data <= form.event_start_time.data:
                flash("Event end time must be after start time.", "error")
                return render_template("employee/event_form.html", form=form, title="Edit Event", track_layouts=layouts, event=event)
        lock_rental_track(active_track_id())
        try:
            automatic_days = prepare_public_event_date(active_track_id(), form.event_date.data)
        except RentalInviteError as error:
            flash(str(error), "error")
            return render_template(
                "employee/event_form.html", form=form, title="Edit Event", track_layouts=layouts, event=event,
            )
        rental_conflict = not automatic_days and event_conflicts_with_rental_slot(
            active_track_id(),
            form.event_date.data,
            form.event_start_time.data,
            form.event_end_time.data,
        )
        if rental_conflict:
            flash(
                "This event overlaps private-rental availability. Remove that slot or choose another date and time.",
                "error",
            )
            return render_template(
                "employee/event_form.html",
                form=form,
                title="Edit Event",
                track_layouts=layouts,
                event=event,
            )
        requested_capacities = {
            "driver": form.driver_capacity.data,
            "spectator": form.spectator_capacity.data,
            "vendor": form.vendor_capacity.data,
        }
        for category, requested_capacity in requested_capacities.items():
            sold = ticket_availability(event, category)["sold"]
            if requested_capacity and requested_capacity < sold:
                flash(
                    f"{category.title()} capacity cannot be lower than the {sold} tickets already issued.",
                    "error",
                )
                return render_template(
                    "employee/event_form.html",
                    form=form,
                    title="Edit Event",
                    track_layouts=layouts,
                    event=event,
                )
        layout_error = _apply_event_layout_selection(event, active_track_id())
        if layout_error:
            flash(layout_error, "error")
            return render_template("employee/event_form.html", form=form, title="Edit Event", track_layouts=layouts, event=event)
        event.event_name = form.event_name.data.strip()
        event.event_date = form.event_date.data
        event.driver_price_cents = _to_cents(form.driver_price.data)
        event.spectator_price_cents = _to_cents(form.spectator_price.data)
        event.vendor_price_cents = _to_cents(form.vendor_price.data)
        event.driver_capacity = form.driver_capacity.data
        event.spectator_capacity = form.spectator_capacity.data
        event.vendor_capacity = form.vendor_capacity.data
        event.event_start_time = form.event_start_time.data
        event.event_end_time = form.event_end_time.data
        upload = form.thumbnail_image.data
        if upload:
            clean_name = secure_filename(upload.filename)
            upload.filename = clean_name
            event.thumbnail_image_path = upload_public_image(
                upload,
                bucket=current_app.config["S3_BUCKET"],
                endpoint_url=current_app.config["S3_API_ENDPOINT_URL"],
                access_key=current_app.config["S3_ACCESS_KEY"],
                secret_key=current_app.config["S3_SECRET_KEY"],
                key_prefix=f"events/{active_track_id()}",
            )
        _sync_default_spectator_ticket_type(event)
        db.session.commit()
        flash("Event updated.", "success")
        return redirect(url_for("employee.dashboard"))
    return render_template("employee/event_form.html", form=form, title="Edit Event", track_layouts=layouts, event=event)


@employee_bp.post("/events/<int:event_id>/waiver")
@login_required
def event_waiver_update(event_id):
    guard = require_office_staff()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    try:
        changed = replace_event_waiver(
            event, request.form.get("waiver_id", type=int),
            expected_revision=request.form.get("waiver_revision", type=int),
            confirmed=request.form.get("confirm_waiver_reset") == "1",
        )
        db.session.commit()
    except EventWaiverChangeError as exc:
        db.session.rollback()
        flash(str(exc), "error")
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Failed to replace driver waiver for event %s", event_id)
        flash("The waiver could not be replaced. Please try again.", "error")
    else:
        if changed:
            flash("Waiver replaced. Drivers must sign the new waiver for this event.", "success")
    return redirect(url_for("employee.event_detail", event_id=event_id, view="general", _anchor="event-waiver"))


@employee_bp.route("/events/<int:event_id>/delete", methods=["POST"])
@login_required
def event_delete(event_id):
    guard = require_office_staff()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    if event.event_type == "private":
        flash("Private rental events cannot be deleted from the event list.", "error")
        return redirect(url_for("employee.private_rentals", month=event.event_date.strftime("%Y-%m")))
    month = event.event_date.strftime("%Y-%m")
    try:
        removed = remove_reviewed_events(active_track_id(), {event.id: event.event_date.isoformat()})
    except IntegrityError:
        db.session.rollback()
        removed = 0
    if removed:
        flash("Event deleted.", "success")
    else:
        flash("This event could not be deleted. Events with tickets, registrations, or activity are kept.", "error")
    return redirect(url_for("employee.events_index", month=month))


def _eligible_event_registrations(event):
    query = EventRegistration.query.filter(EventRegistration.event_id == event.id)
    if event.event_type == "public":
        paid_order_exists = db.session.query(DriverTicketOrder.id).filter(
            DriverTicketOrder.event_id == EventRegistration.event_id,
            DriverTicketOrder.user_id == EventRegistration.user_id,
            DriverTicketOrder.payment_status == "paid",
        ).exists()
        query = query.filter(paid_order_exists)
    return query


@employee_bp.route("/events/<int:event_id>/participants")
@login_required
def participants(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    regs = _eligible_event_registrations(event).order_by(EventRegistration.created_at.asc()).all()
    inspections = {
        inspection.event_registration_id: inspection
        for inspection in Inspection.query.join(EventRegistration, EventRegistration.id == Inspection.event_registration_id)
        .filter(EventRegistration.event_id == event.id)
        .all()
    }
    from .waiver_routes import get_required_waiver_status

    waiver_status = {}
    class_by_user = {}
    for reg in regs:
        status, waiver = get_required_waiver_status(event.track_id, reg.user_id, event.id)
        waiver_status[reg.id] = {"status": status, "waiver": waiver}
        class_by_user[reg.user_id] = _get_or_create_track_driver_class(event.track_id, reg.user_id).driver_class
    db.session.commit()
    return render_template(
        "employee/participants.html",
        event=event,
        registrations=regs,
        inspections=inspections,
        waiver_status=waiver_status,
        class_by_user=class_by_user,
    )


@employee_bp.route(
    "/events/<int:event_id>/participants/<int:registration_id>/checkin",
    methods=["POST"],
)
@login_required
def driver_checkin(event_id, registration_id):
    guard = require_employee()
    if guard:
        return guard
    registration = _load_registration_for_track(event_id, registration_id)
    waiver_status, _ = event_waiver_status(registration.event, registration.user_id, lock=True)
    db.session.refresh(registration, with_for_update=True)
    if waiver_status not in {"signed", "not_required"}:
        flash("The driver must complete the required waiver before check-in.", "error")
    elif registration.checked_in_at:
        flash("Driver is already checked in.", "error")
    else:
        registration.checked_in_at = datetime.utcnow()
        if current_user.account_type == "employee":
            registration.checked_in_by_employee_id = current_user.id
        db.session.commit()
        flash(f"{registration.user.first_name} {registration.user.last_name} checked in.", "success")

    return_to = (request.form.get("return_to") or "participants").strip()
    if return_to == "event":
        return redirect(url_for("employee.event_detail", event_id=event_id, view="participants"))
    if return_to == "inspection":
        return redirect(
            url_for(
                "employee.inspection_lookup",
                event_id=event_id,
                code=registration.checkin_code,
            )
        )
    if return_to == "inspections":
        return redirect(
            url_for(
                "employee.inspections_hub",
                event_id=event_id,
                **({"scanner": 1} if request.form.get("scanner_active") == "1" else {}),
            )
        )
    if return_to == "run_groups":
        return redirect(url_for("employee.event_detail", event_id=event_id, view="slots"))
    if return_to == "ticket_scanner":
        return redirect(
            url_for(
                "employee.ticket_verification",
                code=registration.checkin_code,
                **({"scanner": 1} if request.form.get("scanner_active") == "1" else {}),
            )
        )
    return redirect(url_for("employee.participants", event_id=event_id))


@employee_bp.route("/events/<int:event_id>")
@login_required
def event_detail(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    class_options = _track_class_options(event.track_id)
    track_layouts = TrackLayout.query.filter_by(track_id=event.track_id).order_by(TrackLayout.name.asc()).all()

    regs = _eligible_event_registrations(event).order_by(EventRegistration.created_at.asc()).all()

    signup_by_day = (
        db.session.query(func.date(EventRegistration.created_at), func.count(EventRegistration.id))
        .filter(EventRegistration.event_id == event.id)
        .group_by(func.date(EventRegistration.created_at))
        .order_by(func.date(EventRegistration.created_at).asc())
        .all()
    )
    signup_trend = [{"day": str(day), "count": count} for day, count in signup_by_day]

    class_counts = {option.name: 0 for option in class_options}
    for reg in regs:
        dc = _get_or_create_track_driver_class(event.track_id, reg.user_id).driver_class
        if dc not in class_counts:
            class_counts[dc] = 0
        class_counts[dc] += 1
    db.session.commit()

    view = (request.args.get("view") or "general").strip().lower()
    if view not in {"general", "analytics", "participants", "inspect", "slots", "lanes"}:
        view = "general"
    if view == "analytics" and not has_office_access():
        flash("Office staff access required for event analytics.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="general"))

    groups = []
    assignments = {}
    participants = []
    class_by_user = {}
    inspections = {}
    waiver_status = {}
    class_slots = []
    lineup_lanes = []

    if view == "participants":
        participants = _eligible_event_registrations(event).order_by(
            EventRegistration.created_at.asc()
        ).all()
        inspections = {
            inspection.event_registration_id: inspection
            for inspection in Inspection.query.join(
                EventRegistration, EventRegistration.id == Inspection.event_registration_id
            )
            .filter(EventRegistration.event_id == event.id)
            .all()
        }
        from .waiver_routes import get_required_waiver_status

        for reg in participants:
            class_by_user[reg.user_id] = _get_or_create_track_driver_class(event.track_id, reg.user_id).driver_class
            status, waiver = get_required_waiver_status(event.track_id, reg.user_id, event.id)
            waiver_status[reg.id] = {"status": status, "waiver": waiver}
        db.session.commit()

    if view == "slots":
        class_slots = (
            EventClassSlot.query.filter_by(event_id=event.id)
            .order_by(EventClassSlot.start_time.asc())
            .all()
        )

    if view == "lanes":
        lineup_lanes = EventLineupLane.query.filter_by(event_id=event.id).order_by(
            EventLineupLane.sort_order.asc(), EventLineupLane.id.asc()
        ).all()

    return render_template(
        "employee/event_detail.html",
        event=event,
        event_capacity={
            category: ticket_availability(event, category)
            for category in ("driver", "spectator", "vendor")
        },
        current_waiver=required_waiver_template_for_event(event) if view == "general" else None,
        waiver_options=event_waiver_options(event) if view == "general" and has_office_access() else [],
        waiver_replacement_warning=WAIVER_REPLACEMENT_WARNING,
        track_layouts=track_layouts,
        total_signups=len(regs),
        signup_trend=signup_trend,
        class_counts=class_counts,
        view=view,
        groups=groups,
        assignments=assignments,
        participants=participants,
        class_by_user=class_by_user,
        inspections=inspections,
        waiver_status=waiver_status,
        class_slots=class_slots,
        lineup_lanes=lineup_lanes,
        class_options=class_options,
        today=date.today(),
    )


@employee_bp.route("/events/<int:event_id>/lineup-lanes", methods=["POST"])
@login_required
def event_lineup_lanes(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    names = request.form.getlist("lane_name")
    descriptions = request.form.getlist("lane_description")
    lanes = []
    for index, raw_name in enumerate(names):
        name = raw_name.strip()
        description = (descriptions[index] if index < len(descriptions) else "").strip()
        if not name:
            continue
        if len(name) > 80 or len(description) > 240:
            flash("Lane names must be 80 characters or fewer and instructions 240 or fewer.", "error")
            return redirect(url_for("employee.event_detail", event_id=event.id, view="lanes"))
        lanes.append((name, description))
    if len(lanes) > 20:
        flash("An event can have up to 20 lineup lanes.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="lanes"))

    EventLineupLane.query.filter_by(event_id=event.id).delete(synchronize_session=False)
    for sort_order, (name, description) in enumerate(lanes):
        db.session.add(EventLineupLane(
            event_id=event.id, name=name, description=description or None,
            sort_order=sort_order, updated_by_employee_id=current_user.id,
        ))
    db.session.commit()
    flash("Lineup lanes updated.", "success")
    return redirect(url_for("employee.event_detail", event_id=event.id, view="lanes"))


@employee_bp.route("/events/<int:event_id>/slots/new", methods=["POST"])
@login_required
def event_slot_new(event_id):
    guard = require_office_staff()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    class_code = (request.form.get("class_code") or "").strip()
    start_time = request.form.get("start_time")
    end_time = request.form.get("end_time")
    if class_code not in _track_class_names(event.track_id) or not start_time or not end_time:
        flash("Class, start time, and end time are required.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    try:
        start_time_value = datetime.strptime(start_time, "%H:%M").time()
        end_time_value = datetime.strptime(end_time, "%H:%M").time()
    except ValueError:
        flash("Invalid time value.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    if end_time_value <= start_time_value:
        flash("End time must be after start time.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    overlap = (
        EventClassSlot.query.filter(
            EventClassSlot.event_id == event.id,
            EventClassSlot.start_time < end_time_value,
            EventClassSlot.end_time > start_time_value,
        )
        .first()
    )
    if overlap:
        flash("Class slots cannot overlap. Choose a different time window.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    db.session.add(
        EventClassSlot(
            event_id=event.id,
            class_code=class_code,
            start_time=start_time_value,
            end_time=end_time_value,
        )
    )
    db.session.commit()
    flash("Class slot created.", "success")
    return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))


@employee_bp.route("/events/<int:event_id>/slots/save", methods=["POST"])
@login_required
def event_slot_save(event_id):
    guard = require_office_staff()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    class_code = (request.form.get("class_code") or "").strip()
    slot_id = request.form.get("slot_id", type=int)
    start_time = request.form.get("start_time")
    end_time = request.form.get("end_time")
    if class_code not in _track_class_names(event.track_id) or not start_time or not end_time:
        flash("Class, start time, and end time are required.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    try:
        start_time_value = datetime.strptime(start_time, "%H:%M").time()
        end_time_value = datetime.strptime(end_time, "%H:%M").time()
    except ValueError:
        flash("Invalid time value.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    if end_time_value <= start_time_value:
        flash("End time must be after start time.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    if not event.event_start_time or not event.event_end_time:
        flash("Set event start and end time first in General.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
    if start_time_value < event.event_start_time or end_time_value > event.event_end_time:
        flash("Class slots must be within the event time window.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))

    overlap_query = EventClassSlot.query.filter(
        EventClassSlot.event_id == event.id,
        EventClassSlot.start_time < end_time_value,
        EventClassSlot.end_time > start_time_value,
    )
    if slot_id:
        overlap_query = overlap_query.filter(EventClassSlot.id != slot_id)
    overlap = overlap_query.first()
    if overlap:
        flash("Class slots cannot overlap. Choose a different time window.", "error")
        return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))

    if slot_id:
        slot = EventClassSlot.query.filter_by(
            id=slot_id, event_id=event.id, class_code=class_code
        ).first()
        if not slot:
            flash("Slot not found.", "error")
            return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))
        slot.start_time = start_time_value
        slot.end_time = end_time_value
    else:
        db.session.add(
            EventClassSlot(
                event_id=event.id,
                class_code=class_code,
                start_time=start_time_value,
                end_time=end_time_value,
            )
        )
    db.session.commit()
    flash(f"Class {class_code} slot saved.", "success")
    return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))


@employee_bp.route("/events/<int:event_id>/slots/<int:slot_id>/delete", methods=["POST"])
@login_required
def event_slot_delete(event_id, slot_id):
    guard = require_office_staff()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    slot = EventClassSlot.query.filter_by(id=slot_id, event_id=event.id).first_or_404()
    db.session.delete(slot)
    db.session.commit()
    flash("Class slot deleted.", "success")
    return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))


@employee_bp.route("/events/<int:event_id>/tickets/<int:item_id>/checkin", methods=["POST"])
@login_required
def ticket_checkin(event_id, item_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    item = SpectatorOrderItem.query.filter_by(id=item_id, event_id=event.id).first_or_404()
    scanner_active = request.form.get("scanner_active") == "1"
    scanner_url = url_for(
        "employee.ticket_verification",
        code=item.qr_code,
        **({"scanner": 1} if scanner_active else {}),
    )
    if not payment_is_confirmed(
        item.order.payment_status,
        item.order.payment_method,
        item.order.total_cents,
        item.order.provider_transaction_id,
    ):
        flash("This ticket cannot be checked in because payment is not complete.", "error")
        return redirect(scanner_url)
    if item.checked_in_at:
        flash("Ticket already checked in.", "error")
        return redirect(scanner_url)
    item.checked_in_at = datetime.utcnow()
    if current_user.account_type == "employee":
        item.checked_in_by_employee_id = current_user.id
    db.session.commit()
    checkin_label = (
        item.order.vendor.business_name
        if item.ticket_category == "vendor" and item.order.vendor
        else (
            item.order.vendor_business_name
            if item.ticket_category == "vendor"
            else (item.order.guest_full_name or "guest")
        )
    )
    flash(f"{item.ticket_type_name} ticket checked in for {checkin_label or 'vendor'}.", "success")
    return redirect(scanner_url)


@employee_bp.route("/events/<int:event_id>/run-groups")
@login_required
def run_groups(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    return redirect(url_for("employee.event_detail", event_id=event.id, view="slots"))


@employee_bp.route("/events/<int:event_id>/run-groups/new", methods=["POST"])
@login_required
def run_group_new(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Run group name is required.", "error")
        return redirect(url_for("employee.run_groups", event_id=event.id))
    exists = RunGroup.query.filter_by(event_id=event.id, name=name).first()
    if exists:
        flash("Run group name already exists for this event.", "error")
        return redirect(url_for("employee.run_groups", event_id=event.id))
    db.session.add(RunGroup(event_id=event.id, name=name, is_active=True))
    db.session.commit()
    flash("Run group created.", "success")
    return redirect(url_for("employee.run_groups", event_id=event.id))


@employee_bp.route("/events/<int:event_id>/run-groups/<int:group_id>/rename", methods=["POST"])
@login_required
def run_group_rename(event_id, group_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    group = RunGroup.query.filter_by(id=group_id, event_id=event.id).first_or_404()
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Run group name is required.", "error")
        return redirect(url_for("employee.run_groups", event_id=event.id))
    group.name = name
    db.session.commit()
    flash("Run group renamed.", "success")
    return redirect(url_for("employee.run_groups", event_id=event.id))


@employee_bp.route("/events/<int:event_id>/run-groups/<int:group_id>/toggle", methods=["POST"])
@login_required
def run_group_toggle(event_id, group_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    group = RunGroup.query.filter_by(id=group_id, event_id=event.id).first_or_404()
    db.session.delete(group)
    db.session.commit()
    flash("Run group deleted.", "success")
    return redirect(url_for("employee.run_groups", event_id=event.id))


@employee_bp.route("/events/<int:event_id>/run-groups/assign", methods=["POST"])
@login_required
def run_group_assign(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    registration_id = request.form.get("registration_id", type=int)
    group_id = request.form.get("group_id", type=int)

    registration = EventRegistration.query.filter_by(id=registration_id, event_id=event.id).first_or_404()
    existing = RunGroupAssignment.query.filter_by(event_registration_id=registration.id).first()
    if group_id:
        group = RunGroup.query.filter_by(id=group_id, event_id=event.id).first_or_404()
        if existing:
            existing.run_group_id = group.id
        else:
            db.session.add(
                RunGroupAssignment(run_group_id=group.id, event_registration_id=registration.id)
            )
        flash("Driver assigned to run group.", "success")
    else:
        if existing:
            db.session.delete(existing)
        flash("Driver removed from run group.", "success")
    db.session.commit()
    return redirect(url_for("employee.run_groups", event_id=event.id))


@employee_bp.route("/events/<int:event_id>/run-groups/generate", methods=["POST"])
@login_required
def run_group_generate(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    force = request.form.get("force") == "1"

    default_names = _track_class_names(event.track_id)
    group_by_name = {
        group.name: group
        for group in RunGroup.query.filter_by(event_id=event.id).all()
    }
    for name in default_names:
        if name not in group_by_name:
            group = RunGroup(event_id=event.id, name=name, is_active=True)
            db.session.add(group)
            db.session.flush()
            group_by_name[name] = group

    registrations = _eligible_event_registrations(event).all()
    for reg in registrations:
        driver_class = _get_or_create_track_driver_class(event.track_id, reg.user_id).driver_class
        target_group = group_by_name.get(driver_class) or group_by_name[default_names[0]]
        existing = RunGroupAssignment.query.filter_by(event_registration_id=reg.id).first()
        if existing and not force:
            continue
        if existing:
            existing.run_group_id = target_group.id
        else:
            db.session.add(
                RunGroupAssignment(run_group_id=target_group.id, event_registration_id=reg.id)
            )

    db.session.commit()
    flash("Run groups generated from driver classes.", "success")
    return redirect(url_for("employee.run_groups", event_id=event.id))


@employee_bp.route("/events/<int:event_id>/inspect-search")
@login_required
def inspect_search(event_id):
    guard = require_employee()
    if guard:
        return jsonify({"ok": False, "error": "unauthorized"}), 403

    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"ok": True, "rows": []}), 200

    like = f"%{q}%"
    rows = (
        EventRegistration.query.join(User, User.id == EventRegistration.user_id)
        .outerjoin(Inspection, Inspection.event_registration_id == EventRegistration.id)
        .filter(
            EventRegistration.event_id == event.id,
            ((Inspection.id.is_(None)) | (Inspection.passed.is_(False))),
            (User.first_name.ilike(like))
            | (User.last_name.ilike(like))
            | (User.username.ilike(like))
            | (User.email.ilike(like)),
        )
        .order_by(User.first_name.asc(), User.last_name.asc())
        .limit(15)
        .all()
    )

    code_rows = (
        EventRegistration.query.outerjoin(
            Inspection, Inspection.event_registration_id == EventRegistration.id
        ).filter(
            EventRegistration.event_id == event.id,
            ((Inspection.id.is_(None)) | (Inspection.passed.is_(False))),
            EventRegistration.checkin_code.ilike(like),
        )
        .order_by(EventRegistration.created_at.asc())
        .limit(15)
        .all()
    )

    reg_map = {reg.id: reg for reg in rows}
    for reg in code_rows:
        reg_map[reg.id] = reg
    rows = list(reg_map.values())

    from .waiver_routes import get_required_waiver_status

    payload = []
    for reg in rows:
        waiver_status, _ = get_required_waiver_status(event.track_id, reg.user_id, event.id)
        payload.append(
            {
                "registration_id": reg.id,
                "driver_name": f"{reg.user.first_name} {reg.user.last_name}".strip(),
                "username": reg.user.username or f"driver{reg.user.id}",
                "car": f"{reg.car.car_year} {reg.car.make} {reg.car.model}",
                "checkin_code": reg.checkin_code,
                "waiver_ok": waiver_status in {"signed", "not_required"},
                "inspect_url": url_for(
                    "employee.inspect_registration", event_id=event.id, registration_id=reg.id
                ),
            }
        )

    return jsonify({"ok": True, "rows": payload}), 200


@employee_bp.route("/drivers")
@login_required
def drivers():
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    track = Track.query.get_or_404(track_id)
    directory_view = (request.args.get("view") or "drivers").strip().lower()
    if directory_view not in {"drivers", "vendors"}:
        directory_view = "drivers"
    query_text = (request.args.get("q") or "").strip()
    if directory_view == "vendors":
        vendor_query = VendorAccount.query.filter(VendorAccount.deleted_at.is_(None))
        if query_text:
            pattern = f"%{query_text}%"
            public_filters = [
                VendorAccount.business_name.ilike(pattern),
                VendorAccount.website.ilike(pattern),
                VendorAccount.description.ilike(pattern),
            ]
            if has_office_access():
                public_filters.extend(
                    [
                        VendorAccount.full_name.ilike(pattern),
                        VendorAccount.email.ilike(pattern),
                        VendorAccount.phone.ilike(pattern),
                        VendorAccount.business_address.ilike(pattern),
                    ]
                )
            vendor_query = vendor_query.filter(or_(*public_filters))
        vendor_rows = (
            vendor_query.order_by(VendorAccount.business_name.asc()).limit(250).all()
        )
        return render_template(
            "employee/people.html",
            directory_view=directory_view,
            vendors=vendor_rows,
            rows=[],
            query_text=query_text,
            track=track,
        )

    query = _track_driver_query(track_id)
    if query_text:
        like = f"%{query_text}%"
        query = query.filter(
            (User.first_name.ilike(like))
            | (User.last_name.ilike(like))
            | (User.username.ilike(like))
            | (User.email.ilike(like))
            | (User.phone.ilike(like))
        )
    driver_users = query.order_by(User.last_name.asc(), User.first_name.asc()).limit(200).all()
    driver_ids = [driver.id for driver in driver_users]
    class_records = {
        item.user_id: item
        for item in TrackDriverClass.query.filter(
            TrackDriverClass.track_id == track_id,
            TrackDriverClass.user_id.in_(driver_ids or [-1]),
        ).all()
    }
    registration_stats = {
        user_id: {
            "registered_count": int(registered_count or 0),
            "attended_count": int(attended_count or 0),
            "last_event_date": last_event_date,
        }
        for user_id, registered_count, attended_count, last_event_date in (
            db.session.query(
                EventRegistration.user_id,
                func.count(EventRegistration.id),
                func.sum(
                    case(
                        (
                            (EventRegistration.checked_in_at.isnot(None))
                            | (Inspection.id.isnot(None)),
                            1,
                        ),
                        else_=0,
                    )
                ),
                func.max(Event.event_date),
            )
            .join(Event, Event.id == EventRegistration.event_id)
            .outerjoin(Inspection, Inspection.event_registration_id == EventRegistration.id)
            .filter(Event.track_id == track_id, EventRegistration.user_id.in_(driver_ids or [-1]))
            .group_by(EventRegistration.user_id)
            .all()
        )
    }
    note_counts = {
        user_id: int(note_count or 0)
        for user_id, note_count in (
            db.session.query(DriverNote.user_id, func.count(DriverNote.id))
            .filter(DriverNote.track_id == track_id, DriverNote.user_id.in_(driver_ids or [-1]))
            .group_by(DriverNote.user_id)
            .all()
        )
    }
    rows = []
    for driver in driver_users:
        stats = registration_stats.get(
            driver.id,
            {"registered_count": 0, "attended_count": 0, "last_event_date": None},
        )
        rows.append(
            {
                "driver": driver,
                "driver_class": class_records.get(driver.id).driver_class if class_records.get(driver.id) else "C",
                "registered_count": stats["registered_count"],
                "attended_count": stats["attended_count"],
                "last_event_date": stats["last_event_date"],
                "note_count": note_counts.get(driver.id, 0),
            }
        )
    return render_template(
        "employee/people.html",
        directory_view=directory_view,
        rows=rows,
        vendors=[],
        query_text=query_text,
        track=track,
    )


@employee_bp.route("/drivers/<int:user_id>")
@login_required
def driver_profile(user_id):
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    driver = _load_track_driver(track_id, user_id)
    registrations = (
        EventRegistration.query.join(Event, Event.id == EventRegistration.event_id)
        .filter(Event.track_id == track_id, EventRegistration.user_id == driver.id)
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
    attended_registration_ids = {
        registration.id
        for registration in registrations
        if registration.checked_in_at or inspections.get(registration.id)
    }
    class_record = TrackDriverClass.query.filter_by(track_id=track_id, user_id=driver.id).first()
    class_options = _track_class_options(track_id)
    class_changes = (
        DriverClassChange.query.filter_by(track_id=track_id, user_id=driver.id)
        .order_by(DriverClassChange.created_at.desc())
        .all()
    )
    notes = (
        DriverNote.query.filter_by(track_id=track_id, user_id=driver.id)
        .order_by(DriverNote.created_at.desc())
        .all()
    )
    used_cars = []
    seen_car_ids = set()
    for registration in registrations:
        if registration.car_id not in seen_car_ids:
            used_cars.append(registration.car)
            seen_car_ids.add(registration.car_id)
    return render_template(
        "employee/driver_profile.html",
        driver=driver,
        track=Track.query.get_or_404(track_id),
        registrations=registrations,
        inspections=inspections,
        attended_registration_ids=attended_registration_ids,
        class_record=class_record,
        current_driver_class=class_record.driver_class if class_record else (
            "C" if any(option.name == "C" for option in class_options) else class_options[0].name
        ),
        class_options=class_options,
        class_changes=class_changes,
        notes=notes,
        used_cars=used_cars,
    )


@employee_bp.route("/drivers/<int:user_id>/notes", methods=["POST"])
@login_required
def add_driver_note(user_id):
    guard = require_employee()
    if guard:
        return guard
    track_id = active_track_id()
    driver = _load_track_driver(track_id, user_id)
    note_text = (request.form.get("note_text") or "").strip()
    if not note_text:
        flash("Enter a note before saving.", "error")
        return redirect(url_for("employee.driver_profile", user_id=driver.id, _anchor="notes"))
    if len(note_text) > 2000:
        flash("Driver notes must be 2,000 characters or fewer.", "error")
        return redirect(url_for("employee.driver_profile", user_id=driver.id, _anchor="notes"))
    actor_type, actor_id, actor_name = _current_staff_actor()
    db.session.add(
        DriverNote(
            track_id=track_id,
            user_id=driver.id,
            note_text=note_text,
            author_type=actor_type,
            author_id=actor_id,
            author_name=actor_name,
        )
    )
    db.session.commit()
    flash("Driver note added for your track staff.", "success")
    return redirect(url_for("employee.driver_profile", user_id=driver.id, _anchor="notes"))


@employee_bp.route("/tracks/<int:track_id>/drivers/search")
@login_required
def search_track_drivers(track_id):
    guard = require_employee()
    if guard:
        return jsonify({"ok": False, "error": "unauthorized"}), 403
    if track_id != active_track_id():
        return jsonify({"ok": False, "error": "forbidden"}), 403

    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"ok": True, "drivers": []}), 200

    like = f"%{q}%"
    rows = (
        _track_driver_query(track_id)
        .filter(
            (User.first_name.ilike(like))
            | (User.last_name.ilike(like))
            | (User.email.ilike(like))
            | (User.username.ilike(like)),
        )
        .order_by(User.first_name.asc(), User.last_name.asc())
        .limit(20)
        .all()
    )

    payload = []
    for driver in rows:
        class_record = TrackDriverClass.query.filter_by(track_id=track_id, user_id=driver.id).first()
        driver_class = class_record.driver_class if class_record else "C"
        full_name = f"{driver.first_name} {driver.last_name}".strip()
        payload.append(
            {
                "user_id": driver.id,
                "name": full_name,
                "email": driver.email,
                "driver_class": driver_class,
                "profile_url": url_for("employee.driver_profile", user_id=driver.id),
                "update_url": url_for("employee.update_driver_class", track_id=track_id, user_id=driver.id),
            }
        )

    return jsonify({"ok": True, "drivers": payload}), 200


@employee_bp.route("/tracks/<int:track_id>/drivers/<int:user_id>/class", methods=["POST"])
@login_required
def update_driver_class(track_id, user_id):
    guard = require_employee()
    if guard:
        return guard
    if track_id != active_track_id():
        flash("You can only update classes for your track.", "error")
        return redirect(url_for("employee.dashboard"))
    driver = _load_track_driver(track_id, user_id)

    selected = (request.form.get("driver_class") or "").strip()
    if selected not in _track_class_names(track_id):
        flash("Invalid class selected.", "error")
        return redirect(request.referrer or url_for("employee.dashboard"))

    record = _get_or_create_track_driver_class(track_id, user_id)
    previous_class = record.driver_class
    if previous_class == selected:
        flash(f"{driver.first_name} is already in class {selected}.", "success")
        return redirect(request.referrer or url_for("employee.driver_profile", user_id=user_id))
    actor_type, actor_id, actor_name = _current_staff_actor()
    record.driver_class = selected
    if current_user.account_type == "employee":
        record.updated_by_employee_id = current_user.id
    db.session.add(
        DriverClassChange(
            track_id=track_id,
            user_id=user_id,
            previous_class=previous_class,
            new_class=selected,
            changed_by_type=actor_type,
            changed_by_id=actor_id,
            changed_by_name=actor_name,
        )
    )
    db.session.commit()
    flash(f"{driver.first_name} {driver.last_name} moved from class {previous_class} to {selected}.", "success")
    return redirect(request.referrer or url_for("employee.driver_profile", user_id=user_id))


@employee_bp.post("/driver-classes")
@login_required
def driver_class_create():
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    name = " ".join((request.form.get("class_name") or "").split())
    if not 1 <= len(name) <= 50:
        flash("Class names must be between 1 and 50 characters.", "error")
    elif TrackDriverClassOption.query.filter(
        TrackDriverClassOption.track_id == track_id,
        func.lower(TrackDriverClassOption.name) == name.lower(),
    ).first():
        flash("That driver class already exists.", "error")
    else:
        max_sort = db.session.query(func.max(TrackDriverClassOption.sort_order)).filter_by(
            track_id=track_id
        ).scalar()
        db.session.add(TrackDriverClassOption(
            track_id=track_id, name=name, sort_order=(max_sort or 0) + 1
        ))
        db.session.commit()
        flash(f"Driver class {name} created.", "success")
    return redirect(url_for("employee.settings", section="classes"))


@employee_bp.post("/driver-classes/<int:class_id>/delete")
@login_required
def driver_class_delete(class_id):
    guard = require_office_staff()
    if guard:
        return guard
    option = TrackDriverClassOption.query.filter_by(
        id=class_id, track_id=active_track_id()
    ).first_or_404()
    assigned = TrackDriverClass.query.filter_by(
        track_id=option.track_id, driver_class=option.name
    ).first()
    scheduled = EventClassSlot.query.join(Event, Event.id == EventClassSlot.event_id).filter(
        Event.track_id == option.track_id, EventClassSlot.class_code == option.name
    ).first()
    if assigned or scheduled:
        flash("Move assigned drivers and remove scheduled slots before deleting this class.", "error")
    elif TrackDriverClassOption.query.filter_by(track_id=option.track_id).count() <= 1:
        flash("A track must keep at least one driver class.", "error")
    else:
        db.session.delete(option)
        db.session.commit()
        flash(f"Driver class {option.name} deleted.", "success")
    return redirect(url_for("employee.settings", section="classes"))


@employee_bp.route("/inspection-rules", methods=["POST"])
@login_required
def add_inspection_rule():
    guard = require_office_staff()
    if guard:
        return guard
    form = InspectionRuleForm()
    if form.validate_on_submit():
        max_order = db.session.query(func.max(InspectionRule.sort_order)).filter_by(track_id=active_track_id()).scalar() or 0
        rule = InspectionRule(track_id=active_track_id(), rule_text=form.rule_text.data.strip(), active=True, sort_order=max_order + 1)
        db.session.add(rule)
        db.session.commit()
        flash("Inspection rule added.", "success")
    else:
        flash("Could not add rule.", "error")
    return redirect(url_for("employee.inspection_rules"))


@employee_bp.route("/inspection-rules/<int:rule_id>/toggle", methods=["POST"])
@login_required
def toggle_inspection_rule(rule_id):
    guard = require_office_staff()
    if guard:
        return guard
    rule = InspectionRule.query.filter_by(id=rule_id, track_id=active_track_id()).first_or_404()
    rule.active = not rule.active
    db.session.commit()
    flash("Inspection rule updated.", "success")
    return redirect(url_for("employee.inspection_rules"))


@employee_bp.route("/inspection-rules/<int:rule_id>/delete", methods=["POST"])
@login_required
def delete_inspection_rule(rule_id):
    guard = require_office_staff()
    if guard:
        return guard
    rule = InspectionRule.query.filter_by(id=rule_id, track_id=active_track_id()).first_or_404()
    db.session.delete(rule)
    db.session.commit()
    flash("Inspection rule deleted.", "success")
    return redirect(url_for("employee.inspection_rules"))


@employee_bp.route("/inspection-rules")
@login_required
def inspection_rules():
    guard = require_office_staff()
    if guard:
        return guard
    rules = InspectionRule.query.filter_by(track_id=active_track_id()).order_by(InspectionRule.sort_order.asc(), InspectionRule.id.asc()).all()
    form = InspectionRuleForm()
    return render_template("employee/inspection_rules.html", rules=rules, form=form)


@employee_bp.route("/waivers/template-builder", methods=["GET", "POST"])
@login_required
def waiver_template_builder():
    guard = require_office_staff()
    if guard:
        return guard
    embedded_url = None
    editor_title = None
    if request.method == "POST":
        waiver_name = (request.form.get("waiver_name") or "").strip()
        upload = request.files.get("template_file")
        if not waiver_name:
            flash("Give the waiver a name your staff will recognize.", "error")
        elif len(waiver_name) > 255:
            flash("Waiver names must be 255 characters or fewer.", "error")
        elif not upload or not upload.filename:
            flash("Upload a PDF file to create an embedded template.", "error")
        elif not upload.filename.lower().endswith(".pdf"):
            flash("Only PDF files are supported for template creation.", "error")
        else:
            try:
                file_bytes = upload.read()
                redirect_url = _waiver_editor_complete_url()
                result = create_embedded_template_url(
                    file_bytes=file_bytes,
                    filename=upload.filename,
                    redirect_url=redirect_url,
                    title=waiver_name,
                )
                embedded_url = result.get("createUrl")
                editor_title = f"Finish setting up {waiver_name}"
                created_template_id = (result.get("templateId") or "").strip()
                if created_template_id:
                    TrackWaiverTemplate.query.filter_by(
                        track_id=active_track_id(), is_active=True, required_for_checkin=True
                    ).update({"is_active": False, "required_for_checkin": False})
                    existing = TrackWaiverTemplate.query.filter_by(
                        track_id=active_track_id(),
                        boldsign_template_id=created_template_id,
                    ).first()
                    if not existing:
                        db.session.add(
                            TrackWaiverTemplate(
                                track_id=active_track_id(),
                                title=waiver_name,
                                boldsign_template_id=created_template_id,
                                is_active=True,
                                required_for_checkin=True,
                            )
                        )
                    else:
                        existing.title = waiver_name
                        existing.is_active = True
                        existing.required_for_checkin = True
                    db.session.commit()
                if not embedded_url:
                    flash("BoldSign did not return an embedded template URL.", "error")
                else:
                    flash("Embedded template editor loaded.", "success")
            except Exception as exc:
                current_app.logger.exception("Embedded template creation failed: %s", exc)
                flash("Could not create embedded template link.", "error")
    templates = (
        TrackWaiverTemplate.query.filter_by(track_id=active_track_id())
        .order_by(TrackWaiverTemplate.updated_at.desc())
        .all()
    )
    selected_template = next(
        (template for template in templates if template.is_active and template.required_for_checkin),
        None,
    )
    boldsign_templates = []
    boldsign_error = None
    try:
        boldsign_templates = _available_waiver_templates_for_track(
            list_templates(), active_track_id()
        )
        linked_provider_ids = {
            template.boldsign_template_id for template in templates
        }
        boldsign_templates = [
            template for template in boldsign_templates
            if template["template_id"] not in linked_provider_ids
        ]
    except Exception as exc:
        boldsign_error = str(exc)
        current_app.logger.warning("Could not load BoldSign templates: %s", exc)
    edit_template_id = request.args.get("edit", type=int)
    if request.method == "GET" and edit_template_id:
        template_to_edit = TrackWaiverTemplate.query.filter_by(
            id=edit_template_id, track_id=active_track_id()
        ).first_or_404()
        try:
            result = get_embedded_template_edit_url(
                template_to_edit.boldsign_template_id,
                _waiver_editor_complete_url(),
            )
            embedded_url = result.get("editUrl")
            editor_title = f"Edit {template_to_edit.title}"
            if not embedded_url:
                flash("BoldSign did not return a template editor URL.", "error")
        except Exception as exc:
            current_app.logger.exception("Embedded template edit failed: %s", exc)
            flash("Could not open the waiver editor.", "error")
    return render_template(
        "employee/waiver_template_builder.html",
        embedded_url=embedded_url,
        templates=templates,
        selected_template=selected_template,
        boldsign_templates=boldsign_templates,
        boldsign_error=boldsign_error,
        editor_title=editor_title,
        show_add=request.args.get("add") == "1",
        linked_templates_by_provider_id={
            template.boldsign_template_id: template for template in templates
        },
    )


@employee_bp.route("/waivers/template-builder/complete")
def waiver_template_complete():
    return render_template("employee/waiver_template_complete.html")


@employee_bp.route("/waivers/templates/api", methods=["GET"])
@login_required
def waiver_templates_api():
    guard = require_office_staff()
    if guard:
        return guard
    selected = TrackWaiverTemplate.query.filter_by(
        track_id=active_track_id(), is_active=True, required_for_checkin=True
    ).order_by(TrackWaiverTemplate.updated_at.desc(), TrackWaiverTemplate.id.desc()).first()
    try:
        templates = _available_waiver_templates_for_track(
            list_templates(), active_track_id()
        )
    except Exception as exc:
        current_app.logger.warning("Could not load BoldSign templates: %s", exc)
        return jsonify({"ok": False, "error": "Could not load signing templates."}), 502
    linked_templates = TrackWaiverTemplate.query.filter_by(
        track_id=active_track_id()
    ).all()
    linked_by_provider_id = {
        template.boldsign_template_id: template for template in linked_templates
    }
    for template in templates:
        linked = linked_by_provider_id.get(template["template_id"])
        template["linked"] = linked is not None
        template["display_name"] = linked.title if linked else template["title"]
    return jsonify({
        "ok": True,
        "selected_template_id": selected.boldsign_template_id if selected else None,
        "templates": templates,
    })


@employee_bp.route("/waivers/templates/select", methods=["POST"])
@login_required
def waiver_template_select():
    guard = require_office_staff()
    if guard:
        return guard
    provider_template_id = (request.form.get("template_id") or "").strip()
    waiver_name = (request.form.get("waiver_name") or "").strip()
    if not provider_template_id:
        flash("Choose a waiver template.", "error")
        return redirect(url_for("employee.waiver_template_builder"))
    if not waiver_name:
        flash("Give the waiver a name your staff will recognize.", "error")
        return redirect(url_for("employee.waiver_template_builder"))
    if len(waiver_name) > 255:
        flash("Waiver names must be 255 characters or fewer.", "error")
        return redirect(url_for("employee.waiver_template_builder"))
    try:
        provider_templates = list_templates()
    except Exception as exc:
        current_app.logger.warning("Could not verify BoldSign template selection: %s", exc)
        flash("Could not verify the signing template. Try again.", "error")
        return redirect(url_for("employee.waiver_template_builder"))
    provider_template = next(
        (item for item in provider_templates if item["template_id"] == provider_template_id),
        None,
    )
    if not provider_template:
        flash("That signing template is no longer available.", "error")
        return redirect(url_for("employee.waiver_template_builder"))

    track_id = active_track_id()
    claimed_by_another_track = TrackWaiverTemplate.query.filter(
        TrackWaiverTemplate.boldsign_template_id == provider_template_id,
        TrackWaiverTemplate.track_id != track_id,
    ).first()
    current_track_link = TrackWaiverTemplate.query.filter_by(
        track_id=track_id, boldsign_template_id=provider_template_id
    ).first()
    if claimed_by_another_track and not current_track_link:
        flash("That waiver is already assigned to another track.", "error")
        return redirect(url_for("employee.waiver_template_builder"))

    TrackWaiverTemplate.query.filter_by(
        track_id=track_id, is_active=True, required_for_checkin=True
    ).update({"is_active": False, "required_for_checkin": False})
    selected = current_track_link
    if not selected:
        selected = TrackWaiverTemplate(
            track_id=track_id,
            title=waiver_name,
            boldsign_template_id=provider_template_id,
        )
        db.session.add(selected)
        db.session.flush()
    selected.title = waiver_name
    selected.is_active = True
    selected.required_for_checkin = True

    registrations = (
        EventRegistration.query.join(Event, Event.id == EventRegistration.event_id)
        .filter(
            Event.track_id == track_id,
            Event.event_date >= date.today(),
            Event.waiver_template_id.is_(None),
        )
        .all()
    )
    for registration in registrations:
        existing = DriverWaiver.query.filter_by(
            track_id=track_id,
            driver_id=registration.user_id,
            event_id=registration.event_id,
            waiver_template_id=selected.id,
        ).first()
        if not existing:
            db.session.add(DriverWaiver(
                track_id=track_id,
                driver_id=registration.user_id,
                event_id=registration.event_id,
                waiver_template_id=selected.id,
                status="not_sent",
            ))
    db.session.commit()
    flash(f"{selected.title} is now the driver waiver.", "success")
    return redirect(url_for("employee.waiver_template_builder"))


@employee_bp.route("/waivers/templates/<int:template_id>/rename", methods=["POST"])
@login_required
def waiver_template_rename(template_id):
    guard = require_office_staff()
    if guard:
        return guard
    template = TrackWaiverTemplate.query.filter_by(
        id=template_id, track_id=active_track_id()
    ).first_or_404()
    waiver_name = (request.form.get("waiver_name") or "").strip()
    if not waiver_name:
        flash("Waiver name cannot be empty.", "error")
    elif len(waiver_name) > 255:
        flash("Waiver names must be 255 characters or fewer.", "error")
    else:
        template.title = waiver_name
        db.session.commit()
        flash("Waiver name updated.", "success")
    return redirect(url_for("employee.waiver_template_builder"))


@employee_bp.route("/waivers/templates/<int:template_id>/default", methods=["POST"])
@login_required
def waiver_template_default(template_id):
    guard = require_office_staff()
    if guard:
        return guard
    track_id = active_track_id()
    template = TrackWaiverTemplate.query.filter_by(
        id=template_id, track_id=track_id
    ).first_or_404()
    TrackWaiverTemplate.query.filter_by(
        track_id=track_id, is_active=True, required_for_checkin=True
    ).update({"is_active": False, "required_for_checkin": False})
    template.is_active = True
    template.required_for_checkin = True
    db.session.commit()
    flash(f"{template.title} is now the default waiver.", "success")
    return redirect(url_for("employee.waiver_template_builder"))


@employee_bp.route("/waivers/templates/<int:template_id>/delete", methods=["POST"])
@login_required
def waiver_template_delete(template_id):
    guard = require_office_staff()
    if guard:
        return guard
    template = TrackWaiverTemplate.query.filter_by(
        id=template_id, track_id=active_track_id(),
    ).with_for_update().first_or_404()
    if (
        Event.query.filter_by(track_id=active_track_id(), waiver_template_id=template.id).first()
        or DriverWaiver.query.filter_by(track_id=active_track_id(), waiver_template_id=template.id).first()
    ):
        flash("This waiver is assigned to an event or has driver records and cannot be deleted.", "error")
        return redirect(url_for("employee.waiver_template_builder"))
    try:
        linked_elsewhere = TrackWaiverTemplate.query.filter(
            TrackWaiverTemplate.boldsign_template_id == template.boldsign_template_id,
            TrackWaiverTemplate.id != template.id,
        ).first()
        if template.boldsign_template_id and not linked_elsewhere:
            boldsign_delete_template(template.boldsign_template_id)
    except Exception as exc:
        current_app.logger.warning(
            "BoldSign template delete failed for template_id=%s boldsign_template_id=%s error=%s",
            template.id,
            template.boldsign_template_id,
            exc,
        )
    db.session.delete(template)
    db.session.commit()
    flash("Waiver template deleted.", "success")
    return redirect(url_for("employee.waiver_template_builder"))


def _load_registration_for_track(event_id, registration_id):
    return (
        EventRegistration.query.join(Event, Event.id == EventRegistration.event_id)
        .filter(
            EventRegistration.id == registration_id,
            EventRegistration.event_id == event_id,
            Event.track_id == active_track_id(),
        )
        .first_or_404()
    )


@employee_bp.route("/events/<int:event_id>/inspections")
@login_required
def inspection_lookup(event_id):
    guard = require_employee()
    if guard:
        return guard
    event = Event.query.filter_by(id=event_id, track_id=active_track_id()).first_or_404()
    code = normalize_ticket_code(request.args.get("code"))
    registration = None
    if code:
        registration = (
            EventRegistration.query.join(User, User.id == EventRegistration.user_id)
            .join(Car, Car.id == EventRegistration.car_id)
            .filter(
                EventRegistration.event_id == event.id,
                or_(
                    EventRegistration.checkin_code == code,
                    User.static_qr_code == code,
                    Car.static_qr_code == code,
                ),
            )
            .first()
        )
        if not registration:
            flash("No signup found for that scan code in this event.", "error")
    waiver_ctx = None
    if registration:
        from .waiver_routes import get_required_waiver_status

        status, waiver = get_required_waiver_status(event.track_id, registration.user_id, event.id)
        waiver_ctx = {"status": status, "waiver": waiver}
    track_class = None
    if registration:
        track_class = _get_or_create_track_driver_class(event.track_id, registration.user_id)
        db.session.commit()
    return render_template(
        "employee/inspection_lookup.html",
        event=event,
        code=code,
        registration=registration,
        waiver_ctx=waiver_ctx,
        track_class=track_class,
    )


@employee_bp.route("/events/<int:event_id>/inspections/<int:registration_id>", methods=["GET", "POST"])
@login_required
def inspect_registration(event_id, registration_id):
    guard = require_employee()
    if guard:
        return guard
    registration = _load_registration_for_track(event_id, registration_id)
    waiver_state, _ = event_waiver_status(
        registration.event, registration.user_id,
        lock=request.method == "POST", replacement_only=True,
    )
    if waiver_state == "missing":
        flash("The driver must sign the new event waiver before inspection.", "error")
        return redirect(url_for("employee.inspection_lookup", event_id=event_id, code=registration.checkin_code))
    rules = InspectionRule.query.filter_by(track_id=active_track_id(), active=True).order_by(InspectionRule.sort_order.asc(), InspectionRule.id.asc()).all()
    if not rules:
        flash("An active inspection checklist is required before inspecting cars.", "error")
        if request.args.get("return_to") == "hub":
            return redirect(
                url_for(
                    "employee.inspections_hub",
                    event_id=event_id,
                    **({"scanner": 1} if request.args.get("scanner") == "1" else {}),
                )
            )
        return redirect(url_for("employee.event_detail", event_id=event_id, view="inspect"))

    inspection = Inspection.query.filter_by(event_registration_id=registration.id).first()
    form = InspectionForm(obj=inspection)
    existing_map = {item.inspection_rule_id: item.checked for item in inspection.items} if inspection else {}

    if request.method == "POST" and form.validate_on_submit():
        if not inspection:
            inspector_id = current_user.id if current_user.account_type == "employee" else Employee.query.filter_by(track_id=active_track_id()).first().id
            inspection = Inspection(event_registration_id=registration.id, inspected_by_employee_id=inspector_id)
            db.session.add(inspection)
            db.session.flush()
        for rule in rules:
            checked = request.form.get(f"rule_{rule.id}") == "on"
            item = InspectionItem.query.filter_by(inspection_id=inspection.id, inspection_rule_id=rule.id).first()
            if not item:
                item = InspectionItem(inspection_id=inspection.id, inspection_rule_id=rule.id, checked=checked)
                db.session.add(item)
            else:
                item.checked = checked
        inspection.passed = all(request.form.get(f"rule_{rule.id}") == "on" for rule in rules)
        inspection.notes = form.notes.data.strip() if form.notes.data else None
        db.session.commit()
        flash("Inspection saved.", "success")
        if request.args.get("return_to") == "hub":
            return redirect(
                url_for(
                    "employee.inspections_hub",
                    event_id=event_id,
                    **({"scanner": 1} if request.args.get("scanner") == "1" else {}),
                )
            )
        return redirect(url_for("employee.participants", event_id=event_id))

    track_class = _get_or_create_track_driver_class(registration.event.track_id, registration.user_id)
    db.session.commit()
    return render_template(
        "employee/inspection_form.html",
        registration=registration,
        event=registration.event,
        track_class=track_class,
        rules=rules,
        existing_map=existing_map,
        form=form,
        inspection=inspection,
        return_to=request.args.get("return_to"),
        scanner_active=request.args.get("scanner") == "1",
    )
