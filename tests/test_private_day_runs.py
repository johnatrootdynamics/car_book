"""Private days use the track's standard scanner and camera workflow."""

from datetime import date, datetime, time, timedelta
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from racetrack import csrf
from racetrack.camera_api import _serializer, camera_api_bp
from racetrack.employee_routes import employee_bp
from racetrack.mobile_api import _access_token, mobile_api_bp
from racetrack.models import (
    CameraDevice, Car, Employee, Event, EventRegistration, Inspection, InspectionRule, PrivateRentalBooking, PrivateRentalSlot,
    RfidTag, ScannerDevice, SocialPost, Track, TrackRun, TrackRunParticipant, User, db,
)
from racetrack.scanner_api import _token_serializer, scanner_api_bp
from racetrack.security import credential_fingerprint
from racetrack.services.demo_data_service import create_demo_track
from racetrack.services.rental_calendar_service import rental_today
from racetrack.services.run_service import expire_stale_track_states
from racetrack.services.track_time import event_end_utc
from test_browser_privacy import PageMarkup, make_privacy_test_app


class PrivateDayRunsTest(unittest.TestCase):
    origin = "https://localhost"

    def setUp(self):
        self.app = make_privacy_test_app()
        self.app.register_blueprint(employee_bp)
        for blueprint in (camera_api_bp, scanner_api_bp, mobile_api_bp):
            self.app.register_blueprint(blueprint)
            csrf.exempt(blueprint)
        self.app.config.update(S3_BUCKET="test", S3_API_ENDPOINT_URL="https://storage.example.test",
                               S3_ACCESS_KEY="test", S3_SECRET_KEY="test")
        self.client = self.app.test_client()
        with self.app.app_context():
            today = rental_today()
            demo = create_demo_track(today=today)
            owner, guest, visitor = User.query.order_by(User.id).limit(3).all()
            self.owner_handle = f"@{owner.public_username}"
            self.owner_name = f"{owner.first_name} {owner.last_name}"
            car = Car.query.filter_by(user_id=owner.id).first()
            guest_car = Car.query.filter_by(user_id=guest.id).first()
            # Use a dedicated track so no demo sessions compete for scanner observations.
            track = Track(name="Private run test track", city="Albany", state="NY")
            db.session.add(track)
            db.session.flush()
            slot = PrivateRentalSlot(track_id=track.id, slot_date=today + timedelta(days=1),
                                     start_time=time(9), end_time=time(16), driver_limit=3, price_cents=15000)
            event = Event(track_id=track.id, event_name="Private run test", event_type="private",
                          private_owner_user_id=owner.id, event_date=slot.slot_date,
                          event_start_time=slot.start_time, event_end_time=slot.end_time, driver_capacity=3)
            db.session.add_all([slot, event])
            db.session.flush()
            booking = PrivateRentalBooking(slot_id=slot.id, user_id=owner.id, car_id=car.id, event_id=event.id,
                                           status="confirmed", payment_status="paid", amount_cents=15000)
            host_registration = EventRegistration(event_id=event.id, user_id=owner.id, car_id=car.id,
                                                  checkin_code="DRT-PRIVATE-HOST", checked_in_at=datetime.utcnow())
            guest_registration = EventRegistration(event_id=event.id, user_id=guest.id, car_id=guest_car.id,
                                                   checkin_code="DRT-PRIVATE-GUEST")
            entrance = ScannerDevice(device_uuid="test-private-entrance", track_id=track.id,
                                     role="track_entrance", status="active")
            exit_scanner = ScannerDevice(device_uuid="test-private-exit", track_id=track.id,
                                         role="track_exit", status="active")
            camera = CameraDevice(device_uuid="test-private-camera", track_id=track.id, status="active")
            tag = RfidTag(epc="123ABC", public_serial="TEST-PRIVATE", activation_code_hash="test",
                         car_id=car.id, status="active")
            db.session.add_all([booking, host_registration, guest_registration, entrance, exit_scanner, camera, tag])
            db.session.flush()
            office = next(staff for staff in demo["track"].employees if staff.role == "office_staff")
            db.session.add(Inspection(event_registration_id=host_registration.id,
                                      inspected_by_employee_id=office.id, passed=True))
            db.session.commit()
            self.event_id, self.booking_id, self.today = event.id, booking.id, today
            self.private_day = f"/api/v1/mobile/driver/events/{event.id}"
            self.web_day = f"/user/events/{event.id}/my-event"
            self.headers = {name: {"Authorization": f"Bearer {_access_token(account)}"}
                            for name, account in (("owner", owner), ("guest", guest), ("visitor", visitor))}
            self.sessions = {name: {"_user_id": account.get_id(), "credential_version": credential_fingerprint(account)}
                             for name, account in (("owner", owner), ("guest", guest))}
            self.devices = {
                "entry": {"Authorization": f"Bearer {_token_serializer().dumps(entrance.device_uuid)}"},
                "exit": {"Authorization": f"Bearer {_token_serializer().dumps(exit_scanner.device_uuid)}"},
                "camera": {"Authorization": f"Bearer {_serializer().dumps(camera.device_uuid)}"},
            }

    def browser_login(self, role):
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(self.sessions[role])

    def test_mobile_active_run_voting_uses_event_setting_and_one_vote_per_run(self):
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            now = datetime.utcnow()
            first = TrackRun(track_id=event.track_id, event_id=event.id, status="active", started_at=now)
            second = TrackRun(track_id=event.track_id, event_id=event.id, status="active", started_at=now)
            db.session.add_all([first, second])
            db.session.commit()
            first_id, second_id = first.id, second.id

        def vote(run_id, value, role="owner"):
            return self.client.post(f"/api/v1/mobile/driver/events/{self.event_id}/runs/{run_id}/vote",
                                    headers=self.headers[role], json={"vote": value})

        self.assertEqual(vote(first_id, 1).status_code, 403)
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            event.run_voting_enabled = True
            db.session.commit()
        self.assertEqual(vote(first_id, 1, role="visitor").status_code, 403)
        self.assertEqual(vote(first_id, True).status_code, 400)
        self.assertEqual(vote(first_id, 1).json["votes"], {"up": 1, "down": 0, "mine": 1})

        self.browser_login("owner")
        live_page = self.client.get(self.web_day, base_url=self.origin)
        token = PageMarkup(live_page.get_data(as_text=True)).csrf_token
        duplicate = self.client.post(f"/user/events/{self.event_id}/runs/{first_id}/vote",
                                     base_url=self.origin, data={"csrf_token": token, "vote": -1},
                                     headers={"Referer": self.origin + self.web_day,
                                              "X-Requested-With": "XMLHttpRequest"})
        self.assertEqual(duplicate.json["message"], "You already rated this run.")
        self.assertEqual(vote(first_id, -1).status_code, 409)
        self.assertEqual(vote(second_id, -1).json["votes"], {"up": 0, "down": 1, "mine": -1})
        live = self.client.get(f"/api/v1/mobile/driver/events/{self.event_id}/live",
                               headers=self.headers["owner"]).json["live"]
        self.assertTrue(live["voting_enabled"])
        self.assertEqual({run["id"]: run["votes"]["mine"] for run in live["active_runs"]},
                         {first_id: 1, second_id: -1})
        with self.app.app_context():
            finished = db.session.get(TrackRun, first_id)
            finished.status = "completed"
            finished.ended_at = now + timedelta(seconds=55)
            db.session.commit()

        def feed(view, role, section):
            path = f"/api/v1/mobile/driver/events/{self.event_id}/{view}"
            return self.client.get(path, headers=self.headers[role]).json[section]

        for view in ("live", "history"):
            data = feed(view, "owner", view)
            self.assertTrue(data["voting_enabled"])
            self.assertEqual(data["runs"][0]["votes"]["mine"], 1)
        self.assertIsNone(feed("history", "guest", "history")["runs"][0]["votes"]["mine"])
        self.assertEqual(vote(first_id, -1).status_code, 409)
        self.assertEqual(vote(first_id, -1, role="guest").json["votes"], {"up": 1, "down": 1, "mine": -1})
        self.assertEqual(feed("history", "guest", "history")["runs"][0]["votes"]["mine"], -1)

        with self.app.app_context():
            db.session.get(Event, self.event_id).run_voting_enabled = False
            db.session.commit()
        self.assertFalse(feed("history", "guest", "history")["voting_enabled"])
        self.assertEqual(vote(first_id, -1, role="guest").status_code, 403)

    def test_entrance_groups_distinct_cars_and_overlapping_runs_close_independently(self):
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            owner = event.private_owner
            registration = EventRegistration.query.filter_by(event_id=event.id, user_id=owner.id).one()
            guest = EventRegistration.query.filter(
                EventRegistration.event_id == event.id, EventRegistration.user_id != owner.id,
            ).one()
            guest.checked_in_at = datetime.utcnow()
            office = Employee.query.filter_by(role="office_staff").first()
            office.track_id = event.track_id
            visitor = User.query.filter(User.id.notin_([owner.id, guest.user_id])).first()
            third_car = Car(user_id=visitor.id, car_year=2020, make="Ford", model="Mustang", color="Blue")
            db.session.add(third_car)
            db.session.flush()
            third = EventRegistration(event_id=event.id, user_id=visitor.id, car_id=third_car.id,
                                      checkin_code="DRT-THIRD-ENTRY", checked_in_at=datetime.utcnow())
            db.session.add(third)
            db.session.flush()
            for item, epc in ((guest, "BEEF02"), (third, "BEEF03")):
                db.session.add(Inspection(event_registration_id=item.id, inspected_by_employee_id=office.id, passed=True))
                db.session.add(RfidTag(epc=epc, public_serial=epc, activation_code_hash="test",
                                       car_id=item.car_id, status="active"))
            db.session.commit()
            car_ids = [registration.car_id, guest.car_id, third.car_id]
            track_id = event.track_id
            start = datetime.combine(event.event_date, time(17))
            self.assertEqual(event.track.run_gap_seconds, 8)
            staff_session = {"_user_id": office.get_id(), "credential_version": credential_fingerprint(office)}

        def scan(epc, seconds, reader="entry"):
            observed = start + timedelta(seconds=seconds)
            data = {"event_id": f"{reader}-{seconds}", "epc": epc, "observed_at": observed.isoformat() + "Z"}
            response = self.client.post("/api/v1/scanners/observations", headers=self.devices[reader], json=data)
            self.assertEqual(response.json["results"][0]["status"], "accepted")

        scan("123ABC", 0)
        scan("BEEF02", 8)
        scan("123ABC", 15)
        scan("BEEF03", 17)
        with self.app.app_context():
            first, second = TrackRun.query.order_by(TrackRun.started_at).all()
            self.assertEqual([entry.car_id for entry in first.participants], car_ids[:2])
            self.assertEqual([entry.car_id for entry in second.participants], car_ids[2:])
            self.assertEqual((first.status, second.status), ("active", "active"))
            first_id, second_id = first.id, second.id

        self.browser_login("owner")
        live = self.client.get(f"/user/events/{self.event_id}/live/state", base_url=self.origin)
        self.assertIn(f'id="run-{first_id}"', live.json["current_html"])
        self.assertIn(f'id="run-{second_id}"', live.json["current_html"])
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(staff_session)
        employee_live = self.client.get(f"/employee/events/{self.event_id}/live-track/data", base_url=self.origin)
        self.assertEqual({car["car_id"]: car["run_id"] for car in employee_live.json["cars"]},
                         dict(zip(car_ids, (first_id, first_id, second_id))))

        scan("BEEF02", 40, reader="exit")
        with self.app.app_context(), patch("racetrack.services.run_service.datetime") as clock:
            clock.utcnow.return_value = start + timedelta(seconds=70)
            self.assertEqual(expire_stale_track_states(track_id), 1)
            first, second = TrackRun.query.order_by(TrackRun.started_at).all()
            self.assertEqual((first.status, first.ended_at), ("completed", start + timedelta(seconds=70)))
            self.assertEqual(second.status, "active")
            clock.utcnow.return_value = start + timedelta(seconds=72)
            self.assertEqual(expire_stale_track_states(track_id), 1)
            self.assertEqual(second.status, "completed")

        profile = self.client.get("/employee/track-profile", base_url=self.origin)
        csrf_token = PageMarkup(profile.get_data(as_text=True)).csrf_token
        saved = self.client.post("/employee/track/run-gap", base_url=self.origin,
                                 headers={"Referer": self.origin + "/employee/track-profile"},
                                 data={"csrf_token": csrf_token, "run_gap_seconds": 12})
        self.assertEqual(saved.status_code, 302)
        scan("123ABC", 80)
        scan("BEEF02", 91)
        with self.app.app_context():
            track = db.session.get(Track, track_id)
            self.assertEqual(track.run_gap_seconds, 12)
            current_run = TrackRun.query.filter_by(track_id=track_id, status="active").one()
            self.assertEqual([entry.car_id for entry in current_run.participants], car_ids[:2])

    def test_owner_can_edit_only_name_and_notes(self):
        endpoint = self.private_day + "/private-details"
        self.assertEqual(self.client.patch(endpoint, headers=self.headers["guest"], json={"name": "Guest edit"}).status_code, 404)
        self.assertEqual(self.client.patch(endpoint, headers=self.headers["owner"],
                                          json={"name": "Change this too", "driver_capacity": 10}).status_code, 400)
        saved = self.client.patch(endpoint, headers=self.headers["owner"], json={
            "name": " Owner track session ", "guest_notes": "Meet at the paddock.",
        })
        self.assertEqual(saved.json, {"name": "Owner track session", "guest_notes": "Meet at the paddock."})
        guest = self.client.get(self.private_day, headers=self.headers["guest"]).json["event"]
        self.assertFalse(guest["can_edit_private_day"])
        self.assertEqual(guest["guest_notes"], "Meet at the paddock.")
        self.assertEqual(guest["checklist"], {"waiver": "not_required", "checked_in": False, "inspection": "not_started"})
        owner = self.client.get(self.private_day, headers=self.headers["owner"]).json["event"]
        self.assertEqual(owner["checklist"], {"waiver": "not_required", "checked_in": True, "inspection": "passed"})
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            booking = db.session.get(PrivateRentalBooking, self.booking_id)
            self.assertEqual((event.event_date, event.event_start_time, event.driver_capacity, booking.amount_cents),
                             (self.today + timedelta(days=1), time(9), 3, 15000))

        self.browser_login("owner")
        page = self.client.get(self.web_day, base_url=self.origin)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Edit private day", page.data)
        self.assertIn(b"Run history", page.data)
        self.assertIn(b"4 of 4 complete", page.data)
        hero = page.data.split(b'<header class="event-owned-header has-driver-ticket">', 1)[1].split(b'</header>', 1)[0]
        self.assertIn(b'id="event-tickets"', hero)
        self.assertIn(b'<img src="/user/events/' + str(self.event_id).encode() + b'/tickets/DRT-PRIVATE-HOST/qr.png"', hero)
        token = PageMarkup(page.get_data(as_text=True)).csrf_token
        result = self.client.post(f"/user/events/{self.event_id}/private-details", base_url=self.origin,
                                  headers={"Referer": self.origin + self.web_day},
                                  data={"csrf_token": token, "name": "Web edit", "guest_notes": ""})
        self.assertEqual(result.status_code, 302)
        self.browser_login("guest")
        page = self.client.get(self.web_day, base_url=self.origin)
        self.assertIn(b"Web edit", page.data)
        self.assertNotIn(b"Edit private day", page.data)

    def test_night_runs_use_the_same_track_time_and_report_denied_scans(self):
        event_day = date(2026, 12, 18)
        started_at = datetime(2026, 12, 19, 2, 43, 21)
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            event.event_date = event_day
            event.event_start_time, event.event_end_time = time.min, time(23, 30)
            guest_registration = EventRegistration.query.filter(
                EventRegistration.event_id == event.id,
                EventRegistration.user_id != event.private_owner_user_id,
            ).one()
            db.session.add(RfidTag(epc="BEEF02", public_serial="UNINSPECTED", activation_code_hash="test",
                                   car_id=guest_registration.car_id, status="active"))
            run = TrackRun(track_id=event.track_id, event_id=event.id, status="completed",
                           started_at=started_at, ended_at=started_at + timedelta(seconds=20))
            db.session.add(run)
            office = Employee.query.filter_by(role="office_staff").first()
            office.track_id = event.track_id
            db.session.commit()
            run_id = run.id
            staff_session = {"_user_id": office.get_id(), "credential_version": credential_fingerprint(office)}

        with patch("racetrack.scanner_api.datetime", wraps=datetime) as clock:
            clock.utcnow.return_value = datetime(2026, 12, 19, 2, 53, 57)
            observation = self.client.post("/api/v1/scanners/observations", headers=self.devices["entry"], json={
                "event_id": "uninspected-entry", "epc": "BEEF02", "observed_at": "2026-12-19T02:53:57Z",
            })
        self.assertEqual(observation.json["results"][0]["status"], "denied")
        denied_reason = "Driver has not checked in; Event inspection has not been passed"
        self.assertEqual(observation.json["results"][0]["reason"], denied_reason)

        self.browser_login("owner")
        driver_page = self.client.get(self.web_day, base_url=self.origin)
        self.assertIn(b"9:43 PM\xe2\x80\x939:43 PM EST", driver_page.data)
        self.assertNotIn(b"2:43 AM", driver_page.data)
        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(staff_session)
        eastern = ZoneInfo("America/New_York")
        before_end = datetime(2026, 12, 18, 21, 59, tzinfo=eastern)
        with patch("racetrack.services.track_time.track_now", return_value=before_end):
            history = self.client.get(f"/employee/events/{self.event_id}/run-history", base_url=self.origin)
            staff_live = self.client.get(f"/employee/events/{self.event_id}/live-track", base_url=self.origin)
            live_data = self.client.get(f"/employee/events/{self.event_id}/live-track/data", base_url=self.origin)
        self.assertIn(f"Run #{run_id}".encode(), history.data)
        self.assertIn(b"9:43:21 PM", history.data)
        self.assertNotIn(b"2:43:21 AM", history.data)
        self.assertIn(b"data-live-event-status>Event</span>", staff_live.data)
        self.assertIn(b'timeZone: "America/New_York"', staff_live.data)
        scanner_feed = self.client.get("/employee/scanners/data", base_url=self.origin).json["observations"]
        self.assertEqual(scanner_feed[0]["reason"], denied_reason)
        self.assertEqual(live_data.json["count"], 0)
        self.assertFalse(live_data.json["event_is_past"])
        with patch("racetrack.services.track_time.track_now", return_value=before_end.replace(hour=23, minute=31)):
            staff_live = self.client.get(f"/employee/events/{self.event_id}/live-track", base_url=self.origin)
            live_data = self.client.get(f"/employee/events/{self.event_id}/live-track/data", base_url=self.origin)
        self.assertIn(b"data-live-event-status>Past event</span>", staff_live.data)
        self.assertTrue(live_data.json["event_is_past"])

    def test_event_cutoff_closes_live_run_and_rejects_late_scans(self):
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            # A missing start time must not bypass the configured end.
            event.event_start_time = None
            event.event_end_time = time(16)
            cutoff = event_end_utc(event)
            db.session.commit()
        entrance = "/api/v1/scanners/observations"
        started = cutoff - timedelta(seconds=5)

        def scan(scan_id, observed_at, received_at):
            with patch("racetrack.scanner_api.datetime", wraps=datetime) as clock:
                clock.utcnow.return_value = received_at
                response = self.client.post(entrance, headers=self.devices["entry"], json={
                    "event_id": scan_id, "epc": "123ABC", "observed_at": observed_at.isoformat() + "Z",
                })
            return response.json["results"][0]

        self.assertEqual(scan("before-end", started, started)["status"], "accepted")
        with patch("racetrack.services.run_service.datetime", wraps=datetime) as clock:
            clock.utcnow.return_value = cutoff - timedelta(seconds=1)
            live = self.client.get(self.private_day + "/live", headers=self.headers["owner"]).json["live"]
            self.assertEqual(live["count"], 1)
            original_id = live["active_run"]["id"]

            # The normal scanner heartbeat closes the run, even without a live page open.
            clock.utcnow.return_value = cutoff
            self.assertEqual(self.client.post("/api/v1/scanners/heartbeat", headers=self.devices["entry"],
                                              json={"reader_connected": True}).status_code, 200)
            live = self.client.get(self.private_day + "/live", headers=self.headers["owner"]).json["live"]
            self.assertEqual((live["count"], live["active_runs"]), (0, []))
            self.assertEqual(live["runs"][0]["id"], original_id)
            self.assertEqual(live["runs"][0]["ended_at"], cutoff.isoformat())

        for scan_id, observed_at in (("at-end", cutoff), ("queued-entry", started),
                                     ("after-end", cutoff + timedelta(seconds=1))):
            with self.subTest(scan_id=scan_id):
                outcome = scan(scan_id, observed_at, cutoff + timedelta(seconds=2))
                self.assertEqual((outcome["status"], outcome["reason"]),
                                 ("denied", "Outside configured event hours"))
        with self.app.app_context():
            run = TrackRun.query.filter_by(event_id=self.event_id).one()
            self.assertEqual((run.status, run.ended_at, run.participants[0].exited_at),
                             ("completed", cutoff, cutoff))

    def test_inspection_picker_uses_track_time_and_scheduled_end(self):
        event_day = date(2026, 12, 18)
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            event.event_date = event_day
            event.event_end_time = time(23, 30)
            office = Employee.query.filter_by(role="office_staff").first()
            office.track_id = event.track_id
            guest = EventRegistration.query.filter_by(event_id=event.id, checkin_code="DRT-PRIVATE-GUEST").one()
            guest.checked_in_at = datetime(2026, 12, 19, 1)
            db.session.add(InspectionRule(track_id=event.track_id, rule_text="Secure battery"))
            db.session.commit()
            guest_id = guest.id
            staff_session = {"_user_id": office.get_id(), "credential_version": credential_fingerprint(office)}

        with self.client.session_transaction(base_url=self.origin) as session:
            session.update(staff_session)

        hub = "/employee/inspections"
        selected = f"{hub}?event_id={self.event_id}"
        now = datetime(2026, 12, 18, 21, 59, tzinfo=ZoneInfo("America/New_York"))
        with patch("racetrack.employee_routes.date", wraps=date) as server_date:
            server_date.today.return_value = date(2026, 12, 19)
            with patch("racetrack.employee_routes.track_now", return_value=now):
                queue = self.client.get(hub, base_url=self.origin)
                self.assertIn(b"Private run test (Today)", queue.data)
                self.assertIn(b"Inspect vehicle", queue.data)
                response = self.client.get(selected + "&lookup=DRT-PRIVATE-GUEST", base_url=self.origin)
                self.assertEqual(response.location, f"/employee/events/{self.event_id}/inspections/{guest_id}?return_to=hub")
                form = self.client.get(response.location, base_url=self.origin)
                self.assertIn(b"Secure battery", form.data)
            with patch("racetrack.employee_routes.track_now", return_value=now.replace(hour=23, minute=31)):
                queue = self.client.get(hub, base_url=self.origin)
                self.assertNotIn(b"Private run test (Today)", queue.data)
                self.assertEqual(self.client.get(selected, base_url=self.origin).location, hub)

    def test_same_day_event_moves_to_previous_and_replaces_the_live_view_at_cutoff(self):
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            event.event_date = self.today
            db.session.commit()
        cutoff = datetime.combine(self.today, time(16), tzinfo=ZoneInfo("America/New_York"))
        self.browser_login("owner")
        my_events = "/user/spectator/events?view=mine"
        live_state = f"/user/events/{self.event_id}/live/state"
        events_api = "/api/v1/mobile/driver/events?include_past=1"

        with patch("racetrack.user_routes.track_now") as web_clock, patch("racetrack.services.track_time.track_now") as clock:
            web_clock.return_value = clock.return_value = cutoff - timedelta(seconds=1)
            upcoming = self.client.get(my_events, base_url=self.origin).get_data(as_text=True).split("Previous events")[0]
            self.assertIn(self.web_day, upcoming)
            live = self.client.get(live_state, base_url=self.origin).json
            self.assertIn("The track is clear", live["current_html"])
            before = self.client.get(self.private_day + "/live", headers=self.headers["owner"]).json
            self.assertFalse(before["event"]["has_ended"])

            web_clock.return_value = clock.return_value = cutoff
            versions = {"current": live["current_version"], "history": live["history_version"]}
            refreshed = self.client.get(live_state, base_url=self.origin, query_string=versions).json
            self.assertIn("Event ended", refreshed["current_html"])
            self.assertIn('href="#run-history"', refreshed["current_html"])
            self.assertNotIn("The track is clear", refreshed["current_html"])
            self.assertNotIn("history_html", refreshed)
            page = self.client.get(self.web_day, base_url=self.origin).get_data(as_text=True)
            self.assertIn('class="audience-event-ended"', page)
            self.assertIn('id="run-history"', page)

            listing = self.client.get(my_events, base_url=self.origin).get_data(as_text=True)
            upcoming, previous = listing.split("Previous events", 1)
            self.assertNotIn(self.web_day, upcoming)
            self.assertIn(self.web_day, previous)
            self.assertIn("Event ended", previous)
            events = self.client.get(events_api, headers=self.headers["owner"]).json["events"]
            self.assertTrue(next(event for event in events if event["id"] == self.event_id)["has_ended"])
            history = self.client.get(self.private_day + "/history", headers=self.headers["owner"])
            self.assertEqual(history.status_code, 200)
            self.assertTrue(history.json["event"]["has_ended"])

    def test_live_run_fragments_refresh_when_a_driver_username_changes(self):
        contact_details = (self.owner_name, "private-run-driver@example.test", "202-555-0198")
        now = datetime.utcnow()
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            event.run_voting_enabled = True
            driver = event.private_owner
            driver.email, driver.phone = contact_details[1:]
            staff = Employee.query.filter_by(role="office_staff").first()
            staff.track_id = event.track_id
            car = Car.query.filter_by(user_id=driver.id).first()
            completed = TrackRun(event=event, track_id=event.track_id, status="completed",
                                 started_at=now - timedelta(minutes=10), ended_at=now - timedelta(minutes=5))
            active = TrackRun(event=event, track_id=event.track_id, status="active", started_at=now)
            for run in (completed, active):
                run.participants.append(TrackRunParticipant(driver=driver, car=car, entered_at=run.started_at))
            db.session.add_all([active, completed])
            db.session.commit()
            completed_id = completed.id
            staff_headers = {"Authorization": f"Bearer {_access_token(staff)}"}

        self.browser_login("guest")
        state_url = f"/user/events/{self.event_id}/live/state"
        fresh = self.client.get(state_url, base_url=self.origin).json
        versions = {"current": fresh["current_version"], "history": fresh["history_version"]}
        unchanged = self.client.get(state_url, base_url=self.origin, query_string=versions).json
        self.assertNotIn("current_html", unchanged)
        self.assertNotIn("history_html", unchanged)

        page = self.client.get(self.web_day, base_url=self.origin)
        self.assertTrue(page.cache_control.private and page.cache_control.no_store)
        token = PageMarkup(page.get_data(as_text=True)).csrf_token
        with self.app.app_context():
            db.session.get(Event, self.event_id).private_owner.username = "renamed-racer"
            db.session.commit()

        refreshed = self.client.get(state_url, base_url=self.origin, query_string=versions).json
        for field in ("current_html", "history_html"):
            self.assertIn("@renamed-racer", refreshed[field])
            for value in (*contact_details, self.owner_handle):
                self.assertNotIn(value, refreshed[field])

        vote = self.client.post(
            f"/user/events/{self.event_id}/runs/{completed_id}/vote", base_url=self.origin,
            headers={"Referer": self.origin + self.web_day, "X-Requested-With": "XMLHttpRequest"},
            data={"csrf_token": token, "vote": 1},
        ).json
        self.assertTrue(vote["ok"])
        self.assertNotIn("current_version", vote)
        self.assertNotIn("history_version", vote)

        attendee = self.client.get(self.private_day + "/history", headers=self.headers["guest"])
        self.assertEqual(attendee.json["history"]["runs"][0]["participants"][0]["driver"], "@renamed-racer")
        for value in contact_details:
            self.assertNotIn(value.encode(), attendee.data)
        staff = self.client.get(f"/api/v1/mobile/staff/events/{self.event_id}/operations/history", headers=staff_headers)
        completed = next(run for run in staff.json["history"]["runs"] if run["id"] == completed_id)
        self.assertEqual(completed["participants"][0]["driver"], self.owner_name)

    @patch("racetrack.camera_api.build_presigned_upload_url", return_value="https://storage.example.test/upload")
    def test_rfid_and_camera_create_a_private_run_visible_to_attendees(self, _upload):
        with self.app.app_context():
            event = db.session.get(Event, self.event_id)
            event.event_date = self.today
            event.event_start_time, event.event_end_time = time.min, time.max
            db.session.commit()
        observed_at = datetime.utcnow()
        for role in ("owner", "guest"):
            self.assertEqual(self.client.get(self.private_day + "/live", headers=self.headers[role]).status_code, 200)
        self.assertEqual(self.client.get(self.private_day + "/live", headers=self.headers["visitor"]).status_code, 403)
        self.assertEqual(self.client.get(self.private_day + "/history", headers=self.headers["visitor"]).status_code, 403)
        scan = "/api/v1/scanners/observations"
        camera_path = "/api/v1/cameras"
        entrance = self.client.post(scan, headers=self.devices["entry"], json={
            "observations": [{"event_id": "private-entry", "epc": "123ABC", "observed_at": observed_at.isoformat() + "Z"}],
        })
        self.assertEqual(entrance.json["results"][0]["status"], "accepted")
        heartbeat = self.client.post(camera_path + "/heartbeat", headers=self.devices["camera"], json={"camera_connected": True})
        command = heartbeat.json["command"]
        self.assertEqual(command["action"], "record")
        run_id = command["run_id"]
        live = self.client.get(self.private_day + "/live", headers=self.headers["guest"]).json["live"]
        self.assertEqual((live["count"], live["active_run"]["id"]), (1, run_id))
        self.assertIsNone(live["cars"][0]["scanner"])
        self.assertEqual(live["cars"][0]["driver"], self.owner_handle)
        self.assertEqual(live["active_run"]["participants"][0]["driver"], self.owner_handle)

        exited = self.client.post(scan, headers=self.devices["exit"], json={
            "observations": [{"event_id": "private-exit", "epc": "123ABC",
                              "observed_at": (observed_at + timedelta(seconds=1)).isoformat() + "Z"}],
        })
        self.assertEqual(exited.json["results"][0]["status"], "accepted")
        completed = self.client.post(camera_path + "/heartbeat", headers=self.devices["camera"], json={
            "capture_since": observed_at.isoformat() + "Z",
        })
        self.assertEqual([run["id"] for run in completed.json["completed_runs"]], [run_id])
        run_camera = f"{camera_path}/runs/{run_id}"
        upload = self.client.post(run_camera + "/upload-request", headers=self.devices["camera"],
                                  json={"source_key": "split-screen", "source_name": "Track cameras"})
        object_key = upload.json["object_key"]
        self.assertEqual(self.client.post(run_camera + "/upload-complete", headers=self.devices["camera"],
                                          json={"source_key": "split-screen", "object_key": object_key}).status_code, 200)
        with patch("racetrack.mobile_api._mobile_asset_url", return_value="https://storage.example.test/replay"):
            history = self.client.get(self.private_day + "/history", headers=self.headers["owner"]).json["history"]
        run = history["runs"][0]
        self.assertEqual((run["id"], run["status"], run["videos"][0]["status"]), (run_id, "completed", "ready"))
        self.assertEqual(run["participants"][0]["driver"], self.owner_handle)
        self.assertEqual(run["videos"][0]["url"], "https://storage.example.test/replay")
        self.assertEqual(self.client.post(f"/api/v1/mobile/driver/runs/{run_id}/share",
                                          headers=self.headers["owner"]).json["error"], "private_run")
        with self.app.app_context():
            run = db.session.get(TrackRun, run_id)
            db.session.add(SocialPost(user_id=run.participants[0].driver_id, event_id=run.event_id, track_run_id=run.id,
                                      post_type="run_share", title="Old private share", body="Private footage"))
            db.session.commit()
        feed = self.client.get("/api/v1/mobile/driver/community", headers=self.headers["owner"])
        self.assertNotIn(b"Old private share", feed.data)
        self.browser_login("guest")
        page = self.client.get(self.web_day, base_url=self.origin)
        self.assertIn(b"Track cameras", page.data)
        self.assertIn(self.owner_handle.encode(), page.data)
        self.assertNotIn(self.owner_name.encode(), page.data)
        self.assertNotIn(b"Share to My feed", page.data)
