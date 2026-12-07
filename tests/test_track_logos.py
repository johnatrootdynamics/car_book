"""Exercise office logo management and driver rental tiles with sample images."""

from datetime import time, timedelta
from io import BytesIO
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError
from PIL import Image

from racetrack import csrf
from racetrack.employee_routes import employee_bp
from racetrack.mobile_api import _access_token, _local_today, mobile_api_bp
from racetrack.models import Employee, PrivateRentalSlot, Track, User, db
from racetrack.security import credential_fingerprint
from racetrack.services.demo_data_service import create_demo_track
from test_browser_privacy import PageMarkup, make_privacy_test_app


def sample_logo():
    image = BytesIO()
    Image.new("RGBA", (768, 384), (18, 32, 55, 90)).save(image, format="PNG")
    image.seek(0)
    return image, "sample-logo.png"


class TrackLogoTest(unittest.TestCase):
    mobile_logo = "/api/v1/mobile/staff/settings/track/logo"
    web_logo = "/employee/track-profile/logo"

    def setUp(self):
        self.app = make_privacy_test_app(secure_cookies=False)
        self.app.config.update(
            S3_BUCKET="sample", S3_API_ENDPOINT_URL="https://storage.example.test",
            S3_ACCESS_KEY="sample-write", S3_SECRET_KEY="sample-write-secret",
            S3_READ_ACCESS_KEY="sample-read", S3_READ_SECRET_KEY="sample-read-secret",
        )
        csrf.exempt(mobile_api_bp)
        self.app.register_blueprint(mobile_api_bp)
        self.app.register_blueprint(employee_bp)
        self.client = self.app.test_client()
        with self.app.app_context():
            today = _local_today()
            demo = create_demo_track(today=today)
            track = demo["track"]
            track.layout_image_path = "layouts/demo.png"
            other = Track(name="Another track", city="Sample City", state="NY", logo_image_path="other/logo.png")
            db.session.add(other)
            db.session.flush()
            self.track_id, self.other_id = track.id, other.id
            office = Employee.query.filter_by(email=demo["office_email"]).one()
            gate = Employee(track_id=track.id, full_name="Gate Staff", role="track_staff",
                            email="gate@example.test", password_hash="unused")
            db.session.add(gate)
            db.session.flush()
            driver = User.query.filter_by(email=demo["driver_email"]).one()
            self.office_session = {"_user_id": office.get_id(), "credential_version": credential_fingerprint(office), "_fresh": True}
            self.gate_session = {"_user_id": gate.get_id(), "credential_version": credential_fingerprint(gate), "_fresh": True}
            self.office_headers = {"Authorization": f"Bearer {_access_token(office)}"}
            self.gate_headers = {"Authorization": f"Bearer {_access_token(gate)}"}
            self.driver_headers = {"Authorization": f"Bearer {_access_token(driver)}"}
            for track_id, days in ((track.id, 2), (track.id, 3), (other.id, 4)):
                db.session.add(PrivateRentalSlot(
                    track_id=track_id, slot_date=today + timedelta(days=days), name="Private rental",
                    start_time=time(9), end_time=time(12), price_cents=0, driver_limit=10,
                ))
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    @patch("racetrack.mobile_api.build_presigned_read_url", side_effect=lambda key, **_: f"https://images.example.test/{key}")
    @patch("racetrack.services.track_logo_service.upload_public_image")
    def test_office_logo_is_normalized_and_used_by_driver_tiles(self, upload, signed_url):
        logo_key = f"tracks/{self.track_id}/logo/new.png"
        upload.return_value = logo_key
        saved = self.client.post(self.mobile_logo, headers=self.office_headers, data={"logo": sample_logo()})
        self.assertEqual(saved.status_code, 200, saved.json)
        logo_url = f"https://images.example.test/{logo_key}"
        self.assertEqual(saved.json["logo_url"], logo_url)
        self.assertEqual(upload.call_args.kwargs["key_prefix"], f"tracks/{self.track_id}/logo")
        image_file = upload.call_args.args[0]
        with Image.open(image_file.stream) as image:
            self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGBA", (512, 256)))
            self.assertEqual(image.getpixel((0, 0))[3], 90)

        settings = self.client.get("/api/v1/mobile/staff/settings", headers=self.office_headers)
        self.assertEqual(settings.json["settings"]["track"]["logo_url"], logo_url)
        signed_url.reset_mock()
        rental_list = self.client.get("/api/v1/mobile/driver/events/private-rentals", headers=self.driver_headers)
        self.assertEqual([row["track"]["logo_url"] for row in rental_list.json["rentals"]], [
            logo_url, logo_url, "https://images.example.test/other/logo.png",
        ])
        self.assertEqual(signed_url.call_count, 2)
        removed = self.client.delete(self.mobile_logo, headers=self.office_headers)
        self.assertEqual(removed.status_code, 200)
        self.assertIsNone(removed.json["logo_url"])
        with self.app.app_context():
            track = db.session.get(Track, self.track_id)
            self.assertEqual(track.layout_image_path, "layouts/demo.png")
            self.assertEqual(db.session.get(Track, self.other_id).logo_image_path, "other/logo.png")

    @patch("racetrack.services.track_logo_service.upload_public_image")
    def test_invalid_upload_and_denied_roles_leave_existing_logo_intact(self, upload):
        with self.app.app_context():
            db.session.get(Track, self.track_id).logo_image_path = "original/logo.png"
            db.session.commit()

        for headers in (self.gate_headers, self.driver_headers):
            denied = self.client.post(self.mobile_logo, headers=headers, data={"logo": sample_logo()})
            self.assertEqual(denied.status_code, 403)
        denied = self.client.delete(self.mobile_logo, headers=self.gate_headers)
        self.assertEqual(denied.status_code, 403)
        invalid = self.client.post(self.mobile_logo, headers=self.office_headers, data={
            "logo": (BytesIO(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"), "fake.png"),
        })
        self.assertEqual(invalid.status_code, 400)
        upload.assert_not_called()

        upload.side_effect = ClientError({"Error": {"Code": "Unavailable"}}, "PutObject")
        with self.assertLogs(self.app.logger, level="ERROR"):
            failed = self.client.post(self.mobile_logo, headers=self.office_headers, data={"logo": sample_logo()})
        self.assertEqual(failed.status_code, 502)
        with self.app.app_context():
            self.assertEqual(db.session.get(Track, self.track_id).logo_image_path, "original/logo.png")

    @patch("racetrack.services.track_logo_service.upload_public_image", return_value="web/logo.png")
    def test_web_profile_logo_upload_requires_csrf_and_office_access(self, upload):
        login = self.client.get("/login")
        markup = PageMarkup(login.get_data(as_text=True))
        self.assertIsNotNone(markup.csrf_token)
        with self.client.session_transaction() as session:
            session.update(self.gate_session)
        response = self.client.post(self.web_logo, data={"csrf_token": markup.csrf_token, "logo": sample_logo()})
        self.assertTrue(response.location.endswith("/employee/dashboard"))
        upload.assert_not_called()

        with self.client.session_transaction() as session:
            session.update(self.office_session)
        rejected = self.client.post(self.web_logo, data={"logo": sample_logo()})
        self.assertEqual(rejected.status_code, 400)
        response = self.client.post(self.web_logo, data={"csrf_token": markup.csrf_token, "logo": sample_logo()})
        self.assertTrue(response.location.endswith("/employee/track-profile"))
        upload.assert_called_once()
        with self.app.app_context():
            self.assertEqual(db.session.get(Track, self.track_id).logo_image_path, "web/logo.png")
