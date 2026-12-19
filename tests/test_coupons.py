"""Coupon validation, checkout integration, and payment lifecycle regressions."""

from datetime import datetime, time, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from racetrack import csrf
from racetrack.admin_routes import admin_bp
from racetrack.employee_routes import employee_bp
from racetrack.mobile_api import _access_token, mobile_api_bp
from racetrack.models import (
    Car, CouponUse, DriverTicketOrder, Employee, EnterpriseAdmin, Event, PrivateRentalSlot,
    RfidTagOrder, RfidTagSettings, SpectatorOrder, SpectatorTicketType, Track, TrackPaymentMethod,
    User, VendorAccount, db,
)
from racetrack.security import credential_fingerprint
from racetrack.services.coupon_service import CouponError, CouponLine, coupon_quote
from racetrack.services.demo_data_service import create_demo_track
from racetrack.services.rental_calendar_service import rental_today
from racetrack.vendor_routes import vendor_bp
from test_browser_privacy import PageMarkup, make_privacy_test_app


class CouponCheckoutTest(unittest.TestCase):
    api = "/api/v1/mobile"
    origin = "https://localhost"

    def setUp(self):
        self.app = make_privacy_test_app()
        csrf.exempt(mobile_api_bp)
        self.app.register_blueprint(mobile_api_bp)
        self.app.register_blueprint(employee_bp)
        self.app.register_blueprint(admin_bp)
        self.app.register_blueprint(vendor_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            csrf.exempt(self.app.view_functions["user.stripe_webhook"])
            csrf.exempt(self.app.view_functions["user.paypal_webhook"])
            today = rental_today()
            demo = create_demo_track(today=today)
            track = demo["track"]
            other = Track(name="Another Raceway", city="Albany", state="NY")
            db.session.add(other)
            db.session.flush()
            office = Employee.query.filter_by(email=demo["office_email"]).one()
            track_staff = Employee(track_id=track.id, role="track_staff", full_name="Track Staff",
                                   email="staff@example.test", password_hash=office.password_hash)
            other_staff = Employee(track_id=other.id, role="office_staff", full_name="Office Staff",
                                   email="other@example.test", password_hash=office.password_hash)
            admin = EnterpriseAdmin(full_name="Store Administrator", email="admin@example.test",
                                    password_hash=office.password_hash)
            vendor = VendorAccount(full_name="Test Vendor", business_name="Race Food", email="vendor@example.test",
                                   phone="5551234567", business_address="2 Main Street, Albany, NY 12207",
                                   password_hash=office.password_hash)
            db.session.add_all([track_staff, other_staff, admin, vendor])
            users = User.query.order_by(User.id).limit(2).all()
            day = today + timedelta(days=10)
            event = Event(track_id=track.id, event_type="public", event_name="Coupon Day",
                          event_date=day, driver_price_cents=10000, spectator_price_cents=2000,
                          vendor_price_cents=4000)
            away = Event(track_id=other.id, event_type="public", event_name="Other Track Day",
                         event_date=day, driver_price_cents=10000)
            next_event = Event(track_id=track.id, event_type="public", event_name="Another Track Day",
                               event_date=day + timedelta(days=1), driver_price_cents=10000)
            slot = PrivateRentalSlot(track_id=track.id, name="Morning", slot_date=day + timedelta(days=3),
                                     start_time=time(9), end_time=time(10), price_cents=12550, driver_limit=6)
            db.session.add_all([event, away, next_event, slot, RfidTagSettings(id=1, price_cents=2500)])
            db.session.flush()
            spectator = SpectatorTicketType(event_id=event.id, ticket_category="spectator", name="Grandstand",
                                            price_cents=2000, is_active=True)
            vendor_ticket = SpectatorTicketType(event_id=event.id, ticket_category="vendor", name="Vendor pitch",
                                                price_cents=4000, is_active=True)
            db.session.add_all([spectator, vendor_ticket])
            db.session.flush()
            self.track_id, self.other_id = track.id, other.id
            self.event_id, self.away_id, self.next_id = event.id, away.id, next_event.id
            self.slot_id, self.spectator_id, self.vendor_id = slot.id, spectator.id, vendor_ticket.id
            self.accounts = {key: {"_user_id": user.get_id(), "credential_version": credential_fingerprint(user)}
                             for key, user in {"driver": users[0], "vendor": vendor, "office": office}.items()}
            self.headers = {key: {"Authorization": f"Bearer {_access_token(user)}"}
                            for key, user in {"office": office, "track": track_staff, "other": other_staff,
                                              "admin": admin, "driver": users[0], "second": users[1]}.items()}
            self.cars = [Car.query.filter_by(user_id=user.id).one().id for user in users]
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def enable_provider(self, provider):
        with self.app.app_context():
            db.session.add(TrackPaymentMethod(track_id=self.track_id, provider=provider, mode="test",
                                             test_public_key="client", test_secret_key="secret",
                                             test_webhook_secret="webhook"))
            db.session.commit()

    def coupon(self, code, products, percent=25, **limits):
        return self.client.post(f"{self.api}/settings/coupons", headers=self.headers["office"],
                                json=dict(code=code, products=products, percent=percent, **limits))

    def post(self, route, account="driver", **body):
        return self.client.post(self.api + route, headers=self.headers[account], json=body)

    def web_login(self, account):
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(self.accounts[account])

    def web_form(self, path):
        response = self.client.get(path, base_url=self.origin)
        self.assertEqual(response.status_code, 200)
        return PageMarkup(response.get_data(as_text=True)).csrf_token

    def web_post(self, path, token, **data):
        return self.client.post(path, base_url=self.origin, data=dict(csrf_token=token, **data),
                                headers={"Referer": self.origin + path})

    def test_office_dashboard_permission_scope_revocation_and_event_filter(self):
        self.web_login("office")
        self.assertIsNotNone(self.web_form("/employee/settings/coupons"))
        route = f"{self.api}/settings/coupons"
        self.assertEqual(self.client.get(route, headers=self.headers["track"]).status_code, 403)
        self.assertEqual(self.client.post(route, headers=self.headers["track"], json={
            "code": "BLOCKED", "products": ["driver"], "percent": 25,
        }).status_code, 403)
        self.assertEqual(self.coupon("store", ["rfid"]).status_code, 400)
        self.assertEqual(self.coupon("WRONG", ["driver"], event_id=self.away_id).status_code, 400)
        created = self.coupon("ONE-EVENT", ["driver"], event_id=self.event_id)
        self.assertEqual(created.status_code, 201, created.json)
        coupon_id = created.json["coupons"][0]["id"]
        self.assertEqual(self.coupon("one-event", ["driver"]).status_code, 400)
        self.assertEqual(self.client.get(route, headers=self.headers["other"]).json["coupons"], [])
        self.assertEqual(self.post(f"/settings/coupons/{coupon_id}/revoke", "other").status_code, 404)

        for event_id in (self.away_id, self.next_id):
            bad = self.post(f"/driver/events/{event_id}/checkout", coupon_preview=True, coupon_code="ONE-EVENT")
            self.assertEqual(bad.json["error"], "invalid_coupon")
        good = self.post(f"/driver/events/{self.event_id}/checkout", coupon_preview=True, coupon_code="one-event")
        self.assertEqual(good.json["coupon"]["total_cents"], 7500)
        self.assertEqual(self.post(f"/settings/coupons/{coupon_id}/revoke", "office").status_code, 200)
        gone = self.post(f"/driver/events/{self.event_id}/checkout", coupon_preview=True, coupon_code="ONE-EVENT")
        self.assertEqual(gone.json["error"], "invalid_coupon")

    @patch("racetrack.user_routes._safe_send_email")
    def test_web_full_discount_without_provider_and_per_customer_limit(self, email):
        self.assertEqual(self.coupon("FREE100", ["driver"], percent=100, per_customer=1).status_code, 201)
        self.web_login("driver")
        url = f"/user/events/{self.event_id}/driver-checkout"
        token = self.web_form(url)
        quote = self.client.post("/user/checkout/coupon", base_url=self.origin,
                                 headers={"Referer": self.origin + url, "X-CSRFToken": token},
                                 json=dict(kind="driver", id=self.event_id, code="free100"))
        self.assertEqual(quote.json["total_cents"], 0)
        submitted = self.web_post(url, token, car_id=self.cars[0], full_name="Driver Test",
                                  email="driver@example.com", phone="5551234567", payment_method="other",
                                  coupon_code="FREE100", coupon_total_cents=0)
        self.assertEqual(submitted.status_code, 302)
        with self.app.app_context():
            order = DriverTicketOrder.query.filter_by(event_id=self.event_id).one()
            self.assertEqual((order.amount_cents, order.payment_status), (0, "paid"))
            usage = CouponUse.query.filter_by(order_kind="driver", order_id=order.id).one()
            self.assertEqual(usage.discount_cents, 10000)
            self.assertIsNotNone(usage.used_at)
        email.assert_called_once()
        duplicate = self.post(f"/driver/events/{self.next_id}/checkout", coupon_preview=True, coupon_code="FREE100")
        self.assertEqual(duplicate.json["error"], "invalid_coupon")
        allowed = self.post(f"/driver/events/{self.next_id}/checkout", "second", coupon_preview=True, coupon_code="FREE100")
        self.assertEqual(allowed.status_code, 200)

    @patch("racetrack.user_routes._safe_send_email")
    @patch("racetrack.mobile_api.capture_paypal_order")
    @patch("racetrack.mobile_api.create_paypal_order")
    def test_paypal_reserves_last_use_and_records_only_verified_payment(self, create, capture, email):
        self.enable_provider("paypal")
        self.coupon("LASTONE", ["driver"], max_uses=1)
        route = f"/driver/events/{self.event_id}/checkout"
        create.return_value = {"id": "PAY-COUPON"}, "https://www.sandbox.paypal.com/checkoutnow"
        started = self.post(route, payment_method="paypal", car_id=self.cars[0], coupon_code="LASTONE")
        self.assertEqual(started.status_code, 201, started.json)
        self.assertEqual(create.call_args.args[1], 7500)
        blocked = self.post(route, "second", payment_method="paypal", car_id=self.cars[1], coupon_code="LASTONE")
        self.assertEqual(blocked.json["error"], "invalid_coupon")
        dashboard = self.client.get(f"{self.api}/settings/coupons", headers=self.headers["office"]).json
        self.assertEqual((dashboard["coupons"][0]["used"], dashboard["coupons"][0]["reserved"]), (0, 1))
        callback = urlsplit(create.call_args.args[4])
        capture.return_value = {"purchase_units": [{"payments": {"captures": [{
            "id": "CAPTURE-COUPON", "status": "COMPLETED", "amount": {"currency_code": "USD", "value": "75.00"},
        }]}}]}
        approval_url = f"{callback.path}?{callback.query}&token=PAY-COUPON"
        with self.app.app_context():
            coupon_id = CouponUse.query.one().coupon_id
        self.assertEqual(self.post(f"/settings/coupons/{coupon_id}/revoke", "office").status_code, 200)
        self.assertEqual(self.client.get(approval_url).status_code, 302)
        self.assertEqual(self.client.get(approval_url).status_code, 302)
        capture.assert_called_once()
        email.assert_called_once()
        dashboard = self.client.get(f"{self.api}/settings/coupons", headers=self.headers["office"]).json
        self.assertEqual((dashboard["coupons"][0]["used"], dashboard["coupons"][0]["discount_cents"]), (1, 2500))

    @patch("racetrack.user_routes._safe_send_email")
    def test_guest_receipt_is_available_to_the_checkout_browser(self, _email):
        self.coupon("GUESTFREE", ["spectator"], percent=100, event_id=self.event_id)
        token = self.web_form(f"/user/events/{self.event_id}")
        added = self.web_post("/user/spectator/cart/add", token, event_id=self.event_id,
                              ticket_type_id=self.spectator_id, quantity=1)
        self.assertEqual(added.status_code, 302)
        url = "/user/spectator/checkout"
        placed = self.web_post(url, self.web_form(url), payment_method="other", full_name="Private Guest",
                               email="guest@example.com", phone="5551234567",
                               coupon_code="GUESTFREE", coupon_total_cents=0)
        self.assertEqual(placed.status_code, 302)
        self.assertIn("/user/spectator/order/", placed.location)
        receipt = self.client.get(placed.location, base_url=self.origin)
        self.assertEqual(receipt.status_code, 200)
        self.assertIn(b"Private Guest", receipt.data)
        outsider = self.app.test_client().get(placed.location, base_url=self.origin)
        self.assertEqual(outsider.status_code, 404)

    @patch("racetrack.user_routes._safe_send_email")
    @patch("racetrack.user_routes.stripe.checkout.Session.create")
    def test_vendor_coupon_reduces_only_eligible_cart_items_and_stripe_matches(self, stripe_create, _email):
        self.enable_provider("stripe")
        self.coupon("VENDOR25", ["vendor"], event_id=self.event_id)
        self.web_login("vendor")
        token = self.web_form(f"/user/events/{self.event_id}")
        for ticket in (self.spectator_id, self.vendor_id):
            added = self.web_post("/user/spectator/cart/add", token, event_id=self.event_id,
                                  ticket_type_id=ticket, quantity=2)
            self.assertEqual(added.status_code, 302)
        url = "/user/spectator/checkout"
        token = self.web_form(url)
        quote = self.client.post("/user/checkout/coupon", base_url=self.origin,
                                 headers={"Referer": self.origin + url, "X-CSRFToken": token},
                                 json=dict(kind="spectator", code="VENDOR25"))
        self.assertEqual(quote.json["total_cents"], 10000)
        stripe_create.return_value = SimpleNamespace(id="cs_coupon", url="https://checkout.stripe.com/test")
        placed = self.web_post(url, token, payment_method="stripe", full_name="Vendor Name",
                               email="vendor@example.com", phone="5551234567", vendor_business_name="Race Food",
                               coupon_code="VENDOR25", coupon_total_cents=10000)
        self.assertEqual(placed.location, stripe_create.return_value.url)
        charges = stripe_create.call_args.kwargs["line_items"]
        self.assertEqual([item["price_data"]["unit_amount"] for item in charges], [2000, 3000])
        self.assertEqual(sum(item["price_data"]["unit_amount"] * item["quantity"] for item in charges), 10000)
        with self.app.app_context():
            order = SpectatorOrder.query.one()
            self.assertEqual(order.total_cents, 10000)
            self.assertEqual([item.line_total_cents for item in order.items], [2000, 2000, 3000, 3000])
            self.assertIsNone(CouponUse.query.one().used_at)

    @patch("racetrack.user_routes._safe_send_email")
    def test_mobile_rentals_and_enterprise_rfid_use_separate_coupons(self, _email):
        self.coupon("TRACKFREE", ["rental"], percent=100)
        self.assertEqual(self.post("/settings/coupons", "admin", code="TAGFREE",
                                   products=["rfid"], percent=100).status_code, 201)
        rental = self.post(f"/driver/private-rentals/slots/{self.slot_id}", car_id=self.cars[0],
                           price_cents=12550, coupon_code="TRACKFREE", coupon_total_cents=0)
        self.assertEqual(rental.status_code, 201, rental.json)
        self.assertEqual(rental.json["booking"]["status"], "confirmed")
        rfid = "/driver/rfid/orders"
        cross = self.post(rfid, car_ids=[self.cars[0]], coupon_code="TRACKFREE", coupon_preview=True)
        self.assertEqual(cross.json["error"], "invalid_coupon")
        order = self.post(rfid, car_ids=[self.cars[0]], coupon_code="TAGFREE", coupon_total_cents=0,
                          shipping={"name": "Driver Test", "street": "1 Main Street", "city": "Albany",
                                    "state": "NY", "postal_code": "12207"})
        self.assertEqual(order.status_code, 201, order.json)
        with self.app.app_context():
            self.assertEqual(RfidTagOrder.query.one().total_cents, 0)
            self.assertEqual(CouponUse.query.filter(CouponUse.used_at.is_not(None)).count(), 2)
            with self.assertRaises(CouponError):
                coupon_quote(self.track_id, [CouponLine("rental", 100)], "TAGFREE")

    @patch("racetrack.services.payment_service.get_paypal_order")
    @patch("racetrack.mobile_api.capture_paypal_order")
    @patch("racetrack.mobile_api.create_paypal_order")
    def test_recycled_unapproved_paypal_reservation_blocks_late_capture(self, create, capture, provider_status):
        self.enable_provider("paypal")
        self.coupon("RECYCLE", ["driver"], max_uses=1)
        route = f"/driver/events/{self.event_id}/checkout"
        approval = "https://www.sandbox.paypal.com/checkoutnow"
        create.side_effect = [({"id": "PAY-OLD"}, approval), ({"id": "PAY-NEW"}, approval)]
        provider_status.return_value = {"status": "CREATED"}

        first = self.post(route, payment_method="paypal", car_id=self.cars[0], coupon_code="RECYCLE")
        self.assertEqual(first.status_code, 201)
        callback = urlsplit(create.call_args.args[4])
        with self.app.app_context():
            CouponUse.query.one().created_at = datetime.utcnow() - timedelta(minutes=45)
            db.session.commit()
        second = self.post(route, "second", payment_method="paypal", car_id=self.cars[1], coupon_code="RECYCLE")
        self.assertEqual(second.status_code, 201, second.json)
        self.assertEqual(self.client.get(f"{callback.path}?{callback.query}&token=PAY-OLD").status_code, 302)
        capture.assert_not_called()
        with self.app.app_context():
            self.assertIsNotNone(CouponUse.query.order_by(CouponUse.id).first().released_at)
            self.assertEqual(CouponUse.query.filter_by(released_at=None).count(), 1)

    @patch("racetrack.user_routes.stripe.Webhook.construct_event")
    @patch("racetrack.mobile_api.stripe.checkout.Session.create")
    def test_verified_stripe_expiration_releases_last_coupon_use(self, stripe_create, webhook):
        self.enable_provider("stripe")
        self.coupon("ONESHOT", ["spectator"], max_uses=1)
        route = f"/driver/events/{self.event_id}/spectator-checkout"
        stripe_create.return_value = SimpleNamespace(id="cs_first", url="https://checkout.stripe.com/test")
        body = dict(payment_method="stripe", ticket_type_id=self.spectator_id, quantity=1, coupon_code="ONESHOT")
        first = self.post(route, **body)
        self.assertEqual(first.status_code, 201, first.json)
        event = {"type": "checkout.session.expired", "data": {"object": {"id": "cs_first"}}}
        webhook.side_effect = ValueError("Invalid signature")
        self.assertEqual(self.client.post("/user/payments/stripe/webhook", json=event).status_code, 400)
        blocked = self.post(route, "second", **body)
        self.assertEqual(blocked.json["error"], "invalid_coupon")
        webhook.side_effect = None
        webhook.return_value = event
        self.assertEqual(self.client.post("/user/payments/stripe/webhook", json=event).status_code, 200)
        stripe_create.return_value.id = "cs_second"
        self.assertEqual(self.post(route, "second", **body).status_code, 201)
