"""Exercise mobile rental discovery, checkout, and verified payment returns."""

from datetime import datetime, time, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from racetrack import csrf
from racetrack.mobile_api import _access_token, _local_today, mobile_api_bp
from racetrack.models import (
    Car, Employee, Event, EventRegistration, PrivateRentalBooking, PrivateRentalSlot,
    TrackPaymentMethod, User, db,
)
from racetrack.services.demo_data_service import create_demo_track
from test_browser_privacy import make_privacy_test_app


class MobilePrivateRentalsTest(unittest.TestCase):
    route = "/api/v1/mobile/driver/events"
    checkout = "/api/v1/mobile/driver/private-rentals"

    def setUp(self):
        self.app = make_privacy_test_app()
        csrf.exempt(mobile_api_bp)
        self.app.register_blueprint(mobile_api_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.today = _local_today()
            demo = create_demo_track(today=self.today)
            self.track_id = demo["track"].id
            driver = User.query.filter_by(email=demo["driver_email"]).one()
            staff = Employee.query.filter_by(email=demo["office_email"]).one()
            other = User.query.filter(User.id != driver.id).first()
            self.driver_ids = driver.id, other.id
            self.car_ids = tuple(Car.query.filter_by(user_id=user_id).first().id for user_id in self.driver_ids)
            self.driver_headers = {"Authorization": f"Bearer {_access_token(driver)}"}
            self.other_headers = {"Authorization": f"Bearer {_access_token(other)}"}
            self.staff_headers = {"Authorization": f"Bearer {_access_token(staff)}"}
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def slot(self, name, days, hour=9, active=True):
        slot = PrivateRentalSlot(
            track_id=self.track_id, name=name, slot_date=self.today + timedelta(days=days),
            start_time=time(hour), end_time=time(hour + 1), is_active=active,
            price_cents=12550, driver_limit=8,
        )
        db.session.add(slot)
        db.session.flush()
        return slot

    def book(self, slot, user_id, *, minutes=20, confirmed=False):
        car = Car.query.filter_by(user_id=user_id).first()
        event = None
        if confirmed:
            event = Event(
                track_id=self.track_id, event_date=slot.slot_date, event_name=slot.name,
                event_type="private", private_owner_user_id=user_id,
            )
        db.session.add(PrivateRentalBooking(
            slot_id=slot.id, user_id=user_id, car_id=car.id, event=event,
            expires_at=datetime.utcnow() + timedelta(minutes=minutes),
            status="confirmed" if confirmed else "pending",
            payment_status="paid" if confirmed else "pending",
        ))

    def test_driver_only_lists_open_slots_and_own_holds_in_schedule_order(self):
        own, other = self.driver_ids
        with self.app.app_context():
            later = self.slot("Later opening", 3)
            expired = self.slot("Expired hold is open", 1)
            held = self.slot("My checkout", 1, hour=13)
            self.book(expired, other, minutes=-20)
            self.book(held, own)
            self.book(self.slot("Someone else's hold", 2), other)
            self.book(self.slot("Someone else's private day", 4), other, confirmed=True)
            self.book(self.slot("My confirmed private day", 5), own, confirmed=True)
            self.slot("Yesterday", -1)
            self.slot("Unpublished", 6, active=False)
            expected = [(expired.id, "open"), (held.id, "held"), (later.id, "open")]
            db.session.commit()

        response = self.client.get(f"{self.route}/private-rentals", headers=self.driver_headers)
        self.assertEqual(response.status_code, 200)
        rentals = response.json["rentals"]
        self.assertEqual([(row["id"], row["status"]) for row in rentals], expected)
        self.assertEqual(rentals[0]["track"]["id"], self.track_id)
        self.assertEqual((rentals[0]["start_time"], rentals[0]["price"], rentals[0]["driver_limit"]), ("09:00", 125.50, 8))
        self.assertNotIn("booking", rentals[1])

        events = self.client.get(self.route, headers=self.driver_headers).json["events"]
        private_names = [event["name"] for event in events if event["type"] == "private"]
        self.assertEqual(private_names, ["My confirmed private day"])
        self.assertTrue(any(event["type"] == "public" for event in events))

    def test_rental_discovery_requires_a_driver_account(self):
        route = f"{self.route}/private-rentals"
        self.assertEqual(self.client.get(route).status_code, 401)
        self.assertEqual(self.client.get(route, headers=self.staff_headers).status_code, 403)

    @patch("racetrack.user_routes._safe_send_email")
    def test_free_rental_confirms_once_and_only_accepts_owned_vehicles(self, send_email):
        with self.app.app_context():
            slot = self.slot("Free testing slot", 1)
            slot.price_cents = 0
            slot_id = slot.id
            db.session.commit()

        route = f"{self.checkout}/slots/{slot_id}"
        car, other_car = self.car_ids
        checkout = {"car_id": car, "price_cents": 0, "payment_method": "other"}
        details = self.client.get(route, headers=self.driver_headers)
        self.assertEqual(details.status_code, 200)
        self.assertIn(car, [item["id"] for item in details.json["cars"]])
        self.assertNotIn(other_car, [item["id"] for item in details.json["cars"]])
        self.assertEqual(self.client.post(route, json=checkout).status_code, 401)
        self.assertEqual(self.client.post(route, headers=self.staff_headers, json=checkout).status_code, 403)
        wrong_car = self.client.post(route, headers=self.driver_headers, json={**checkout, "car_id": other_car})
        wrong_price = self.client.post(route, headers=self.driver_headers, json={**checkout, "price_cents": 100})
        self.assertEqual(wrong_car.status_code, 400)
        self.assertEqual(wrong_price.status_code, 409)

        created = self.client.post(route, headers=self.driver_headers, json=checkout)
        self.assertEqual(created.status_code, 201, created.json)
        booking = created.json["booking"]
        self.assertEqual(booking["status"], "confirmed")
        self.assertIsNone(created.json["checkout_url"])
        retried = self.client.post(route, headers=self.driver_headers, json=checkout)
        self.assertEqual(retried.status_code, 200)
        self.assertEqual(retried.json["booking"]["event_id"], booking["event_id"])
        self.assertEqual(self.client.get(route, headers=self.other_headers).status_code, 409)
        taken = self.client.post(route, headers=self.other_headers, json={**checkout, "car_id": other_car})
        self.assertEqual(taken.status_code, 409)
        status_route = f"{self.checkout}/bookings/{booking['id']}"
        self.assertEqual(self.client.get(status_route, headers=self.other_headers).status_code, 404)
        send_email.assert_called_once()
        with self.app.app_context():
            event = db.session.get(Event, booking["event_id"])
            registration = EventRegistration.query.filter_by(event_id=event.id).one()
            self.assertEqual(event.driver_capacity, 8)
            self.assertEqual(registration.car_id, car)
            self.assertEqual(PrivateRentalBooking.query.filter_by(slot_id=slot_id).count(), 1)

    def paid_slot(self, provider):
        with self.app.app_context():
            slot = self.slot(f"{provider} testing slot", 1)
            slot_id = slot.id
            db.session.add(TrackPaymentMethod(
                track_id=self.track_id, provider=provider, mode="test",
                test_public_key="test-client", test_secret_key="test-key", test_webhook_secret="test-webhook",
            ))
            db.session.commit()
        return f"{self.checkout}/slots/{slot_id}"

    @patch("racetrack.user_routes._safe_send_email")
    @patch("racetrack.mobile_api.stripe.checkout.Session.retrieve")
    @patch("racetrack.user_routes.stripe.checkout.Session.create")
    def test_stripe_requires_verified_payment_and_resumes_same_session(self, create, retrieve, send_email):
        route = self.paid_slot("stripe")
        create.return_value = SimpleNamespace(id="cs_test_rental", url="https://checkout.stripe.com/testing")
        checkout = {"car_id": self.car_ids[0], "price_cents": 12550, "payment_method": "stripe"}
        started = self.client.post(route, headers=self.driver_headers, json=checkout)
        self.assertEqual(started.status_code, 201, started.json)
        booking = started.json["booking"]
        self.assertEqual(booking["status"], "pending")
        self.assertIsNone(booking["event_id"])
        self.assertEqual(create.call_args.kwargs["api_key"], "test-key")
        self.assertEqual(self.client.post(route, headers=self.driver_headers, json=checkout).json, started.json)
        create.assert_called_once()
        status = f"{self.checkout}/bookings/{booking['id']}"
        payment_return = urlsplit(create.call_args.kwargs["success_url"])
        callback = f"{payment_return.path}?{payment_return.query}"

        self.assertEqual(self.client.get(f"{payment_return.path}?checkout_token=forged").status_code, 401)
        self.assertEqual(self.client.get(callback.replace("{CHECKOUT_SESSION_ID}", "cs_wrong")).status_code, 302)
        callback = callback.replace("{CHECKOUT_SESSION_ID}", "cs_test_rental")
        self.assertEqual(self.client.get(f"{callback}&canceled=1").status_code, 302)
        retrieve.assert_not_called()
        retrieve.return_value = SimpleNamespace(
            payment_status="paid", currency="usd", amount_total=100, payment_intent="pi_rental",
        )
        self.assertEqual(self.client.get(callback).status_code, 302)
        self.assertEqual(self.client.get(status, headers=self.driver_headers).json["booking"]["status"], "pending")

        retrieve.return_value.amount_total = 12550
        callback_response = self.client.get(callback)
        self.assertEqual(callback_response.location, f"{started.json['return_url']}?booking_id={booking['id']}")
        confirmed = self.client.get(status, headers=self.driver_headers).json["booking"]
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertIsInstance(confirmed["event_id"], int)
        self.assertEqual(self.client.get(callback).status_code, 302)
        self.assertEqual(retrieve.call_count, 2)
        send_email.assert_called_once()

    @patch("racetrack.user_routes._safe_send_email")
    @patch("racetrack.user_routes.capture_paypal_order")
    @patch("racetrack.user_routes.create_paypal_order")
    def test_paypal_captures_the_matching_order_once(self, create, capture, send_email):
        route = self.paid_slot("paypal")
        create.return_value = {"id": "ORDER-TEST"}, "https://www.sandbox.paypal.com/checkoutnow"
        capture.return_value = {"purchase_units": [{"payments": {"captures": [{
            "id": "CAPTURE-TEST", "status": "COMPLETED", "amount": {"currency_code": "USD", "value": "125.50"},
        }]}}]}
        checkout = {"car_id": self.car_ids[0], "price_cents": 12550, "payment_method": "paypal"}
        started = self.client.post(route, headers=self.driver_headers, json=checkout)
        self.assertEqual(started.status_code, 201, started.json)
        booking = started.json["booking"]
        self.assertEqual(booking["status"], "pending")
        payment_return = urlsplit(create.call_args.args[4])
        callback = f"{payment_return.path}?{payment_return.query}&token=ORDER-TEST"
        self.assertEqual(self.client.get(f"{callback}&canceled=1").status_code, 302)
        capture.assert_not_called()
        self.assertEqual(self.client.get(callback).status_code, 302)
        self.assertEqual(self.client.get(callback).status_code, 302)
        capture.assert_called_once()
        self.assertEqual(capture.call_args.args[1:], ("ORDER-TEST", f"private-rental-capture-{booking['id']}"))
        status = f"{self.checkout}/bookings/{booking['id']}"
        self.assertEqual(self.client.get(status, headers=self.driver_headers).json["booking"]["status"], "confirmed")
        send_email.assert_called_once()
