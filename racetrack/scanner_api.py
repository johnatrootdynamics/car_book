import hashlib
import secrets
from datetime import datetime, timedelta
from datetime import timezone

from flask import Blueprint, current_app, jsonify, request
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from .models import (
    DriverTicketOrder, Event, EventRegistration, Inspection, RfidTag,
    ScannerDevice, ScannerObservation, TrackCarStatus, Track,
    db,
)
from .services.waiver_service import event_waiver_status
from .services.payment_service import payment_is_confirmed
from .services.rental_service import confirmed_private_rental
from .services.run_service import AUTO_EXIT_SECONDS, enter_run, exit_run, expire_stale_track_states
from .services.track_time import event_end_utc, track_timezone


scanner_api_bp = Blueprint("scanner_api", __name__, url_prefix="/api/v1/scanners")


def normalize_epc(value):
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


def _token_serializer():
    return URLSafeSerializer(current_app.config["SECRET_KEY"], salt="scanner-device-v1")


def _registration_token(device):
    return _token_serializer().dumps([device.device_uuid, device.poll_token_hash])


def _device_from_bearer():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    token = header[7:].strip()
    try:
        payload = _token_serializer().loads(token)
    except BadSignature:
        return None
    if isinstance(payload, str):
        # Existing agents keep their legacy token until the scanner is paired again.
        device_uuid, token_hash = payload, None
    elif isinstance(payload, list) and len(payload) == 2 and isinstance(payload[0], str):
        device_uuid, token_hash = payload[0], hashlib.sha256(token.encode()).hexdigest()
    else:
        return None
    return ScannerDevice.query.filter_by(
        device_uuid=device_uuid, status="active", api_token_hash=token_hash
    ).with_for_update().first()


