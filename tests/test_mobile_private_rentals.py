"""Exercise mobile rental scheduling, discovery, and checkout."""

from datetime import datetime, time, timedelta
import json
import re
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit

from itsdangerous import URLSafeTimedSerializer

from racetrack import csrf
from racetrack.employee_routes import employee_bp
from racetrack.mobile_api import _access_token, _local_today, mobile_api_bp
from racetrack.models import (
    Car, DriverTicketOrder, DriverWaiver, Employee, Event, EventRegistration, PrivateRentalBooking,
    PrivateRentalDateOverride, PrivateRentalInvitation, PrivateRentalPolicy, PrivateRentalSlot, SocialPost,
    Track, TrackPaymentMethod, TrackWaiverTemplate, User, UserBlock, db,
)
from racetrack.security import credential_fingerprint
from racetrack.services.demo_data_service import create_demo_track
from racetrack.services.rental_calendar_service import prepare_public_event_date, refresh_rental_calendar, reopen_rental_dates
from racetrack.services.rental_operations_service import _provider_refund
from racetrack.services.rental_service import RentalInviteError
from test_browser_privacy import PageMarkup, make_privacy_test_app


class MobilePrivateRentalsTest(unittest.TestCase):
    route = "/api/v1/mobile/driver/events"
    checkout = "/api/v1/mobile/driver/private-rentals"
    staff_route = "/api/v1/mobile/staff/private-rentals"

    def setUp(self):
        self.app = make_privacy_test_app()
        csrf.exempt(mobile_api_bp)
        self.app.register_blueprint(mobile_api_bp)
        self.app.register_blueprint(employee_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.today = _local_today()
            demo = create_demo_track(today=self.today)
            self.demo_password = demo["password"]
            self.track_id = demo["track"].id
            driver = User.query.filter_by(email=demo["driver_email"]).one()
            staff = Employee.query.filter_by(email=demo["office_email"]).one()
            other = User.query.filter(User.id != driver.id).first()
            self.driver_ids = driver.id, other.id
            self.car_ids = tuple(Car.query.filter_by(user_id=user_id).first().id for user_id in self.driver_ids)
            self.driver_headers = {"Authorization": f"Bearer {_access_token(driver)}"}
            self.other_headers = {"Authorization": f"Bearer {_access_token(other)}"}
            self.staff_headers = {"Authorization": f"Bearer {_access_token(staff)}"}
            self.staff_web_session = {"_user_id": staff.get_id(), "credential_version": credential_fingerprint(staff)}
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

    def test_private_day_notifications_update_live_and_share_read_state(self):
        mobile = "/api/v1/mobile/driver/notifications"
        web = "/user/notifications"
        origin = "https://localhost"
        host_id, guest_id = self.driver_ids
        with self.app.app_context():
            guest = db.session.get(User, guest_id)
            guest_session = {"_user_id": guest.get_id(), "credential_version": credential_fingerprint(guest)}
            self.book(self.slot("Invite before the bell", 3), host_id, confirmed=True)
            self.book(self.slot("Invite while online", 4), host_id, confirmed=True)
            db.session.flush()
            old_event = Event.query.filter_by(event_name="Invite before the bell").one()
            new_event = Event.query.filter_by(event_name="Invite while online").one()
            old_invite = PrivateRentalInvitation(event_id=old_event.id, recipient_id=guest.id,
                                                 created_at=datetime.utcnow() - timedelta(days=2))
            db.session.add(old_invite)
            db.session.flush()
            old_id, event_id = old_invite.id, new_event.id
            db.session.commit()

        browser = self.app.test_client()
        with browser.session_transaction(base_url=origin) as session:
            session.update(guest_session)
        self.assertEqual(browser.get(web + "/state", base_url=origin).json, {"unread_count": 1})
        prior = self.client.get(mobile, headers=self.other_headers).json
        self.assertEqual([notice["id"] for notice in prior["notifications"]], [old_id])
        management = f"{self.checkout}/events/{event_id}/guests"
        for expected in (1, 0):
            sent = self.client.post(management, headers=self.driver_headers, json={"driver_ids": [guest_id]})
            self.assertEqual(sent.json["sent"], expected)
        state = browser.get(web + "/state?inbox=1", base_url=origin)
        self.assertEqual(state.json["unread_count"], 2)
        self.assertIn("Invite while online", state.json["inbox_html"])
        self.assertIn("no-store", state.headers["Cache-Control"])
        new_item = self.client.get(mobile, headers=self.other_headers).json["notifications"][0]
        self.assertEqual(new_item["event_name"], "Invite while online")
        self.assertFalse(new_item["read"])
        self.assertEqual(self.client.get(mobile, headers=self.driver_headers).json["notifications"], [])
        open_path = f"{mobile}/{new_item['id']}/open"
        self.assertEqual(self.client.post(open_path, headers=self.driver_headers).status_code, 404)
        self.assertEqual(self.client.post(open_path, headers=self.other_headers).json,
                         {"event_id": event_id, "unread_count": 1})
        self.assertEqual(self.client.post(open_path, headers=self.other_headers).json["unread_count"], 1)
        page = browser.get(web, base_url=origin)
        invite_path = f"{web}/{old_id}/open"
        self.assertEqual(browser.post(invite_path, base_url=origin).status_code, 400)
        token = PageMarkup(page.get_data(as_text=True)).csrf_token
        opened = browser.post(invite_path, base_url=origin, headers={"Referer": origin + web}, data={"csrf_token": token})
        self.assertIn("/private-rentals/invitations/", opened.location)
        read = self.client.get(mobile, headers=self.other_headers).json
        self.assertEqual(read["unread_count"], 0)
        self.assertTrue(all(notice["read"] for notice in read["notifications"]))
        with self.app.app_context():
            db.session.add(UserBlock(blocker_user_id=guest_id, blocked_user_id=host_id))
            db.session.commit()
        self.assertEqual(self.client.get(mobile, headers=self.other_headers).json["notifications"], [])
        self.assertEqual(self.client.post(open_path, headers=self.other_headers).status_code, 404)

    def test_rental_discovery_requires_a_driver_account(self):
        route = f"{self.route}/private-rentals"
        self.assertEqual(self.client.get(route).status_code, 401)
        self.assertEqual(self.client.get(route, headers=self.staff_headers).status_code, 403)

    @patch("racetrack.user_routes._safe_send_email")
    def test_web_driver_selects_date_then_session_and_reviews_the_cart(self, send_email):
        with self.app.app_context():
            driver = db.session.get(User, self.driver_ids[0])
            credentials = {"_user_id": driver.get_id(), "credential_version": credential_fingerprint(driver)}
            morning = self.slot("Morning rental", 55)
            morning.price_cents = 0
            afternoon = self.slot("Afternoon rental", 55, hour=13)
            other_day = self.slot("Another date rental", 56)
            self.book(self.slot("Someone else's checkout", 55, hour=16), self.driver_ids[1])
            day, morning_id, afternoon_id, other_day_id = morning.slot_date, morning.id, afternoon.id, other_day.id
            db.session.commit()

        origin = "https://localhost"
        calendar = f"/user/tracks/{self.track_id}/private-rentals?month={day:%Y-%m}"
        self.assertEqual(self.app.test_client().get(calendar, base_url=origin).status_code, 302)
        with self.client.session_transaction(base_url=origin) as session:
            session.update(credentials)
        self.assertIn(b"Choose a track", self.client.get("/user/private-rentals", base_url=origin).data)
        month_page = self.client.get(calendar, base_url=origin)
        self.assertIn(b"Select a date to see its rental times.", month_page.data)
        self.assertNotIn(b"Morning rental", month_page.data)
        selected_date = self.client.get(f"{calendar}&day={day}", base_url=origin)
        self.assertIn(f"slot={morning_id}".encode(), selected_date.data)
        self.assertIn(f"slot={afternoon_id}".encode(), selected_date.data)
        self.assertNotIn(f"slot={other_day_id}".encode(), selected_date.data)
        self.assertNotIn(b"Someone else's checkout", selected_date.data)

        cart_url = f"{calendar}&slot={morning_id}"
        cart = self.client.get(cart_url, base_url=origin)
        self.assertIn(b"Your cart", cart.data)
        self.assertIn(b"Morning rental", cart.data)
        self.assertNotIn(b"Afternoon rental", cart.data)
        csrf_token = PageMarkup(cart.get_data(as_text=True)).csrf_token
        post_url = f"/user/private-rentals/slots/{morning_id}/book"
        form = {"csrf_token": csrf_token, "car_id": self.car_ids[0], "payment_method": "other"}
        headers = {"Referer": origin + cart_url}
        changed_price = self.client.post(post_url, base_url=origin, headers=headers, data={**form, "price_cents": 1})
        self.assertEqual(changed_price.location, cart_url)
        with self.app.app_context():
            self.assertIsNone(PrivateRentalBooking.query.filter_by(slot_id=morning_id).first())

        booked = self.client.post(post_url, base_url=origin, headers=headers, data={**form, "price_cents": 0})
        self.assertTrue(booked.location.startswith("/user/events/"))
        self.assertIn(b"Private day booked", self.client.get(cart_url, base_url=origin).data)
        send_email.assert_called_once()

    @patch("racetrack.user_routes._safe_send_email")
    def test_username_invitations_are_scoped_and_roster_includes_shared_link_guests(self, send_email):
        host_id, named_id = self.driver_ids
        with self.app.app_context():
            slot = self.slot("Guest list test", 4)
            slot.price_cents, slot.driver_limit = 0, 3
            slot_id = slot.id
            db.session.get(User, named_id).username = "invite-target"
            link_guest, blocked = User.query.filter(User.id.not_in(self.driver_ids)).limit(2).all()
            blocked.username = "invite-target-blocked"
            db.session.add(UserBlock(blocker_user_id=blocked.id, blocked_user_id=host_id))
            link_headers = {"Authorization": f"Bearer {_access_token(link_guest)}"}
            link_id, blocked_id = link_guest.id, blocked.id
            link_car_id = Car.query.filter_by(user_id=link_id).first().id
            db.session.commit()

        booking = self.client.post(f"{self.checkout}/slots/{slot_id}", headers=self.driver_headers, json={
            "car_id": self.car_ids[0], "price_cents": 0, "payment_method": "other",
        }).json["booking"]
        event_id = booking["event_id"]
        guests = f"{self.checkout}/events/{event_id}/guests"
        inbox = f"{self.checkout}/invitations"
        direct = f"{inbox}/{event_id}"
        self.assertEqual(self.client.get(guests, headers=self.other_headers).status_code, 404)
        self.assertEqual(self.client.post(guests, headers=self.other_headers, json={"driver_ids": [link_id]}).status_code, 404)
        results = self.client.get(f"{guests}?q=%40invite-target", headers=self.driver_headers).json
        self.assertEqual([driver["username"] for driver in results["choices"]], ["invite-target"])
        self.assertNotIn("email", results["choices"][0])
        self.assertEqual(self.client.post(guests, headers=self.driver_headers, json={"driver_ids": [blocked_id]}).status_code, 400)

        sent = self.client.post(guests, headers=self.driver_headers, json={"driver_ids": [named_id, named_id]})
        self.assertEqual(sent.json, {"sent": 1})
        retry = self.client.post(guests, headers=self.driver_headers, json={"driver_ids": [named_id]})
        self.assertEqual(retry.json, {"sent": 0})
        self.assertEqual([row["id"] for row in self.client.get(guests, headers=self.driver_headers).json["pending"]], [named_id])
        self.assertEqual(self.client.get(inbox, headers=link_headers).json["invitations"], [])
        received = self.client.get(inbox, headers=self.other_headers).json["invitations"]
        self.assertEqual([row["event"]["id"] for row in received], [event_id])
        self.assertEqual(received[0]["host"]["id"], host_id)
        self.assertEqual(self.client.get(direct, headers=link_headers).status_code, 404)
        self.assertEqual(self.client.post(direct, headers=link_headers, json={"car_id": link_car_id}).status_code, 404)
        self.assertEqual(self.client.post(direct, headers=self.other_headers, json={"car_id": self.car_ids[1]}).json, {"event_id": event_id})
        self.assertEqual(self.client.get(inbox, headers=self.other_headers).json["invitations"], [])

        token = urlsplit(booking["invite_url"]).path.rsplit("/", 1)[1]
        self.assertEqual(self.client.post(f"{self.checkout}/invites/{token}", headers=link_headers, json={
            "car_id": link_car_id,
        }).json, {"event_id": event_id})
        roster = self.client.get(guests, headers=self.driver_headers).json
        self.assertEqual({driver["id"] for driver in roster["accepted"]}, {link_id, named_id})
        self.assertEqual(roster["pending"], [])
        self.assertTrue(roster["event"]["availability"]["driver"]["sold_out"])
        with self.app.app_context():
            self.assertEqual(PrivateRentalInvitation.query.filter_by(event_id=event_id).count(), 1)
            self.assertEqual(DriverTicketOrder.query.filter_by(event_id=event_id).count(), 0)
        send_email.assert_called_once()

    @patch("racetrack.user_routes._safe_send_email")
    def test_web_shows_in_app_invitation_and_owner_sees_acceptance(self, send_email):
        with self.app.app_context():
            slot = self.slot("Web guest list", 4)
            slot.price_cents = 0
            slot_id = slot.id
            host, guest = [db.session.get(User, user_id) for user_id in self.driver_ids]
            guest_username = guest.username
            sessions = [{"_user_id": driver.get_id(), "credential_version": credential_fingerprint(driver)} for driver in (host, guest)]
            db.session.commit()
        booking = self.client.post(f"{self.checkout}/slots/{slot_id}", headers=self.driver_headers, json={
            "car_id": self.car_ids[0], "price_cents": 0, "payment_method": "other",
        }).json["booking"]
        event_id = booking["event_id"]
        origin = "https://localhost"
        management = f"/user/events/{event_id}/guests"
        directed = f"/user/private-rentals/invitations/{event_id}"
        web = self.app.test_client()

        def post(path, **data):
            response = web.get(path, base_url=origin)
            self.assertEqual(response.status_code, 200)
            csrf_token = PageMarkup(response.get_data(as_text=True)).csrf_token
            self.assertIsNotNone(csrf_token)
            return web.post(path, base_url=origin, headers={"Referer": origin + path}, data={**data, "csrf_token": csrf_token})

        with web.session_transaction(base_url=origin) as session:
            session.update(sessions[0])
        result = post(f"{management}?{urlencode({'q': guest_username})}", driver_ids=self.driver_ids[1])
        self.assertEqual(result.location, management)
        self.assertEqual(web.get(directed, base_url=origin).status_code, 404)
        with web.session_transaction(base_url=origin) as session:
            session.update(sessions[1])
        inbox = web.get("/user/private-rentals", base_url=origin)
        self.assertIn(directed.encode(), inbox.data)
        self.assertEqual(web.get(management, base_url=origin).status_code, 404)
        joined = post(directed, car_id=self.car_ids[1])
        self.assertEqual(joined.location, f"/user/events/{event_id}")
        with web.session_transaction(base_url=origin) as session:
            session.update(sessions[0])
        self.assertIn(b"Accepted (1)", web.get(management, base_url=origin).data)
        send_email.assert_called_once()

    @patch("racetrack.user_routes._safe_send_email")
    def test_invited_driver_registers_for_free_and_checks_in_with_their_own_qr(self, send_email):
        host_id, invited_id = self.driver_ids
        with self.app.app_context():
            slot = self.slot("Private group day", 2)
            slot.price_cents, slot.driver_limit = 0, 2
            slot_id = slot.id
            third_driver = User.query.filter(User.id.not_in(self.driver_ids)).first()
            third_headers = {"Authorization": f"Bearer {_access_token(third_driver)}"}
            third_car_id = Car.query.filter_by(user_id=third_driver.id).first().id
            db.session.add(TrackWaiverTemplate(
                track_id=self.track_id, title="Private day waiver", boldsign_template_id="fixture-waiver",
                is_active=True, required_for_checkin=True,
            ))
            db.session.commit()

        booked = self.client.post(f"{self.checkout}/slots/{slot_id}", headers=self.driver_headers, json={
            "car_id": self.car_ids[0], "price_cents": 0, "payment_method": "other",
        })
        self.assertEqual(booked.status_code, 201, booked.json)
        booking = booked.json["booking"]
        event_id = booking["event_id"]
        token = urlsplit(booking["invite_url"]).path.rsplit("/", 1)[1]
        invite = f"{self.checkout}/invites/{token}"
        event_route = f"{self.route}/{event_id}"
        self.assertEqual(self.client.get(invite).status_code, 401)
        self.assertEqual(self.client.get(invite, headers=self.staff_headers).status_code, 403)
        self.assertEqual(self.client.get(invite + "X", headers=self.other_headers).status_code, 404)
        self.assertEqual(self.client.get(event_route, headers=self.other_headers).status_code, 403)
        details = self.client.get(invite, headers=self.other_headers).json
        self.assertFalse(details["registered"])
        self.assertEqual(details["event"]["availability"]["driver"]["remaining"], 1)
        self.assertEqual({car["id"] for car in details["cars"]}, {self.car_ids[1]})
        self.assertEqual(self.client.post(invite, headers=self.other_headers, json={"car_id": self.car_ids[0]}).status_code, 400)
        self.assertEqual(self.client.post(invite, headers=self.other_headers, json={"car_id": self.car_ids[1]}).json, {"event_id": event_id})
        self.assertEqual(self.client.post(invite, headers=self.other_headers, json={"car_id": self.car_ids[1]}).json, {"event_id": event_id})
        extra = self.client.post(invite, headers=third_headers, json={"car_id": third_car_id})
        self.assertEqual(extra.status_code, 409)
        self.assertEqual(extra.json["error"], "rental_full")

        invited_event = self.client.get(event_route, headers=self.other_headers).json["event"]
        self.assertIsNone(invited_event["invite_url"])
        self.assertEqual(invited_event["ticket_status"], "Guest spot confirmed")
        self.assertEqual([ticket["ticket_type"] for ticket in invited_event["tickets"]], ["Private day entry"])
        code = invited_event["registration"]["ticket_code"]
        host_event = self.client.get(event_route, headers=self.driver_headers).json["event"]
        self.assertEqual(host_event["invite_url"], booking["invite_url"])
        self.assertEqual(host_event["ticket_status"], "Private day booked")
        self.assertNotEqual(code, host_event["registration"]["ticket_code"])
        events = self.client.get(self.route, headers=self.other_headers).json["events"]
        self.assertIn(event_id, [event["id"] for event in events])
        tickets = self.client.get("/api/v1/mobile/driver/tickets", headers=self.other_headers).json["tickets"]
        self.assertEqual([ticket["ticket_type"] for ticket in tickets if ticket["code"] == code], ["Private day entry"])

        checkin = f"/api/v1/mobile/staff/tickets/{code}/check-in"
        self.assertEqual(self.client.post(checkin, headers=self.staff_headers, json={"event_id": event_id}).json["error"], "event_not_today")
        with self.app.app_context():
            event_day = db.session.get(Event, event_id).event_date
        with patch("racetrack.mobile_api.rental_today", return_value=event_day):
            response = self.client.post(checkin, headers=self.staff_headers, json={"event_id": event_id})
            self.assertEqual(response.json["error"], "waiver_required")
        with self.app.app_context():
            waiver = DriverWaiver.query.filter_by(event_id=event_id, driver_id=invited_id).one()
            waiver.status = "signed"
            db.session.commit()
            self.assertEqual(DriverTicketOrder.query.filter_by(event_id=event_id).count(), 0)
            self.assertEqual(SocialPost.query.filter_by(event_id=event_id).count(), 0)
            self.assertEqual({r.user_id for r in EventRegistration.query.filter_by(event_id=event_id)}, {host_id, invited_id})
        with patch("racetrack.mobile_api.rental_today", return_value=event_day):
            admitted = self.client.post(checkin, headers=self.staff_headers, json={"event_id": event_id})
            self.assertEqual(admitted.status_code, 200, admitted.json)
            self.assertEqual(admitted.json["ticket"]["state"], "used")
            self.assertEqual(self.client.post(checkin, headers=self.staff_headers, json={"event_id": event_id}).json["error"], "ticket_already_used")
        send_email.assert_called_once()

    @patch("racetrack.user_routes._safe_send_email")
    def test_web_invitation_survives_sign_in_and_required_password_change(self, send_email):
        email = "private-day-guest@example.com"
        with self.app.app_context():
            slot = self.slot("Unlisted reservation", 2)
            slot.price_cents = 0
            slot_id = slot.id
            invitee = db.session.get(User, self.driver_ids[1])
            invitee.email = email
            invitee.must_change_password = True
            db.session.commit()
        booking = self.client.post(f"{self.checkout}/slots/{slot_id}", headers=self.driver_headers, json={
            "car_id": self.car_ids[0], "price_cents": 0, "payment_method": "other",
        }).json["booking"]
        invitation_path = urlsplit(booking["invite_url"]).path
        web = self.app.test_client()
        origin = "https://localhost"

        def submit(path, **data):
            page = web.get(path, base_url=origin)
            token = PageMarkup(page.get_data(as_text=True)).csrf_token
            self.assertIsNotNone(token, (path, page.status_code))
            return web.post(path, base_url=origin, headers={"Referer": origin + path}, data={**data, "csrf_token": token})

        landing = web.get(invitation_path, base_url=origin)
        self.assertEqual(landing.status_code, 200)
        self.assertNotIn(b"Unlisted reservation", landing.data)
        self.assertEqual(landing.headers["Referrer-Policy"], "no-referrer")
        login = submit(f"/login?{urlencode({'next': invitation_path})}", email=email, password=self.demo_password)
        self.assertEqual(urlsplit(login.location).path, "/change-password")
        self.assertIn("next=", login.location)
        password = "Local-Test-Invite-Passphrase"
        changed = submit(login.location, new_password=password, confirm_password=password)
        self.assertEqual(changed.location, invitation_path)
        joined = submit(invitation_path, car_id=self.car_ids[1])
        self.assertEqual(joined.location, f"/user/events/{booking['event_id']}")
        details = web.get(joined.location, base_url=origin, follow_redirects=True)
        self.assertIn(b"check-in QR code", details.data)
        self.assertNotIn(b"Rental total", details.data)
        self.assertNotIn(b"Copy link", details.data)
        my_events = web.get("/user/spectator/events?view=mine", base_url=origin)
        self.assertIn(b'class="spectator-event-row owned-event-link is-private-day"', my_events.data)
        self.assertIn(b'class="owned-event-type">Private day', my_events.data)
        self.assertIn(b"Unlisted reservation", my_events.data)
        explore = web.get("/user/spectator/events", base_url=origin)
        self.assertNotIn(b"Unlisted reservation", explore.data)
        private_days = web.get("/user/private-rentals", base_url=origin)
        self.assertIn(b'href="/user/spectator/events" aria-current="location">Explore events', private_days.data)
        send_email.assert_called_once()

    def test_office_can_publish_dates_across_months_and_review_skipped_conflicts(self):
        next_month = (self.today.replace(day=1) + timedelta(days=62)).replace(day=1)
        days = [next_month + timedelta(days=offset) for offset in range(-2, 4)]
        dates = [day.isoformat() for day in days]
        with self.app.app_context():
            other_track = Track(name="Other track", city="Sample City", state="NY")
            db.session.add(other_track)
            db.session.flush()
            db.session.add_all([
                Event(track_id=self.track_id, event_date=days[1], event_name="All-day race"),
                Event(track_id=self.track_id, event_date=days[2], event_name="Morning session",
                      event_start_time=time(7), event_end_time=time(9)),
                Event(track_id=other_track.id, event_date=days[0], event_name="Other track race"),
                PrivateRentalSlot(track_id=self.track_id, slot_date=days[3], name="Existing rental",
                                  start_time=time(11), end_time=time(12), price_cents=0, driver_limit=8),
                PrivateRentalSlot(track_id=self.track_id, slot_date=days[4], name="Removed rental", is_active=False,
                                  start_time=time(9), end_time=time(17), price_cents=0, driver_limit=8),
            ])
            db.session.commit()

        request_body = {
            "dates": [*reversed(dates), dates[0]], "name": "Winter availability",
            "start_time": "09:00", "end_time": "17:00", "price": "175.50", "driver_limit": 12,
        }
        route = f"{self.staff_route}?month={next_month:%Y-%m}"
        result = self.client.post(route, headers=self.staff_headers, json=request_body)
        self.assertEqual(result.status_code, 201, result.json)
        self.assertEqual(result.json["month"]["value"], f"{next_month:%Y-%m}")
        self.assertEqual(result.json["created_dates"], [dates[0], dates[2], dates[4], dates[5]])
        self.assertEqual([(row["date"], row["code"]) for row in result.json["skipped"]], [
            (dates[1], "event_conflict"), (dates[3], "rental_conflict"),
        ])
        self.assertIn("All-day race", result.json["skipped"][0]["message"])

        repeated = self.client.post(route, headers=self.staff_headers, json=request_body)
        self.assertEqual(repeated.status_code, 200, repeated.json)
        self.assertEqual(repeated.json["created_dates"], [])
        self.assertEqual([row["date"] for row in repeated.json["skipped"]], dates)
        listed = self.client.get(f"{self.route}/private-rentals", headers=self.driver_headers)
        published = [row for row in listed.json["rentals"] if row["name"] == request_body["name"]]
        self.assertEqual([row["date"] for row in published], [dates[0], dates[2], dates[4], dates[5]])
        self.assertTrue(all((row["price"], row["driver_limit"]) == (175.50, 12) for row in published))

    def test_batch_validation_and_permissions_preserve_single_day_checkout(self):
        with self.app.app_context():
            gate_staff = Employee(track_id=self.track_id, full_name="Gate staff",
                                  email="gate-staff@example.test", role="track_staff", password_hash="unused")
            db.session.add(gate_staff)
            db.session.flush()
            gate_headers = {"Authorization": f"Bearer {_access_token(gate_staff)}"}
            db.session.commit()

        future = (self.today + timedelta(days=70)).isoformat()
        past = (self.today - timedelta(days=1)).isoformat()
        settings = {"name": "Office rental", "start_time": "09:00", "end_time": "17:00", "price": 100, "driver_limit": 10}
        blocked = self.client.post(self.staff_route, headers=gate_headers, json={**settings, "dates": [future]})
        self.assertEqual(blocked.status_code, 403)
        for dates in ([], [future, past], [future, {}], [future] * 367):
            invalid = self.client.post(self.staff_route, headers=self.staff_headers, json={**settings, "dates": dates})
            self.assertEqual(invalid.status_code, 400, invalid.json)
        with self.app.app_context():
            self.assertEqual(PrivateRentalSlot.query.filter_by(name=settings["name"]).count(), 0)

        single = self.client.post(self.staff_route, headers=self.staff_headers, json={**settings, "date": future})
        self.assertEqual(single.status_code, 201, single.json)
        self.assertNotIn("created_dates", single.json)
        duplicate = self.client.post(self.staff_route, headers=self.staff_headers, json={**settings, "date": future})
        self.assertEqual(duplicate.status_code, 409, duplicate.json)
        self.assertEqual(duplicate.json["error"], "rental_conflict")

    def test_automatic_days_roll_forward_and_public_events_take_precedence(self):
        today = self.today + timedelta(days=90)
        public_day = today + timedelta(days=1)
        blocked_day = today + timedelta(days=2)
        custom_day = today + timedelta(days=3)
        with self.app.app_context():
            db.session.add(Event(track_id=self.track_id, event_name="Race day", event_date=public_day))
            db.session.commit()

        settings = {"enabled": True, "booking_days": 5, "start_time": "09:00", "end_time": "17:00",
                    "price": "250", "driver_limit": 12}
        with patch("racetrack.services.rental_calendar_service.rental_today", return_value=today):
            result = self.client.put(self.staff_route + "/automatic", headers=self.staff_headers, json=settings)
            self.assertEqual(result.status_code, 200, result.json)
            result = self.client.put(self.staff_route + "/override", headers=self.staff_headers,
                                     json={"action": "block", "date": blocked_day.isoformat()})
            self.assertEqual(result.status_code, 200, result.json)
            result = self.client.put(self.staff_route + "/override", headers=self.staff_headers, json={
                **settings, "action": "custom", "date": custom_day.isoformat(), "start_time": "11:00", "price": "325",
            })
            self.assertEqual(result.status_code, 200, result.json)
            with self.app.app_context():
                slots = {slot.slot_date: slot for slot in PrivateRentalSlot.query.filter_by(automatic=True, is_active=True)}
                self.assertEqual(set(slots), {today, custom_day, today + timedelta(days=4)})
                self.assertEqual((slots[custom_day].start_time, slots[custom_day].price_cents), (time(11), 32500))
                prepare_public_event_date(self.track_id, custom_day)
                db.session.add(Event(track_id=self.track_id, event_name="Added public event", event_date=custom_day))
                db.session.commit()
        with patch("racetrack.services.rental_calendar_service.rental_today", return_value=today + timedelta(days=1)):
            with self.app.app_context():
                refresh_rental_calendar(self.track_id)
                open_days = {slot.slot_date for slot in PrivateRentalSlot.query.filter_by(automatic=True, is_active=True)}
                self.assertIn(today + timedelta(days=5), open_days)
                self.assertNotIn(custom_day, open_days)
                self.assertNotIn(public_day, open_days)
                self.assertNotIn(blocked_day, open_days)

    def test_adding_openings_preserves_automatic_hours_and_other_dates(self):
        first = (self.today + timedelta(days=92)).isoformat()
        second = (self.today + timedelta(days=93)).isoformat()
        terms = {"start_time": "09:00", "end_time": "12:00", "price": "250", "driver_limit": 12}
        month = first[:7]
        with patch("racetrack.services.rental_calendar_service.rental_today",
                   return_value=self.today + timedelta(days=92)):
            before = self.client.put(self.staff_route + f"/automatic?month={month}", headers=self.staff_headers,
                                     json={**terms, "enabled": True, "booking_days": 2})
            self.assertEqual(before.status_code, 200, before.json)
            first_default = next(row["id"] for row in before.json["slots"] if row["date"] == first)
            afternoon = {**terms, "name": "Afternoon", "start_time": "12:00", "end_time": "17:00"}
            for day in (first, second):
                created = self.client.post(self.staff_route, headers=self.staff_headers, json={**afternoon, "date": day})
                self.assertEqual(created.status_code, 201, created.json)

            staff = self.client.get(self.staff_route + f"?month={month}", headers=self.staff_headers)
            driver = self.client.get(f"{self.route}/private-rentals", headers=self.driver_headers)
            self.assertEqual(staff.status_code, 200, staff.json)
            self.assertEqual(driver.status_code, 200, driver.json)
            self.assertEqual([row["start_time"] for row in staff.json["slots"] if row["date"] == first],
                             ["09:00", "12:00"])
            openings = [row for row in driver.json["rentals"] if row["date"] in (first, second)]
            self.assertEqual([(row["date"], row["start_time"]) for row in openings],
                             [(first, "09:00"), (first, "12:00"), (second, "09:00"), (second, "12:00")])
            self.assertEqual(openings[0]["id"], first_default)

    def test_changing_default_hours_preserves_manually_added_openings(self):
        today = self.today + timedelta(days=92)
        with self.app.app_context():
            manual = self.slot("Manual afternoon", 92, hour=13)
            manual_id = manual.id
            db.session.commit()
        terms = {"start_time": "09:00", "end_time": "12:00", "price": "250", "driver_limit": 12}
        with patch("racetrack.services.rental_calendar_service.rental_today", return_value=today):
            enabled = self.client.put(self.staff_route + "/automatic", headers=self.staff_headers,
                                      json={**terms, "enabled": True, "booking_days": 2})
            self.assertEqual(enabled.status_code, 200, enabled.json)
            route = self.staff_route + "/override"
            override = {**terms, "action": "custom", "date": today.isoformat(), "start_time": "10:00"}
            result = self.client.put(route, headers=self.staff_headers, json=override)
            self.assertEqual(result.status_code, 200, result.json)
            self.assertEqual([(row["start_time"], row["end_time"]) for row in result.json["slots"]
                              if row["date"] == today.isoformat()], [("10:00", "12:00"), ("13:00", "14:00")])
            for start, end in (("11:00", "13:30"), ("13:00", "14:00")):
                overlap = self.client.put(route, headers=self.staff_headers,
                                          json={**override, "start_time": start, "end_time": end})
                self.assertEqual(overlap.status_code, 409, overlap.json)
                self.assertEqual(overlap.json["error"], "rental_conflict")
            with self.app.app_context():
                manual = db.session.get(PrivateRentalSlot, manual_id)
                self.assertTrue(manual.is_active)
                self.assertFalse(manual.automatic)
                default = PrivateRentalSlot.query.filter_by(slot_date=today, automatic=True, is_active=True).one()
                self.assertEqual(default.start_time, time(10))

    @patch("racetrack.user_routes._safe_send_email")
    def test_driver_can_book_an_automatic_day_and_close_it_to_other_drivers(self, send_email):
        with patch("racetrack.services.rental_calendar_service.rental_today",
                   return_value=self.today + timedelta(days=60)):
            result = self.client.put(self.staff_route + "/automatic", headers=self.staff_headers, json={
                "enabled": True, "booking_days": 2, "start_time": "09:00", "end_time": "17:00",
                "price": "0", "driver_limit": 12,
            })
            self.assertEqual(result.status_code, 200, result.json)
            with self.app.app_context():
                slot = PrivateRentalSlot.query.filter_by(automatic=True).order_by(PrivateRentalSlot.slot_date).first()
                slot_id, slot_date = slot.id, slot.slot_date
            response = self.client.post(f"{self.checkout}/slots/{slot_id}", headers=self.driver_headers, json={
                "car_id": self.car_ids[0], "price_cents": 0, "payment_method": "other",
            })
            self.assertEqual(response.status_code, 201, response.json)
            self.assertEqual(response.json["booking"]["status"], "confirmed")
            other = self.client.get(f"{self.route}/private-rentals", headers=self.other_headers)
            self.assertNotIn(slot_id, [item["id"] for item in other.json["rentals"]])
            with self.app.app_context():
                with self.assertRaises(RentalInviteError):
                    prepare_public_event_date(self.track_id, slot_date)
        send_email.assert_called_once()

    @patch("racetrack.services.rental_operations_service.send_email")
    def test_office_moves_private_day_without_reissuing_tickets(self, notify):
        with self.app.app_context():
            slot = self.slot("Move this private day", 42)
            slot.automatic = True
            user_id, guest_id = self.driver_ids
            self.book(slot, user_id, confirmed=True)
            db.session.flush()
            booking = PrivateRentalBooking.query.filter_by(slot_id=slot.id).one()
            event_id, booking_id, previous = booking.event_id, booking.id, slot.slot_date
            original_ticket = EventRegistration(event_id=event_id, user_id=user_id, car_id=self.car_ids[0],
                                                checkin_code="move-test-ticket")
            db.session.add(original_ticket)
            db.session.add(PrivateRentalInvitation(event_id=event_id, recipient_id=guest_id))
            collision = previous + timedelta(days=1)
            destination = previous + timedelta(days=2)
            db.session.add(Event(track_id=self.track_id, event_name="Occupied", event_date=collision))
            db.session.commit()
        route = f"{self.staff_route}/bookings/{booking_id}"
        blocked = self.client.post(route, headers=self.staff_headers, json={"action": "move", "date": collision.isoformat()})
        self.assertEqual(blocked.status_code, 409)
        moved = self.client.post(route, headers=self.staff_headers, json={"action": "move", "date": destination.isoformat()})
        self.assertEqual(moved.status_code, 200, moved.json)
        self.assertEqual(moved.json["booking"]["date"], destination.isoformat())
        with self.app.app_context():
            booking = db.session.get(PrivateRentalBooking, booking_id)
            self.assertEqual((booking.event_id, booking.event.event_date, booking.slot.slot_date),
                             (event_id, destination, destination))
            self.assertEqual(EventRegistration.query.filter_by(event_id=event_id).one().checkin_code, "move-test-ticket")
            with self.assertRaises(RentalInviteError):
                prepare_public_event_date(self.track_id, destination)
        self.assertEqual(notify.call_count, 2)

    @patch("racetrack.services.rental_operations_service.send_email")
    @patch("racetrack.services.rental_operations_service._provider_refund")
    @patch("racetrack.user_routes._payment_credentials", return_value={"mode": "test", "secret_key": "sk_test_fixture"})
    def test_refund_uses_original_mode_and_checks_pending_refund_without_reissuing(self, credentials, provider, notify):
        with self.app.app_context():
            slot = self.slot("Refund this private day", 43)
            self.book(slot, self.driver_ids[0], confirmed=True)
            db.session.flush()
            booking = PrivateRentalBooking.query.filter_by(slot_id=slot.id).one()
            booking.amount_cents = 17500
            booking.payment_mode = "test"
            booking.provider_transaction_id = "pi_fixture"
            booking_id = booking.id
            db.session.commit()
        route = f"{self.staff_route}/bookings/{booking_id}"
        options = {"action": "refund", "confirm": True}
        provider.side_effect = [("re_fixture", "pending", 17500, "usd"), ("re_fixture", "succeeded", 17500, "usd")]
        self.assertEqual(self.client.post(route, headers=self.driver_headers, json=options).status_code, 403)
        self.assertEqual(self.client.post(route, headers=self.staff_headers, json={"action": "refund"}).status_code, 400)
        pending = self.client.post(route, headers=self.staff_headers, json=options)
        self.assertEqual(pending.json["booking"]["refund"]["status"], "pending")
        done = self.client.post(route, headers=self.staff_headers, json=options)
        self.assertEqual(done.json["booking"]["refund"]["status"], "succeeded")
        repeated = self.client.post(route, headers=self.staff_headers, json=options)
        self.assertEqual(repeated.json["booking"]["refund"]["status"], "succeeded")
        self.assertEqual(provider.call_count, 2)
        self.assertIsNone(provider.call_args_list[0].args[-1])
        self.assertEqual(provider.call_args_list[1].args[-1], "re_fixture")
        self.assertEqual(provider.call_args_list[0].args[4], provider.call_args_list[1].args[4])
        self.assertEqual(credentials.call_args.kwargs["mode"], "test")
        with self.app.app_context():
            self.assertEqual(db.session.get(PrivateRentalBooking, booking_id).status, "confirmed")
        notify.assert_called_once()

    @patch("racetrack.services.rental_operations_service._paypal_headers", return_value={})
    @patch("racetrack.services.rental_operations_service.requests.post")
    def test_paypal_refund_uses_sandbox_capture_and_exact_amount(self, post, headers):
        post.return_value.json.return_value = {
            "id": "refund-fixture", "status": "COMPLETED", "amount": {"value": "17.50", "currency_code": "USD"},
        }
        credentials = {"mode": "test"}
        refund = _provider_refund("paypal", "capture-fixture", 1750, credentials, "request-fixture", None)
        self.assertEqual(refund, ("refund-fixture", "completed", 1750, "USD"))
        self.assertEqual(post.call_args.args[0], "https://api-m.sandbox.paypal.com/v2/payments/captures/capture-fixture/refund")
        self.assertEqual(post.call_args.kwargs["json"], {"amount": {"value": "17.50", "currency_code": "USD"}})
        headers.assert_called_once_with(credentials, request_id="request-fixture")

    @patch("racetrack.services.rental_operations_service.stripe.Refund.create")
    def test_stripe_refund_uses_payment_intent_and_idempotency_key(self, create):
        create.return_value = {"id": "re_fixture", "status": "succeeded", "amount": 1750, "currency": "usd"}
        result = _provider_refund("stripe", "pi_fixture", 1750, {"secret_key": "sk_test_fixture"}, "retry-key", None)
        self.assertEqual(result, ("re_fixture", "succeeded", 1750, "usd"))
        create.assert_called_once_with(
            payment_intent="pi_fixture", amount=1750, api_key="sk_test_fixture", idempotency_key="retry-key",
        )

    def test_web_office_can_publish_a_range_across_months(self):
        boundary = (self.today.replace(day=1) + timedelta(days=62)).replace(day=1)
        start = boundary - timedelta(days=1)
        end = boundary + timedelta(days=2)
        with self.app.app_context():
            removed = self.slot("Previously removed afternoon", (start - self.today).days, hour=12, active=False)
            removed.end_time = time(17)
            removed_id = removed.id
            db.session.add(Event(track_id=self.track_id, event_date=boundary, event_name="All-day race"))
            db.session.commit()

        origin = "https://localhost"
        path = f"/employee/private-rentals/schedule?month={start:%Y-%m}&day={start.isoformat()}"
        with self.client.session_transaction(base_url=origin) as session:
            session.update(self.staff_web_session)
        page = self.client.get(path, base_url=origin)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Last date (optional)", page.data)
        csrf_token = PageMarkup(page.get_data(as_text=True)).csrf_token
        dates = [(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]
        sessions = [
            {"start_time": "09:00", "end_time": "12:00", "price": "175.50", "driver_limit": "12"},
            {"start_time": "12:00", "end_time": "17:00", "price": "287.50", "driver_limit": "18"},
        ]
        schedule = {"mode": "dates", "dates": dates, "sessions": sessions}

        def publish(**changes):
            return self.client.post(path, base_url=origin, headers={"Referer": origin + path}, data={
                "csrf_token": csrf_token, "schedule": json.dumps({**schedule, **changes}),
            })

        invalid = publish(sessions=[sessions[0], {**sessions[1], "start_time": "11:00"}])
        self.assertIn(b"Session times must not overlap.", invalid.data)
        self.assertIn(b"Select 1 to 366 dates.", publish(dates=dates * 100).data)

        created = publish()
        self.assertEqual(created.status_code, 200)
        self.assertIn(b"6 openings added", created.data)
        self.assertIn(b"2 openings skipped", created.data)
        self.assertIn(b"<details open>", created.data)
        self.assertIn(b"A public event is scheduled.", created.data)
        self.assertIn(b"0 openings added", publish().data)
        with self.app.app_context():
            slots = PrivateRentalSlot.query.filter(PrivateRentalSlot.slot_date.between(start, end)).order_by(
                PrivateRentalSlot.slot_date, PrivateRentalSlot.start_time,
            ).all()
            self.assertEqual([(slot.slot_date, slot.start_time, slot.price_cents, slot.driver_limit) for slot in slots], [
                (day, time(hour), price, drivers)
                for day in (start, boundary + timedelta(days=1), end)
                for hour, price, drivers in ((9, 17550, 12), (12, 28750, 18))
            ])
            self.assertEqual((slots[1].id, slots[1].is_active), (removed_id, True))

        calendar = self.client.get(f"/employee/events?month={start:%Y-%m}", base_url=origin).get_data(as_text=True)
        cell = calendar.split(f'data-calendar-date="{start.isoformat()}"', 1)[1].split('data-calendar-date', 1)[0]
        self.assertEqual(cell.count('class="unified-calendar-item is-available"'), 2)
        self.assertIn("9:00 AM", cell)
        self.assertIn("12:00 PM", cell)
        availability = self.client.get(f"/employee/private-rentals?month={start:%Y-%m}", base_url=origin)
        self.assertIn(f'{start:%B %-d, %Y}, 2 open'.encode(), availability.data)

        single = publish(dates=[(end + timedelta(days=1)).isoformat()], sessions=sessions[:1])
        self.assertEqual(single.status_code, 302)
        self.assertIn((end + timedelta(days=1)).isoformat(), single.location)

    def test_calendar_bulk_removal_requires_review_and_keeps_protected_events(self):
        first = self.today + timedelta(days=91)
        second = first + timedelta(days=1)
        with self.app.app_context():
            other = Track(name="Other track", city="Bristol", state="TN")
            db.session.add(other)
            db.session.flush()
            events = [
                Event(track_id=self.track_id, event_date=first, event_name="Empty event"),
                Event(track_id=self.track_id, event_date=second, event_name="Another empty event"),
                Event(track_id=self.track_id, event_date=first, event_name="Late registration"),
                Event(track_id=self.track_id, event_date=second, event_name="Paid signup"),
                Event(track_id=self.track_id, event_date=second, event_name="Private event", event_type="private"),
                Event(track_id=other.id, event_date=second, event_name="Unrelated track event"),
            ]
            db.session.add_all(events)
            db.session.flush()
            empty, another_empty, late, paid, private, unrelated = [event.id for event in events]
            db.session.add(DriverTicketOrder(event_id=paid, user_id=self.driver_ids[0], car_id=self.car_ids[0],
                                             payment_status="paid"))
            db.session.commit()

        origin = "https://localhost"
        calendar = f"/employee/events?month={first:%Y-%m}"
        route = f"/employee/events/calendar-actions?month={first:%Y-%m}"
        with self.client.session_transaction(base_url=origin) as session:
            session.update(self.staff_web_session)
        page = self.client.get(calendar, base_url=origin)
        csrf_token = PageMarkup(page.get_data(as_text=True)).csrf_token
        headers = {"Referer": origin + calendar}
        preview = self.client.post(route, base_url=origin, headers=headers, data={
            "csrf_token": csrf_token, "dates": f"{first},{second}", "action": "remove",
        })
        self.assertEqual(preview.status_code, 200)
        self.assertIn(b"Has tickets or orders", preview.data)
        self.assertIn(b"Private rental event", preview.data)
        self.assertNotIn(b"Unrelated track event", preview.data)
        review = re.search(r'name="review" value="([^"]+)"', preview.get_data(as_text=True)).group(1)
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Event, empty))
            db.session.add(EventRegistration(event_id=late, user_id=self.driver_ids[0], car_id=self.car_ids[0],
                                             checkin_code="late-registration"))
            db.session.commit()
        confirmation = self.client.post(route, base_url=origin, headers=headers, data={
            "csrf_token": csrf_token, "review": review, "target": [empty, another_empty, late, paid, private, unrelated],
        })
        self.assertEqual(confirmation.status_code, 302)
        with self.app.app_context():
            self.assertIsNone(db.session.get(Event, empty))
            self.assertIsNone(db.session.get(Event, another_empty))
            self.assertTrue(all(db.session.get(Event, item) is not None for item in (late, paid, private, unrelated)))

    def test_clear_events_includes_rental_openings_and_keeps_cleared_sessions_off_calendar(self):
        today = self.today + timedelta(days=90)
        day = today + timedelta(days=1)
        offset = (day - self.today).days
        with self.app.app_context():
            db.session.add(PrivateRentalPolicy(track_id=self.track_id, enabled=True, booking_days=3,
                                               start_time=time(9), end_time=time(12), price_cents=25000, driver_limit=10))
            manual_id = self.slot("Manual practice", offset, hour=13).id
            existing_hold = self.slot("In checkout", offset, hour=16)
            held_id = existing_hold.id
            self.book(existing_hold, self.driver_ids[1])
            later_hold_id = self.slot("New checkout", offset, hour=18).id
            db.session.commit()

        origin = "https://localhost"
        calendar = f"/employee/events?month={day:%Y-%m}"
        route = f"/employee/events/calendar-actions?month={day:%Y-%m}"
        with self.client.session_transaction(base_url=origin) as session:
            session.update(self.staff_web_session)
        with patch("racetrack.services.rental_calendar_service.rental_today", return_value=today):
            page = self.client.get(calendar, base_url=origin)
            self.assertIn(b"Manual practice", page.data)
            csrf_token = PageMarkup(page.get_data(as_text=True)).csrf_token
            headers = {"Referer": origin + calendar}
            preview = self.client.post(route, base_url=origin, headers=headers, data={
                "csrf_token": csrf_token, "dates": day.isoformat(), "action": "remove",
            })
            self.assertIn(b"Manual practice", preview.data)
            self.assertIn(b"Private track rental", preview.data)
            self.assertIn(b"Has a booking or checkout", preview.data)
            review = re.search(r'name="review" value="([^\"]+)"', preview.get_data(as_text=True)).group(1)
            with self.app.app_context():
                auto_id = PrivateRentalSlot.query.filter_by(track_id=self.track_id, slot_date=day, automatic=True).one().id
                self.book(db.session.get(PrivateRentalSlot, later_hold_id), self.driver_ids[0])
                db.session.commit()
            cleared = self.client.post(route, base_url=origin, headers=headers, data={
                "csrf_token": csrf_token, "review": review,
                "target": [f"rental-{item}" for item in (auto_id, manual_id, held_id, later_hold_id)],
            }, follow_redirects=True)
            self.assertIn(b"Cleared 2 private rental openings.", cleared.data)
            self.assertIn(b"1 changed after review and were skipped.", cleared.data)
            self.assertNotIn(b"Manual practice", cleared.data)
            with self.app.app_context():
                refresh_rental_calendar(self.track_id)
                self.assertFalse(db.session.get(PrivateRentalSlot, auto_id).is_active)
                self.assertFalse(db.session.get(PrivateRentalSlot, manual_id).is_active)
                self.assertTrue(db.session.get(PrivateRentalSlot, held_id).is_active)
                self.assertTrue(db.session.get(PrivateRentalSlot, later_hold_id).is_active)
                self.assertIsNone(db.session.get(PrivateRentalDateOverride, (self.track_id, day)))
                self.assertTrue(PrivateRentalSlot.query.filter_by(track_id=self.track_id, slot_date=today, is_active=True).count())
            added = self.client.post(self.staff_route + "/schedule", headers=self.staff_headers, json={
                "mode": "dates", "dates": [day.isoformat()], "sessions": [
                    {"start_time": "09:00", "end_time": "12:00", "price": "150.00", "driver_limit": 8},
                ],
            })
            self.assertEqual(added.status_code, 200, added.json)
            self.assertEqual(added.json["result"]["added"], 1)
            with self.app.app_context():
                slot = db.session.get(PrivateRentalSlot, auto_id)
                self.assertEqual((slot.is_active, slot.automatic, slot.price_cents), (True, False, 15000))

    def test_calendar_prefills_public_event_for_one_upcoming_date(self):
        day = self.today + timedelta(days=14)
        origin = "https://localhost"
        calendar = f"/employee/events?month={day:%Y-%m}"
        route = f"/employee/events/calendar-actions?month={day:%Y-%m}"
        with self.client.session_transaction(base_url=origin) as session:
            session.update(self.staff_web_session)
        page = self.client.get(calendar, base_url=origin)
        self.assertIn(b"Create public event", page.data)
        token = PageMarkup(page.get_data(as_text=True)).csrf_token

        def start_event(dates):
            return self.client.post(route, base_url=origin, headers={"Referer": origin + calendar}, data={
                "csrf_token": token, "action": "create-public", "dates": dates,
            })

        valid = start_event(day.isoformat())
        self.assertEqual(valid.location, f"/employee/events/new?date={day}")
        form = self.client.get(valid.location, base_url=origin)
        self.assertEqual(form.status_code, 200)
        self.assertRegex(form.get_data(as_text=True), rf'<input[^>]*name="event_date"[^>]*value="{day}"')
        self.assertIn(b'<option selected value="public">Public event</option>', form.data)
        self.assertEqual(start_event(f"{day},{day + timedelta(days=1)}").location, calendar)
        self.assertEqual(start_event((self.today - timedelta(days=1)).isoformat()).location, calendar)
        rentals = self.client.get(f"/employee/private-rentals?month={day:%Y-%m}&day={day}", base_url=origin)
        self.assertIn(f'href="/employee/events/new?date={day}"'.encode(), rentals.data)

    def test_calendar_selection_prefills_wizard_and_reopens_only_selected_dates(self):
        first = (self.today + timedelta(days=91)).replace(day=10)
        second = first + timedelta(days=1)
        third = second + timedelta(days=1)
        offset = (first - self.today).days
        with self.app.app_context():
            self.slot("Manual opening", offset)
            self.slot("Second manual opening", offset, hour=13)
            self.book(self.slot("Held opening", offset + 1), self.driver_ids[1])
            self.slot("Still closed", offset + 2)
            db.session.add_all([
                PrivateRentalDateOverride(track_id=self.track_id, date=first, blocked=True, start_time=time(10),
                                          end_time=time(12), price_cents=18000, driver_limit=12),
                PrivateRentalDateOverride(track_id=self.track_id, date=third, blocked=True),
            ])
            db.session.commit()

        origin = "https://localhost"
        calendar = f"/employee/events?month={first:%Y-%m}"
        route = f"/employee/events/calendar-actions?month={first:%Y-%m}"
        with self.client.session_transaction(base_url=origin) as session:
            session.update(self.staff_web_session)
        page = self.client.get(calendar, base_url=origin)
        csrf_token = PageMarkup(page.get_data(as_text=True)).csrf_token
        self.assertIn(b"Clear Events", page.data)
        self.assertIn(b"Add Private Day Slots", page.data)
        self.assertNotIn(b"Close private openings", page.data)
        self.assertNotIn(b"Review event removal", page.data)
        headers = {"Referer": origin + calendar}
        selected = {"csrf_token": csrf_token, "dates": f"{first},{second}"}
        wizard = self.client.post(route, base_url=origin, headers=headers, data={**selected, "action": "open"},
                                  follow_redirects=True)
        self.assertIn(f'data-picked-dates=\'["{first}", "{second}"]\''.encode(), wizard.data)
        serializer = URLSafeTimedSerializer(self.app.secret_key, salt="office-calendar-action")
        old_review = serializer.dumps({"track": self.track_id, "account": self.staff_web_session["_user_id"],
                                       "action": "close", "targets": [first.isoformat(), second.isoformat()]})
        self.client.post(route, base_url=origin, headers=headers, data={
            "csrf_token": csrf_token, "review": old_review, "target": [first.isoformat(), second.isoformat()],
        })
        listings = f"{self.route}/private-rentals"
        driver = self.client.get(listings, headers=self.driver_headers)
        self.assertFalse(any(row["date"] == first.isoformat() for row in driver.json["rentals"]))
        hold = self.client.get(listings, headers=self.other_headers)
        self.assertTrue(any(row["date"] == second.isoformat() and row["status"] == "held" for row in hold.json["rentals"]))
        rental_calendar = f"/employee/private-rentals?month={first:%Y-%m}"
        page = self.client.get(rental_calendar, base_url=origin)
        self.assertIn(b"Reopen closed dates (2)", page.data)
        reopened = self.client.post(route, base_url=origin, headers=headers,
                                    data={**selected, "action": "reopen"}, follow_redirects=True)
        self.assertIn(b"Reopened private availability on 1 date.", reopened.data)
        self.assertIn(b"Reopen closed dates (1)", self.client.get(rental_calendar, base_url=origin).data)
        driver = self.client.get(listings, headers=self.driver_headers)
        self.assertEqual(sum(row["date"] == first.isoformat() for row in driver.json["rentals"]), 2)
        self.assertFalse(any(row["date"] == third.isoformat() for row in driver.json["rentals"]))
        with self.app.app_context():
            rule = db.session.get(PrivateRentalDateOverride, (self.track_id, first))
            self.assertEqual((rule.blocked, rule.start_time, rule.price_cents), (False, time(10), 18000))

    def test_web_schedule_requires_approval_and_keeps_unschedulable_dates_closed(self):
        today = self.today + timedelta(days=88)
        first, conflict, public_day = [today + timedelta(days=offset) for offset in range(3)]
        with self.app.app_context():
            db.session.add(PrivateRentalPolicy(track_id=self.track_id, enabled=True, booking_days=4,
                                               start_time=time(9), end_time=time(17), price_cents=25000, driver_limit=10))
            automatic = self.slot("Prior automatic opening", 88, active=False)
            automatic.automatic = True
            automatic.end_time = time(17)
            slot_id = automatic.id
            self.slot("Existing manual opening", 89, hour=13)
            db.session.add(Event(track_id=self.track_id, event_date=public_day, event_name="Public race"))
            db.session.add_all([PrivateRentalDateOverride(track_id=self.track_id, date=day, blocked=True)
                                for day in (first, conflict, public_day)])
            db.session.commit()

        origin = "https://localhost"
        path = f"/employee/private-rentals/schedule?month={first:%Y-%m}"
        with self.client.session_transaction(base_url=origin) as session:
            session.update(self.staff_web_session)
        with patch("racetrack.services.rental_calendar_service.rental_today", return_value=today):
            page = self.client.get(path, base_url=origin)
            fields = {
                "csrf_token": PageMarkup(page.get_data(as_text=True)).csrf_token,
                "schedule": json.dumps({"mode": "dates", "dates": [day.isoformat() for day in (first, conflict, public_day)],
                                        "sessions": [{"start_time": "09:00", "end_time": "17:00",
                                                      "price": "195.00", "driver_limit": 12}]}),
            }
            headers = {"Referer": origin + path}
            warning = self.client.post(path, base_url=origin, headers=headers, data=fields)
            self.assertIn(b"Some dates are closed", warning.data)
            self.assertIn(f'name="approved_date" value="{first}"'.encode(), warning.data)
            self.assertNotIn(f'name="approved_date" value="{public_day}"'.encode(), warning.data)
            edited = self.client.post(path, base_url=origin, headers=headers, data={**fields, "intent": "edit"})
            self.assertIn(b"data-rental-wizard", edited.data)
            self.assertIn(b"195.00", edited.data)
            partial = self.client.post(path, base_url=origin, headers=headers,
                                       data={**fields, "intent": "reopen", "approved_date": first.isoformat()})
            self.assertIn(b"Some dates are closed", partial.data)
            with self.app.app_context():
                self.assertTrue(db.session.get(PrivateRentalDateOverride, (self.track_id, first)).blocked)
                self.assertFalse(db.session.get(PrivateRentalSlot, slot_id).is_active)
            result = self.client.post(path, base_url=origin, headers=headers, data={
                **fields, "intent": "reopen", "approved_date": [first.isoformat(), conflict.isoformat()],
            })
            self.assertIn(b"1 opening added", result.data)
            self.assertIn(b"Reopened private availability on 1 date.", result.data)
            self.assertIn(b"2 openings skipped", result.data)
            with self.app.app_context():
                slot = db.session.get(PrivateRentalSlot, slot_id)
                self.assertEqual((slot.automatic, slot.is_active, slot.price_cents, slot.driver_limit), (False, True, 19500, 12))
                self.assertIsNone(db.session.get(PrivateRentalDateOverride, (self.track_id, first)))
                self.assertTrue(db.session.get(PrivateRentalDateOverride, (self.track_id, conflict)).blocked)
                self.assertTrue(db.session.get(PrivateRentalDateOverride, (self.track_id, public_day)).blocked)

    def test_mobile_create_private_event_requires_explicit_approval(self):
        day = self.today + timedelta(days=85)
        with self.app.app_context():
            db.session.add(PrivateRentalDateOverride(track_id=self.track_id, date=day, blocked=True))
            db.session.commit()
        body = {"event_type": "private", "name": "Private afternoon", "date": day.isoformat(),
                "start_time": "13:00", "end_time": "16:00", "driver_price": 200, "driver_capacity": 10}
        route = "/api/v1/mobile/staff/events"
        warning = self.client.post(route, headers=self.staff_headers, json=body)
        self.assertEqual(warning.status_code, 409, warning.json)
        self.assertEqual(warning.json["details"]["closed_dates"], [day.isoformat()])
        saved = self.client.post(route, headers=self.staff_headers, json={**body, "approved_closed_dates": [day.isoformat()]})
        self.assertEqual(saved.status_code, 201, saved.json)
        self.assertEqual((saved.json["slot"]["name"], saved.json["slot"]["price"]), (body["name"], 200.0))
        with self.app.app_context():
            self.assertIsNone(db.session.get(PrivateRentalDateOverride, (self.track_id, day)))

    def test_reopening_automatic_dates_restores_hours_around_public_events(self):
        today = self.today + timedelta(days=90)
        other_day = today + timedelta(days=1)
        with self.app.app_context(), patch("racetrack.services.rental_calendar_service.rental_today", return_value=today):
            db.session.add_all([
                PrivateRentalPolicy(track_id=self.track_id, enabled=True, booking_days=2,
                                    start_time=time(9), end_time=time(17), price_cents=25000, driver_limit=10),
                PrivateRentalDateOverride(track_id=self.track_id, date=today, blocked=True, start_time=time(11),
                                          end_time=time(15), price_cents=19500, driver_limit=8),
                PrivateRentalDateOverride(track_id=self.track_id, date=other_day, blocked=True),
                Event(track_id=self.track_id, event_date=other_day, event_name="Public event"),
            ])
            db.session.commit()
            self.assertEqual(reopen_rental_dates(self.track_id, [today, other_day]), 2)
            open_slot = PrivateRentalSlot.query.filter_by(track_id=self.track_id, is_active=True, automatic=True).one()
            self.assertEqual((open_slot.slot_date, open_slot.start_time, open_slot.end_time, open_slot.price_cents),
                             (today, time(11), time(15), 19500))

    @patch("racetrack.user_routes._safe_send_email")
    def test_rolling_schedule_keeps_the_second_session_bookable(self, send_email):
        today = self.today + timedelta(days=90)
        scheduled_event = today + timedelta(days=1)
        with self.app.app_context():
            db.session.add(Event(track_id=self.track_id, event_name="Public race", event_date=scheduled_event))
            db.session.commit()
        body = {"mode": "rolling", "booking_days": 2, "sessions": [
            {"start_time": "09:00", "end_time": "12:00", "price": "0", "driver_limit": 10},
            {"start_time": "12:00", "end_time": "16:00", "price": "0", "driver_limit": 15},
        ]}
        route = self.staff_route + f"/schedule?month={today:%Y-%m}"
        self.assertEqual(self.client.post(route, headers=self.driver_headers, json=body).status_code, 403)
        with patch("racetrack.services.rental_calendar_service.rental_today", return_value=today):
            configured = self.client.post(route, headers=self.staff_headers, json=body)
            self.assertEqual(configured.status_code, 200, configured.json)
            slots = configured.json["slots"]
            self.assertEqual([(row["date"], row["start_time"], row["driver_limit"]) for row in slots],
                             [(today.isoformat(), "09:00", 10), (today.isoformat(), "12:00", 15)])
            morning = self.client.post(f"{self.checkout}/slots/{slots[0]['id']}", headers=self.driver_headers,
                                       json={"car_id": self.car_ids[0], "price_cents": 0, "payment_method": "other"})
            self.assertEqual(morning.status_code, 201, morning.json)
            afternoon_rentals = self.client.get(f"{self.route}/private-rentals", headers=self.other_headers)
            available = [row["id"] for row in afternoon_rentals.json["rentals"] if row["date"] == today.isoformat()]
            self.assertEqual(available, [slots[1]["id"]])
            afternoon = self.client.post(f"{self.checkout}/slots/{slots[1]['id']}", headers=self.other_headers,
                                         json={"car_id": self.car_ids[1], "price_cents": 0, "payment_method": "other"})
            self.assertEqual(afternoon.status_code, 201, afternoon.json)
            self.assertNotEqual(morning.json["booking"]["event_id"], afternoon.json["booking"]["event_id"])
        self.assertEqual(send_email.call_count, 2)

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
        self.assertIsNone(booking["invite_url"])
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
        self.assertIn("/private-rentals/invite/", confirmed["invite_url"])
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

    @patch("racetrack.user_routes._safe_send_email")
    @patch("racetrack.user_routes.capture_paypal_order")
    @patch("racetrack.mobile_api.get_paypal_order")
    @patch("racetrack.user_routes.create_paypal_order")
    def test_paypal_app_switch_resumes_the_same_order_and_requires_approval(
        self, create, get_order, capture, send_email
    ):
        route = self.paid_slot("paypal")
        provider_order = {
            "id": "ORDER-TEST",
            "purchase_units": [{"payee": {"merchant_id": "TEST-MERCHANT"}}],
        }
        browser_url = "https://www.sandbox.paypal.com/checkoutnow"
        create.return_value = provider_order, browser_url
        get_order.return_value = provider_order
        capture.return_value = {"purchase_units": [{"payments": {"captures": [{
            "id": "CAPTURE-TEST", "status": "COMPLETED",
            "amount": {"currency_code": "USD", "value": "125.50"},
        }]}}]}
        checkout = {
            "car_id": self.car_ids[0], "price_cents": 12550,
            "payment_method": "paypal", "paypal_app_switch": True,
        }
        started = self.client.post(route, headers=self.driver_headers, json=checkout)
        self.assertEqual(started.status_code, 201, started.json)
        self.assertEqual(started.json["checkout_url"], browser_url)
        self.assertTrue(create.call_args.kwargs["include_payee"])
        session = started.json["paypal"]
        self.assertEqual(set(session), {"client_id", "merchant_id", "mode", "order_id", "return_url"})
        self.assertEqual((session["merchant_id"], session["mode"], session["order_id"]),
                         ("TEST-MERCHANT", "test", "ORDER-TEST"))
        callback = urlsplit(session["return_url"])
        self.assertEqual((callback.scheme, callback.netloc), ("https", "www.trackops.tech"))
        resumed = self.client.post(route, headers=self.driver_headers, json=checkout)
        self.assertEqual(resumed.json["paypal"]["order_id"], "ORDER-TEST")
        create.assert_called_once()

        headers = {"Accept": "application/json"}
        cancel = callback.path.rsplit("/", 1)[0] + "/cancel"
        self.assertEqual(self.client.get(cancel, headers=headers).status_code, 200)
        self.assertEqual(self.client.get(callback.path, headers=headers).status_code, 400)
        invalid = callback.path.rsplit("/", 2)[0] + "/invalid/return"
        self.assertEqual(self.client.get(f"{invalid}?token=ORDER-TEST", headers=headers).status_code, 401)
        self.assertEqual(self.client.get(f"{callback.path}?token=OTHER", headers=headers).status_code, 200)
        capture.assert_not_called()

        approved = f"{callback.path}?token=ORDER-TEST"
        result = self.client.get(approved, headers=headers)
        self.assertEqual(result.json["return_url"].split("?")[0], started.json["return_url"])
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get(approved).status_code, 302)
        capture.assert_called_once()
        send_email.assert_called_once()
