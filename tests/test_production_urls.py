import unittest
from pathlib import Path

from racetrack.services.payment_service import payment_webhook_url
from test_browser_privacy import make_privacy_test_app


ROOT = Path(__file__).resolve().parents[1]
LEGACY_APP_HOST = "carbook.root-dynamics.com"
CANONICAL_APP_ORIGIN = "https://www.trackops.tech"


class ProductionUrlTests(unittest.TestCase):
    def test_retired_application_host_is_not_in_runtime_sources(self):
        source_roots = [
            ROOT / ".env.example",
            ROOT / "README.md",
            ROOT / "deploy",
            ROOT / "mobile",
            ROOT / "racetrack",
        ]
        matches = []
        for source_root in source_roots:
            files = [source_root] if source_root.is_file() else source_root.rglob("*")
            for path in files:
                if not path.is_file() or any(
                    part in {"node_modules", ".expo", "build", "ios", "__pycache__"}
                    for part in path.parts
                ):
                    continue
                try:
                    contents = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                if LEGACY_APP_HOST in contents:
                    matches.append(str(path.relative_to(ROOT)))
        self.assertEqual(matches, [])

    def test_mobile_and_server_share_the_canonical_origin(self):
        self.assertIn(
            CANONICAL_APP_ORIGIN,
            (ROOT / "mobile" / "lib" / "config.ts").read_text(encoding="utf-8"),
        )
        self.assertIn(
            CANONICAL_APP_ORIGIN,
            (ROOT / "racetrack" / "__init__.py").read_text(encoding="utf-8"),
        )

    def test_payment_webhooks_use_the_webhook_origin(self):
        app = make_privacy_test_app()
        app.config["APP_BASE_URL"] = f"https://{LEGACY_APP_HOST}"
        with app.test_request_context(base_url="http://proxy.example.test"):
            for provider in ("paypal", "stripe"):
                with self.subTest(provider=provider):
                    self.assertEqual(payment_webhook_url(provider),
                                     f"{CANONICAL_APP_ORIGIN}/user/payments/{provider}/webhook")
            app.config["PAYMENT_WEBHOOK_BASE_URL"] = "https://trackops.tech/"
            self.assertEqual(payment_webhook_url("paypal"), "https://trackops.tech/user/payments/paypal/webhook")


if __name__ == "__main__":
    unittest.main()