def _parse_datetime(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except (TypeError, ValueError):
        return None


def _event_for_observation(track_id, observed_at):
    local_observed_at = observed_at.replace(tzinfo=timezone.utc).astimezone(track_timezone())
    events = Event.query.filter_by(
        track_id=track_id, event_date=local_observed_at.date()
    ).order_by(Event.id.asc()).all()
    observed_time = local_observed_at.time().replace(tzinfo=None)
    matching = [
        event for event in events
        if (event.event_start_time is None or event.event_start_time <= observed_time)
        and observed_at < event_end_utc(event)
    ]
    timed_matches = [
        event for event in matching
        if event.event_start_time and event.event_end_time
    ]
    if timed_matches:
        return max(timed_matches, key=lambda event: event.event_start_time or datetime.min.time())
    if len(matching) == 1:
        return matching[0]
    return None


def _driver_eligibility(event, tag):
    if not event:
        return False, "Outside configured event hours"
    registration = EventRegistration.query.filter_by(
        event_id=event.id, user_id=tag.car.user_id, car_id=tag.car_id
    ).first()
    if not registration:
        return False, "Driver is not registered for this event"
    issues = []
    if event.event_type == "private":
        if not confirmed_private_rental(event):
            issues.append("Private day booking is not confirmed")
    else:
        ticket = DriverTicketOrder.query.filter_by(
            event_id=event.id, user_id=tag.car.user_id, car_id=tag.car_id
        ).order_by(DriverTicketOrder.created_at.desc()).first()
        if not ticket or not payment_is_confirmed(
            ticket.payment_status, ticket.payment_method,
            ticket.amount_cents, ticket.provider_transaction_id,
        ):
            issues.append("Driver ticket is not paid" if ticket else "Driver ticket is missing")
    waiver_state, _ = event_waiver_status(
        event, registration.user_id, lock=True, replacement_only=event.event_type != "private",
    )
    if waiver_state == "missing":
        issues.append("Driver must sign the new event waiver" if event.waiver_revision else "Driver must sign the event waiver")
    if not registration.checked_in_at:
        issues.append("Driver has not checked in")
    inspection = Inspection.query.filter_by(event_registration_id=registration.id).first()
    if not inspection or not inspection.passed:
        issues.append("Event inspection has not been passed")
    return not issues, "; ".join(issues) or None


@scanner_api_bp.post("/registration/start")
def registration_start():
    data = request.get_json(silent=True) or {}
    device_uuid = str(data.get("device_uuid") or "").strip()
    pairing_code = str(data.get("pairing_code") or "").strip().upper()
    if len(device_uuid) < 12 or len(pairing_code) < 6:
        return jsonify(error="device_uuid and a pairing code of at least 6 characters are required"), 400

    device = ScannerDevice.query.filter_by(device_uuid=device_uuid).first()
    if device and device.status == "active":
        return jsonify(status="registered"), 409
    if not device:
        device = ScannerDevice(device_uuid=device_uuid)
        db.session.add(device)
    poll_token = secrets.token_urlsafe(32)
    device.status = "pending"
    device.pairing_code_hash = generate_password_hash(pairing_code)
    device.pairing_expires_at = datetime.utcnow() + timedelta(minutes=20)
    device.poll_token_hash = hashlib.sha256(poll_token.encode()).hexdigest()
    device.api_token_hash = hashlib.sha256(_registration_token(device).encode()).hexdigest()
    device.software_version = str(data.get("software_version") or "")[:60] or None
    db.session.commit()
    return jsonify(status="pending", poll_token=poll_token, expires_at=device.pairing_expires_at.isoformat() + "Z")


@scanner_api_bp.get("/registration/<device_uuid>/status")
def registration_status(device_uuid):
    device = ScannerDevice.query.filter_by(device_uuid=device_uuid).first()
    supplied = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    digest = hashlib.sha256(supplied.encode()).hexdigest() if supplied else ""
    if not device or not secrets.compare_digest(device.poll_token_hash or "", digest):
        return jsonify(error="invalid registration credentials"), 401
    if device.status != "active":
        return jsonify(status=device.status)
    return jsonify(
        status="registered",
        device_token=_registration_token(device) if device.api_token_hash else _token_serializer().dumps(device.device_uuid),
        scanner={"name": device.name, "role": device.role, "track_id": device.track_id},
    )


@scanner_api_bp.post("/heartbeat")
def heartbeat():
    device = _device_from_bearer()
    if not device:
        return jsonify(error="invalid scanner token"), 401
    data = request.get_json(silent=True) or {}
    device.last_seen_at = datetime.utcnow()
    device.reader_connected = bool(data.get("reader_connected", False))
    device.software_version = str(data.get("software_version") or device.software_version or "")[:60] or None
    db.session.commit()
    if device.track_id:
        expire_stale_track_states(device.track_id)
    return jsonify(ok=True, scanner={"name": device.name, "role": device.role})


@scanner_api_bp.post("/observations")
def observations():
    device = _device_from_bearer()
    if not device:
        return jsonify(error="invalid scanner token"), 401
    received_at = datetime.utcnow()
    payload = request.get_json(silent=True)
    data = payload if isinstance(payload, dict) else {}
    rows = data.get("observations") if isinstance(data.get("observations"), list) else [data]
    rows = [row if isinstance(row, dict) else {} for row in rows[:250]]
    results = []
    # Apply delayed observations in timestamp order within each batch.
    batch = [(_parse_datetime(row.get("observed_at")), index, row) for index, row in enumerate(rows)]
    for observed_at, index, row in sorted(batch, key=lambda item: (item[0] or datetime.min, item[1])):
        event_uuid = str(row.get("event_id") or row.get("event_uuid") or "").strip()
        epc = normalize_epc(row.get("epc") or row.get("tag_value"))
        if not event_uuid or not epc or not observed_at:
            results.append((index, {"event_id": event_uuid, "status": "invalid"}))
            continue
        existing = ScannerObservation.query.filter_by(scanner_id=device.id, event_uuid=event_uuid).first()
        if existing:
            results.append((index, {"event_id": event_uuid, "status": "duplicate"}))
            continue
        tag = RfidTag.query.filter_by(epc=epc, status="active").first()
        result, reason = "accepted", None
        if not device.track_id:
            result, reason = "ignored", "scanner is not assigned to a track"
        elif device.role not in {"track_entrance", "track_exit"}:
            result, reason = "ignored", "scanner role is unassigned"
        elif not tag or not tag.car_id:
            result, reason = "unknown_tag", "tag is not activated to a car"
        observation = ScannerObservation(
            scanner_id=device.id, event_uuid=event_uuid, epc=epc, observed_at=observed_at,
            result=result, reason=reason, car_id=tag.car_id if tag else None,
        )
        db.session.add(observation)
        db.session.flush()
        if result == "accepted":
            track = Track.query.filter_by(id=device.track_id).populate_existing().with_for_update().one()
            desired_state = device.role == "track_entrance"
            event = _event_for_observation(track.id, observed_at) if desired_state else None
            outside_hours = desired_state and (not event or received_at >= event_end_utc(event))
            state = TrackCarStatus.query.filter_by(
                track_id=track.id, car_id=tag.car_id,
            ).with_for_update().first()
            if not state:
                state = TrackCarStatus(track_id=device.track_id, car_id=tag.car_id)
                db.session.add(state)
            if outside_hours:
                # Keep the denial on the scan even if a newer read already updated the car.
                result, reason = "denied", "Outside configured event hours"
                observation.result, observation.reason = result, reason
            if not state.changed_at or observed_at >= state.changed_at:
                if desired_state:
                    eligible, eligibility_reason = (
                        (False, reason) if outside_hours else _driver_eligibility(event, tag)
                    )
                    if state.is_on_track:
                        timeout_at = state.changed_at + timedelta(seconds=AUTO_EXIT_SECONDS)
                        if observed_at >= timeout_at:
                            exit_run(track.id, tag.car_id, timeout_at)
                        elif not eligible or state.event_id != event.id:
                            exit_run(track.id, tag.car_id, observed_at)
                    state.event_id = event.id if event else None
                    state.is_eligible = eligible
                    state.eligibility_reason = eligibility_reason
                    state.is_on_track = eligible
                    if eligible:
                        enter_run(track, event, tag.car, observed_at)
                    else:
                        result = "denied"
                        reason = eligibility_reason
                        observation.result = result
                        observation.reason = reason
                else:
                    state.is_on_track = False
                    exit_run(track.id, tag.car_id, observed_at)
                state.last_scanner_id = device.id
                state.last_observation_id = observation.id
                state.changed_at = observed_at
                db.session.flush()
        result_payload = {"event_id": event_uuid, "status": result}
        if reason:
            result_payload["reason"] = reason
        results.append((index, result_payload))
    device.last_seen_at = datetime.utcnow()
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error="observation conflict; retry the batch"), 409
    return jsonify(results=[result for _, result in sorted(results)])
