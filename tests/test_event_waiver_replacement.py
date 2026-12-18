"""Event waiver replacement keeps historical signatures out of eligibility."""

from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask_login import current_user
from requests import HTTPError, Response

from racetrack import csrf
from racetrack.employee_routes import employee_bp
from racetrack.mobile_api import _access_token, mobile_api_bp
from racetrack.models import (
    Car, DriverTicketOrder, DriverWaiver, Employee, Event, EventRegistration, Inspection,
    Track, TrackWaiverTemplate, User, db,
)
from racetrack.scanner_api import _driver_eligibility
from racetrack.security import credential_fingerprint
from racetrack.services.demo_data_service import create_demo_track
from racetrack.services.rental_calendar_service import rental_today
from racetrack.services.waiver_service import get_required_waiver_status
from test_browser_privacy import PageMarkup, make_privacy_test_app


class EventWaiverReplacementTest(unittest.TestCase):
    api = "/api/v1/mobile"
    origin = "https://localhost"

    def setUp(self):
        app = make_privacy_test_app()
        csrf.exempt(mobile_api_bp)
        app.register_blueprint(mobile_api_bp)
        app.register_blueprint(employee_bp)
        csrf.exempt(app.view_functions["waiver.boldsign_webhook"])

        @app.context_processor
        def office_role():
            return {"is_office_staff": getattr(current_user, "role", None) == "office_staff"}

        self.app = app
        self.client = app.test_client()
        with app.app_context():
            today = rental_today()
            demo = create_demo_track(today=today)
            track = demo["track"]
            employee = Employee.query.filter_by(email=demo["office_email"]).one()
            field_staff = Employee(
                track_id=track.id, role="track_staff", full_name="Track staff",
                email="track-waiver-tests@example.com", password_hash=employee.password_hash,
            )
            driver, second = User.query.order_by(User.id).limit(2).all()
            car = Car.query.filter_by(user_id=driver.id).one()
            other = Track(name="Another track", city="Albany", state="NY")
            db.session.add_all([field_staff, other])
            db.session.flush()
            old = TrackWaiverTemplate(track_id=track.id, title="Original waiver", boldsign_template_id="original")
            new = TrackWaiverTemplate(track_id=track.id, title="Replacement waiver", boldsign_template_id="replacement")
            foreign = TrackWaiverTemplate(track_id=other.id, title="Foreign waiver", boldsign_template_id="foreign")
            db.session.add_all([old, new, foreign])
            db.session.flush()
            event = Event(track_id=track.id, waiver_template_id=old.id,
                          event_name="Waiver replacement test", event_date=today + timedelta(days=21))
            other_event = Event(track_id=track.id, waiver_template_id=old.id,
                                event_name="Separate track day", event_date=today + timedelta(days=22))
            db.session.add_all([event, other_event])
            db.session.flush()

            reg = EventRegistration(event_id=event.id, user_id=driver.id, car_id=car.id, checkin_code="DRT-WAIVER-OLD")
            second_car = Car.query.filter_by(user_id=second.id).one()
            second_reg = EventRegistration(
                event_id=event.id, user_id=second.id, car_id=second_car.id,
                checkin_code="DRT-WAIVER-CHECKED-IN", checked_in_at=datetime.utcnow(), checked_in_by_employee_id=employee.id,
            )
            db.session.add_all([reg, second_reg])
            db.session.flush()
            db.session.add(Inspection(event_registration_id=second_reg.id, inspected_by_employee_id=employee.id, passed=True))
            for registration in (reg, second_reg):
                db.session.add(DriverTicketOrder(
                    event_id=event.id, user_id=registration.user_id, car_id=registration.car_id,
                    payment_method="other", payment_status="paid", status="recorded",
                ))
            completed = self._waiver(track.id, driver.id, old.id, event.id, "old-document")
            earlier_replacement = self._waiver(track.id, driver.id, new.id, event.id, "past-replacement")
            second_signed = self._waiver(track.id, second.id, old.id, event.id, "second-signed")
            unrelated = self._waiver(track.id, driver.id, old.id, other_event.id, "other-event")
            track_wide = self._waiver(track.id, driver.id, new.id, None, "track-wide")
            db.session.flush()
            self.track_id, self.event_id, self.other_event_id = track.id, event.id, other_event.id
            self.old_template, self.new_template, self.foreign_template = old.id, new.id, foreign.id
            self.driver_id, self.second_id = driver.id, second.id
            self.old_waivers = [completed.id, earlier_replacement.id, second_signed.id]
            self.other_waivers = [unrelated.id, track_wide.id]
            self.reg_id, self.checked_id = reg.id, second_reg.id
            self.checked_at = second_reg.checked_in_at
            self.headers = {
                key: {"Authorization": f"Bearer {_access_token(account)}"}
                for key, account in {"office": employee, "staff": field_staff, "driver": driver}.items()
            }
            self.browser_accounts = {
                key: {"_user_id": account.get_id(), "credential_version": credential_fingerprint(account)}
                for key, account in {"office": employee, "driver": driver}.items()
            }
            db.session.commit()

    @staticmethod
    def _waiver(track_id, driver_id, template_id, event_id, document):
        waiver = DriverWaiver(
            track_id=track_id, driver_id=driver_id, waiver_template_id=template_id, event_id=event_id,
            status="signed", signed_at=datetime.utcnow(), boldsign_document_id=document,
            signed_pdf_url="https://example.com/signed.pdf", signing_url="https://example.com/sign",
        )
        db.session.add(waiver)
        return waiver

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def replace(self, template, *, role="office", revision=0, confirm=True):
        return self.client.patch(
            f"{self.api}/staff/events/{self.event_id}/operations/waiver", headers=self.headers[role],
            json={"waiver_id": template, "waiver_revision": revision, "confirm_waiver_reset": confirm},
        )

    def browser_login(self, role):
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(self.browser_accounts[role])

    def browser_post(self, path, token, **data):
        return self.client.post(path, base_url=self.origin, data={"csrf_token": token, **data},
                                headers={"Referer": self.origin + path})

    def test_replacement_requires_office_access_same_track_confirmation_and_current_revision(self):
        self.assertEqual(self.replace(self.new_template, role="staff").status_code, 403)
        self.assertEqual(self.replace(self.foreign_template).json["error"], "invalid_waiver")
        self.assertEqual(self.replace(self.new_template, confirm=False).json["error"], "confirmation_required")
        unchanged = self.replace(self.old_template)
        self.assertEqual(unchanged.json["general"]["waiver"]["revision"], 0)
        with self.app.app_context():
            self.assertEqual(db.session.get(DriverWaiver, self.old_waivers[0]).status, "signed")

        changed = self.replace(self.new_template)
        self.assertEqual(changed.json["general"]["waiver"]["current_id"], self.new_template)
        self.assertEqual(changed.json["general"]["waiver"]["revision"], 1)
        self.assertEqual(self.replace(self.old_template).status_code, 409)
        with self.app.app_context():
            for waiver_id in self.old_waivers:
                old = db.session.get(DriverWaiver, waiver_id)
                self.assertEqual(old.status, "voided")
                self.assertIsNone(old.signing_url)
                self.assertIsNotNone(old.signed_at)
                self.assertEqual(old.signed_pdf_url, "https://example.com/signed.pdf")
            for waiver_id in self.other_waivers:
                self.assertEqual(db.session.get(DriverWaiver, waiver_id).status, "signed")
            self.assertEqual(get_required_waiver_status(self.track_id, self.driver_id, self.other_event_id)[0], "signed")
            self.assertEqual(get_required_waiver_status(self.track_id, self.driver_id, self.event_id)[0], "missing")
            self.assertEqual(DriverWaiver.query.filter_by(event_id=self.event_id, status="not_sent").count(), 2)
        self.assertEqual(self.replace(self.old_template, revision=1).status_code, 200)
        with self.app.app_context():
            state, waiver = get_required_waiver_status(self.track_id, self.driver_id, self.event_id)
            self.assertEqual((state, waiver.status, waiver.waiver_template_id), ("missing", "not_sent", self.old_template))
            self.assertNotIn(waiver.id, self.old_waivers)

    @patch("racetrack.waiver_routes.verify_webhook_signature_details", return_value=(True, "verified"))
    @patch("racetrack.waiver_routes.get_embedded_signing_link")
    @patch("racetrack.waiver_routes.send_waiver_from_template", return_value={"documentId": "new-document"})
    def test_old_signing_links_and_webhooks_cannot_satisfy_new_requirement(self, send, embed, _verify):
        self.assertEqual(self.replace(self.new_template).status_code, 200)
        self.browser_login("driver")
        old = self.client.get(f"/driver/waivers/{self.old_waivers[0]}/sign", base_url=self.origin)
        self.assertTrue(old.location.endswith("/driver/waivers"))
        embed.assert_not_called()
        late = self.client.post("/webhooks/boldsign", json={"eventType": "Completed", "documentId": "old-document"})
        self.assertEqual(late.json["status"], "voided")

        driver_event = self.client.get(f"{self.api}/driver/events/{self.event_id}", headers=self.headers["driver"])
        self.assertEqual(driver_event.json["event"]["waiver_status"], "missing")
        rejected = self.client.post(
            f"{self.api}/staff/events/{self.event_id}/participants/{self.reg_id}/check-in",
            headers=self.headers["staff"],
        )
        self.assertEqual(rejected.json["error"], "waiver_required")

        page = self.client.get(f"/user/events/{self.event_id}/my-event", base_url=self.origin)
        self.assertIn(b"Sign waiver", page.data)
        token = PageMarkup(page.get_data(as_text=True)).csrf_token
        self.browser_post(f"/driver/waivers/{self.old_template}/send", token, event_id=self.event_id)
        send.assert_not_called()
        sent = self.browser_post(f"/driver/waivers/{self.new_template}/send", token, event_id=self.event_id)
        self.assertTrue(sent.location.endswith("/sign"))
        self.assertEqual(send.call_args.args[0], "replacement")
        accepted = self.client.post("/webhooks/boldsign", json={"eventType": "Completed", "documentId": "new-document"})
        self.assertEqual(accepted.json["status"], "signed")
        checkin = self.client.post(f"{self.api}/staff/events/{self.event_id}/participants/{self.reg_id}/check-in",
                                   headers=self.headers["staff"])
        self.assertEqual(checkin.status_code, 200, checkin.json)

    def test_web_confirmation_replaces_waiver_and_blocks_rfid_for_already_checked_in_driver(self):
        self.browser_login("office")
        general = f"/employee/events/{self.event_id}?view=general"
        page = self.client.get(general, base_url=self.origin)
        self.assertIn(b"void all previously signed waivers for this event", page.data)
        self.assertIn(b"Replacement waiver", page.data)
        self.assertNotIn(b"Foreign waiver", page.data)
        token = PageMarkup(page.get_data(as_text=True)).csrf_token
        with self.app.app_context():
            event_date = db.session.get(Event, self.event_id).event_date.isoformat()
        edited = self.browser_post(
            f"/employee/events/{self.event_id}/edit", token, event_name="Updated event name",
            event_date=event_date, event_start_time="09:00", event_end_time="15:00", track_layout_id=0,
            driver_price=0, spectator_price=0, vendor_price=0, driver_capacity=0,
            spectator_capacity=0, vendor_capacity=0, waiver_template_id="replacement",
        )
        self.assertEqual(edited.status_code, 302)
        target = f"/employee/events/{self.event_id}/waiver"
        self.browser_post(target, token, waiver_id=self.new_template, waiver_revision=0)
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            self.assertEqual(event.event_name, "Updated event name")
            self.assertEqual((event.waiver_revision, event.waiver_template_id), (0, self.old_template))
        done = self.browser_post(target, token, waiver_id=self.new_template, waiver_revision=0, confirm_waiver_reset=1)
        self.assertIn("#event-waiver", done.location)
        with self.app.app_context():
            reg = db.session.get(EventRegistration, self.checked_id)
            tag = SimpleNamespace(car=reg.car, car_id=reg.car_id)
            self.assertEqual(reg.checked_in_at, self.checked_at)
            self.assertEqual(_driver_eligibility(reg.event, tag), (False, "Driver must sign the new event waiver"))
            replacement = DriverWaiver.query.filter_by(
                event_id=self.event_id, driver_id=self.second_id, waiver_template_id=self.new_template,
                status="not_sent",
            ).one()
            replacement.status = "signed"
            db.session.commit()
            self.assertEqual(_driver_eligibility(reg.event, tag), (True, None))

    @patch("racetrack.waiver_routes.get_document_status")
    @patch("racetrack.waiver_routes.get_embedded_signing_link")
    @patch("racetrack.waiver_routes.send_waiver_from_template", return_value={"documentId": "mobile-document"})
    def test_native_signing_reuses_owned_document_and_verifies_provider_completion(self, send, embed, status):
        self.assertEqual(self.replace(self.new_template).status_code, 200)
        start = f"{self.api}/driver/events/{self.event_id}/waiver/signing"
        headers = self.headers["driver"]
        missing = self.client.post(f"{self.api}/driver/events/{self.other_event_id}/waiver/signing", headers=headers)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(self.client.post(start, headers=self.headers["staff"]).status_code, 403)
        send.assert_not_called()

        provider_response = Response()
        provider_response.status_code = 404
        link = {"signLink": "https://app.boldsign.com/document/sign/?test-document"}
        embed.side_effect = [HTTPError(response=provider_response), link, link]
        started = self.client.post(start, headers=headers)
        self.assertEqual((started.status_code, started.json["status"]), (202, "preparing"))
        pending = self.client.post(start, headers=headers)
        self.assertEqual((pending.status_code, pending.json["status"]), (202, "preparing"))
        ready = self.client.post(start, headers=headers)
        self.assertEqual(ready.status_code, 200, ready.json)
        self.assertIn("no-store", ready.headers["Cache-Control"])
        self.assertEqual(ready.json["signing_url"], link["signLink"])
        self.assertEqual(ready.json["return_url"], embed.call_args.kwargs["redirect_url"])
        repeated = self.client.post(start, headers=headers)
        self.assertEqual(repeated.json["waiver_id"], ready.json["waiver_id"])
        send.assert_called_once()
        send_args = send.call_args.args
        self.assertEqual(send_args[0], "replacement")
        self.assertEqual(send_args[2], embed.call_args.args[1])

        confirm = f"{self.api}/driver/events/{self.event_id}/waiver/{ready.json['waiver_id']}/confirm"
        status.side_effect = [({"status": "Sent"}, "Sent"), ({"status": "Completed"}, "Completed")]
        self.assertEqual(self.client.post(confirm, headers=headers, json={"status": "signed"}).json["status"], "sent")
        self.assertEqual(self.client.post(confirm, headers=headers).json["status"], "signed")
        updated = self.client.get(f"{self.api}/driver/events/{self.event_id}", headers=headers)
        self.assertEqual(updated.json["event"]["waiver_status"], "signed")
        self.assertEqual(self.client.post(start, headers=headers).json["status"], "signed")

        self.assertEqual(self.replace(self.old_template, revision=1).status_code, 200)
        self.assertEqual(self.client.post(confirm, headers=headers).status_code, 409)
        self.assertEqual(status.call_count, 2)
