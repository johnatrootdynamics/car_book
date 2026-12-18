"""Gate lookups and admissions stay within the selected event and calendar day."""

from datetime import timedelta
import unittest

from flask_login import current_user

from racetrack import csrf
from racetrack.employee_routes import employee_bp
from racetrack.mobile_api import _access_token, mobile_api_bp
from racetrack.models import Car, DriverTicketOrder, Employee, Event, EventRegistration, SpectatorOrder, SpectatorOrderItem, Track, User, db
from racetrack.security import credential_fingerprint
from racetrack.services.demo_data_service import create_demo_track
from racetrack.services.rental_calendar_service import rental_today
from test_browser_privacy import PageMarkup, make_privacy_test_app


class GateScannerTest(unittest.TestCase):
    api = "/api/v1/mobile/staff/tickets"
    web = "/employee/tickets/verify"
    origin = "https://localhost"

    def setUp(self):
        self.app = make_privacy_test_app()
        self.app.register_blueprint(employee_bp)
        self.app.register_blueprint(mobile_api_bp)
        csrf.exempt(mobile_api_bp)
        self.client = self.app.test_client()

        @self.app.context_processor
        def office_role():
            return {"is_office_staff": getattr(current_user, "role", None) == "office_staff"}

        with self.app.app_context():
            self.today = rental_today()
            demo = create_demo_track(today=self.today)
            staff = Employee.query.filter_by(email=demo["office_email"]).one()
            staff.role = "track_staff"
            track = demo["track"]
            foreign = Track(name="Foreign gate test", city="Albany", state="NY")
            db.session.add(foreign)
            db.session.flush()
            self.events = {}
            self.item_ids = {}
            for key, name, offset, track_id in (
                ("today", "Morning gate", 0, track.id),
                ("other", "Evening gate", 0, track.id),
                ("old", "Past gate", -1, track.id),
                ("future", "Future gate", 1, track.id),
                ("foreign", "Foreign gate", 0, foreign.id),
            ):
                event = Event(event_name=name, track_id=track_id, event_date=self.today + timedelta(days=offset))
                order = SpectatorOrder(order_number="GATE-" + key.upper(), guest_full_name="Taylor Gate",
                                       payment_method="other", payment_status="paid")
                db.session.add_all([event, order])
                db.session.flush()
                item = SpectatorOrderItem(event_id=event.id, order_id=order.id, ticket_type_name="General admission",
                                          unit_price_cents=0, qr_code="TKT-GATE-" + key.upper())
                db.session.add(item)
                db.session.flush()
                self.events[key] = event.id
                self.item_ids[key] = item.id

            driver = User.query.filter_by(email=demo["driver_email"]).one()
            car = Car.query.filter_by(user_id=driver.id).first()
            driver.first_name, driver.last_name = "Taylor", "Driver"
            driver.static_qr_code = "DRV-GATE-TAYLOR"
            registration = EventRegistration(event_id=self.events["today"], user_id=driver.id, car_id=car.id,
                                             checkin_code="DRT-GATE-TODAY")
            db.session.add(registration)
            db.session.add(DriverTicketOrder(event_id=self.events["today"], user_id=driver.id, car_id=car.id,
                                             payment_method="other", payment_status="paid"))
            vendor = SpectatorOrder(order_number="GATE-VENDOR", vendor_business_name="Taylor Catering",
                                    payment_method="other", payment_status="paid")
            db.session.add(vendor)
            db.session.flush()
            db.session.add(SpectatorOrderItem(event_id=self.events["today"], order_id=vendor.id, ticket_category="vendor",
                                             ticket_type_name="Vendor admission", unit_price_cents=0, qr_code="TKT-GATE-VENDOR"))
            db.session.commit()
            self.headers = {"Authorization": f"Bearer {_access_token(staff)}"}
            self.browser_account = {"_user_id": staff.get_id(), "credential_version": credential_fingerprint(staff)}
            self.registration_id = registration.id

    def post(self, path, **data):
        return self.client.post(self.api + path, json=data, headers=self.headers)

    def test_today_picker_lookup_and_admission_are_event_scoped(self):
        options = self.client.get(self.api + "/events", headers=self.headers).json
        ids = {event["id"] for event in options["events"]}
        self.assertTrue({self.events["today"], self.events["other"]}.issubset(ids))
        self.assertTrue(ids.isdisjoint(self.events[key] for key in ("old", "future", "foreign")))
        self.assertEqual(self.post("/lookup", query="Taylor").json["error"], "select_event")
        self.assertEqual(self.post("/lookup", event_id=self.events["future"], query="Taylor").json["error"], "event_not_today")

        scoped = self.post("/lookup", event_id=self.events["today"], query="Taylor").json["results"]
        self.assertEqual({row["kind"] for row in scoped}, {"driver", "spectator", "vendor"})
        self.assertEqual({row["event"]["id"] for row in scoped}, {self.events["today"]})
        static = self.post("/lookup", event_id=self.events["today"], query="DRV-GATE-TAYLOR").json
        self.assertEqual(static["results"][0]["code"], "DRT-GATE-TODAY")
        wrong = self.post("/lookup", event_id=self.events["today"], query="https://www.trackops.tech/employee/tickets/verify?code=TKT-GATE-OTHER")
        self.assertEqual(wrong.json["error"], "wrong_event")
        foreign = self.post("/lookup", event_id=self.events["today"], query="TKT-GATE-FOREIGN")
        self.assertEqual(foreign.json["error"], "ticket_not_found")
        self.assertEqual(self.post("/TKT-GATE-OTHER/check-in", event_id=self.events["today"]).status_code, 404)
        self.assertEqual(self.post("/TKT-GATE-TODAY/check-in").json["error"], "select_event")
        self.assertEqual(self.post("/TKT-GATE-OLD/check-in", event_id=self.events["old"], history=True).json["error"], "event_not_today")
        for code in ("TKT-GATE-TODAY", "TKT-GATE-VENDOR", "DRT-GATE-TODAY"):
            path = f"/{code}/check-in"
            self.assertEqual(self.post(path, event_id=self.events["today"]).json["ticket"]["state"], "used")
            self.assertEqual(self.post(path, event_id=self.events["today"]).json["error"], "ticket_already_used")

    def test_history_never_admits_and_qr_link_waits_for_event_selection(self):
        history = self.post("/history", query="Taylor Gate").json["results"]
        self.assertEqual([ticket["code"] for ticket in history], ["TKT-GATE-OLD"])
        self.assertEqual(self.post("/history", query="Taylor", date=self.today.isoformat()).status_code, 400)
        self.assertEqual(self.post("/history", query="Taylor", event_id=self.events["future"]).status_code, 409)
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(self.browser_account)
        landing = self.client.get(self.web, base_url=self.origin, query_string={"code": "TKT-GATE-TODAY"})
        self.assertIn(b"Select an event", landing.data)
        self.assertIn(b'name="code" value="TKT-GATE-TODAY"', landing.data)
        self.assertNotIn(b'data-ticket-qr-form', landing.data)
        self.assertNotIn(b'Future gate', landing.data)

        current = self.client.get(self.web, base_url=self.origin,
                                  query_string={"event_id": self.events["today"], "code": "TKT-GATE-TODAY", "scanner": 1})
        self.assertIn(b"Verify and check in guest", current.data)
        self.assertIn(b'data-scanner-active="1"', current.data)
        token = PageMarkup(current.get_data(as_text=True)).csrf_token

        historical = self.client.get(self.web, base_url=self.origin,
                                     query_string={"history": 1, "code": "TKT-GATE-OLD", "event_id": self.events["old"]})
        self.assertIn(b'Taylor Gate', historical.data)
        self.assertNotIn(b'data-ticket-qr-form', historical.data)
        self.assertNotIn(b'Verify and check in', historical.data)

        for key in ("old", "today"):
            path = f"/employee/events/{self.events[key]}/tickets/{self.item_ids[key]}/checkin"
            result = self.client.post(path, base_url=self.origin, headers={"Referer": self.origin + self.web},
                                      data={"csrf_token": token, "scanner_active": "1"})
            self.assertEqual(result.status_code, 302)
            if key == "today":
                self.assertIn(f"event_id={self.events['today']}", result.location)
                self.assertIn("scanner=1", result.location)
        with self.app.app_context():
            self.assertIsNone(db.session.get(SpectatorOrderItem, self.item_ids["old"]).checked_in_at)
            self.assertIsNotNone(db.session.get(SpectatorOrderItem, self.item_ids["today"]).checked_in_at)
