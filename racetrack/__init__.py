import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from flask import Flask, jsonify, session
from flask_login import LoginManager, user_logged_in
from flask_wtf.csrf import CSRFProtect
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy import inspect
from sqlalchemy import text
from sqlalchemy.engine.url import make_url
from werkzeug.security import generate_password_hash

from .models import (
    db,
    Employee,
    EnterpriseAdmin,
    SpectatorOrder,
    SpectatorOrderItem,
    Track,
    User,
    VendorAccount,
)
from .services.storage_service import build_presigned_read_url
from .browser_privacy import configure_browser_privacy
from .security import credential_fingerprint, credentials_match


login_manager = LoginManager()
login_manager.login_view = "auth.user_login"
csrf = CSRFProtect()


@user_logged_in.connect
def bind_browser_credentials(sender, user, **extra):
    session["credential_version"] = credential_fingerprint(user)


@login_manager.user_loader
def load_user(user_id):
    if not user_id or ":" not in user_id:
        return None
    user_type, raw_id = user_id.split(":", 1)
    if not raw_id.isdigit():
        return None
    object_id = int(raw_id)
    model = {
        "user": User,
        "employee": Employee,
        "admin": EnterpriseAdmin,
        "vendor": VendorAccount,
    }.get(user_type)
    account = model.query.get(object_id) if model else None
    if not account or account.deleted_at:
        return None
    return account if credentials_match(account, session.get("credential_version")) else None


def _migrate_driver_waiver_status(conn):
    status_type = conn.exec_driver_sql(
        "SELECT DATA_TYPE FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'driver_waivers' "
        "AND COLUMN_NAME = 'status'"
    ).scalar()
    if status_type == "enum":
        conn.exec_driver_sql(
            "ALTER TABLE driver_waivers MODIFY COLUMN status VARCHAR(20) NOT NULL DEFAULT 'not_sent'"
        )


def create_app():
    load_dotenv()
    app = Flask(__name__)

    @app.get("/.well-known/apple-app-site-association")
    def apple_app_site_association():
        return jsonify({"applinks": {"details": [{
            "appIDs": ["G3MHJLWY72.tech.trackops", "G3MHJLWY72.com.rootdynamics.trackops"],
            "components": [{"/": "/api/v1/mobile/paypal-app/*"}],
        }]}})

    @app.get("/.well-known/assetlinks.json")
    def android_app_site_association():
        fingerprints = os.getenv("ANDROID_APP_LINK_SHA256_FINGERPRINTS", "")
        fingerprints = [value.strip().upper() for value in fingerprints.split(",") if value.strip()]
        return jsonify([{
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": "com.rootdynamics.trackops",
                "sha256_cert_fingerprints": fingerprints,
            },
        }] if fingerprints else [])

    def normalize_database_url(raw_url):
        if not raw_url:
            return raw_url
        cleaned = (
            raw_url.replace("—", "-")
            .replace("–", "-")
            .replace("−", "-")
            .replace("\u2011", "-")
        )
        parts = urlsplit(cleaned)
        if not parts.hostname:
            return cleaned
        host = parts.hostname
        userinfo = ""
        if parts.username:
            userinfo = parts.username
            if parts.password:
                userinfo = f"{userinfo}:{parts.password}"
            userinfo = f"{userinfo}@"
        port = f":{parts.port}" if parts.port else ""
        netloc = f"{userinfo}{host}{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))

    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-change-me")
    app.config["APP_BASE_URL"] = os.getenv(
        "APP_BASE_URL", "https://www.trackops.tech"
    ).rstrip("/")
    app.config["PAYMENT_WEBHOOK_BASE_URL"] = os.getenv("PAYMENT_WEBHOOK_BASE_URL", "")
    configure_browser_privacy(
        app,
        secure_cookies=os.getenv("SESSION_COOKIE_SECURE", "true").lower()
        not in {"0", "false", "no", "off"},
    )
    app.config["SUPPORT_EMAIL"] = os.getenv(
        "SUPPORT_EMAIL", "support@trackops.tech"
    )
    app.config["TRACK_TIMEZONE"] = os.getenv("TRACK_TIMEZONE", "America/New_York")
    app.config["STRIPE_SECRET_KEY"] = os.getenv("STRIPE_SECRET_KEY", "")
    app.config["STRIPE_WEBHOOK_SECRET"] = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    app.config["PAYPAL_CLIENT_ID"] = os.getenv("PAYPAL_CLIENT_ID", "")
    app.config["PAYPAL_SECRET_KEY"] = os.getenv("PAYPAL_SECRET_KEY", "")
    app.config["PAYPAL_WEBHOOK_ID"] = os.getenv("PAYPAL_WEBHOOK_ID", "")
    app.config["PAYPAL_MODE"] = os.getenv("PAYPAL_MODE", "live").lower()
    app.config["MAIL_SERVER"] = os.getenv("MAIL_SERVER", "")
    app.config["MAIL_PORT"] = int(os.getenv("MAIL_PORT", "587"))
    app.config["MAIL_USERNAME"] = os.getenv("MAIL_USERNAME", "")
    app.config["MAIL_PASSWORD"] = os.getenv("MAIL_PASSWORD", "")
    app.config["MAIL_USE_TLS"] = os.getenv("MAIL_USE_TLS", "true").lower() in {"1", "true", "yes", "on"}
    app.config["MAIL_USE_SSL"] = os.getenv("MAIL_USE_SSL", "false").lower() in {"1", "true", "yes", "on"}
    app.config["MAIL_DEFAULT_SENDER"] = os.getenv("MAIL_DEFAULT_SENDER", app.config["MAIL_USERNAME"])
    app.config["MAIL_DEFAULT_SENDER_NAME"] = os.getenv("MAIL_DEFAULT_SENDER_NAME", "Track Ops")
    app.config["SMTP_CREDENTIAL_KEY"] = os.getenv("SMTP_CREDENTIAL_KEY", "")
    app.config["APPLE_WALLET_PASS_TYPE_ID"] = os.getenv("APPLE_WALLET_PASS_TYPE_ID", "")
    app.config["APPLE_WALLET_TEAM_ID"] = os.getenv("APPLE_WALLET_TEAM_ID", "")
    app.config["APPLE_WALLET_CERTIFICATE_BASE64"] = os.getenv("APPLE_WALLET_CERTIFICATE_BASE64", "")
    app.config["APPLE_WALLET_CERTIFICATE_PASSWORD"] = os.getenv("APPLE_WALLET_CERTIFICATE_PASSWORD", "")
    app.config["GOOGLE_WALLET_ISSUER_ID"] = os.getenv("GOOGLE_WALLET_ISSUER_ID", "")
    app.config["GOOGLE_WALLET_SERVICE_ACCOUNT_JSON"] = os.getenv("GOOGLE_WALLET_SERVICE_ACCOUNT_JSON", "")
    app.config["APPLE_SIGN_IN_CLIENT_ID"] = os.getenv(
        "APPLE_SIGN_IN_CLIENT_ID", "com.rootdynamics.trackops"
    )
    app.config["APPLE_SIGN_IN_ADDITIONAL_CLIENT_IDS"] = tuple(
        client_id.strip()
        for client_id in os.getenv("APPLE_SIGN_IN_ADDITIONAL_CLIENT_IDS", "tech.trackops").split(",")
        if client_id.strip()
    )
    app.config["APPLE_SIGN_IN_TEAM_ID"] = os.getenv("APPLE_SIGN_IN_TEAM_ID", "")
    app.config["APPLE_SIGN_IN_KEY_ID"] = os.getenv("APPLE_SIGN_IN_KEY_ID", "")
    app.config["APPLE_SIGN_IN_PRIVATE_KEY"] = os.getenv(
        "APPLE_SIGN_IN_PRIVATE_KEY", ""
    )
    app.config["GOOGLE_OAUTH_CLIENT_ID"] = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "")
    app.config["GOOGLE_OAUTH_CLIENT_SECRET"] = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")
    app.config["SQLALCHEMY_DATABASE_URI"] = normalize_database_url(
        os.getenv(
        "DATABASE_URL",
        "mysql+pymysql://root:CarDatabase123!%40%23@srv-captain--carbookdb-db:3306/carbook",
    )
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["S3_ENDPOINT_URL"] = os.getenv("S3_ENDPOINT_URL", "https://s3.root-dynamics.com")
    app.config["S3_API_ENDPOINT_URL"] = os.getenv(
        "S3_API_ENDPOINT_URL", "https://s3-api.root-dynamics.com"
    )
    app.config["S3_BUCKET"] = os.getenv("S3_BUCKET", "trackops")
    app.config["S3_ACCESS_KEY"] = (
        os.getenv("S3_ACCESS_KEY")
        or os.getenv("S3_USERNAME")
        or os.getenv("MINIO_ACCESS_KEY")
        or os.getenv("MINIO_ROOT_USER")
        or ""
    )
    app.config["S3_SECRET_KEY"] = (
        os.getenv("S3_SECRET_KEY")
        or os.getenv("S3_PASSWORD")
        or os.getenv("MINIO_SECRET_KEY")
        or os.getenv("MINIO_ROOT_PASSWORD")
        or ""
    )
    app.config["S3_READ_ACCESS_KEY"] = (
        os.getenv("S3_READ_ACCESS_KEY")
        or os.getenv("S3_READ_USERNAME")
        or os.getenv("MINIO_READ_ACCESS_KEY")
        or ""
    )
    app.config["S3_READ_SECRET_KEY"] = (
        os.getenv("S3_READ_SECRET_KEY")
        or os.getenv("S3_READ_PASSWORD")
        or os.getenv("MINIO_READ_SECRET_KEY")
        or ""
    )

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    from .admin_routes import admin_bp
    from .auth import auth_bp
    from .employee_routes import employee_bp
    from .user_routes import user_bp
    from .vendor_routes import vendor_bp
    from .waiver_routes import waiver_bp
    from .scanner_api import scanner_api_bp
    from .camera_api import camera_api_bp
    from .mobile_api import mobile_api_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(vendor_bp)
    app.register_blueprint(employee_bp)
    app.register_blueprint(waiver_bp)
    app.register_blueprint(scanner_api_bp)
    app.register_blueprint(camera_api_bp)
    app.register_blueprint(mobile_api_bp)
    csrf.exempt(app.view_functions["waiver.boldsign_webhook"])
    csrf.exempt(app.view_functions["user.stripe_webhook"])
    csrf.exempt(app.view_functions["user.paypal_webhook"])
    csrf.exempt(scanner_api_bp)
    csrf.exempt(camera_api_bp)
    csrf.exempt(mobile_api_bp)

    def ensure_database_exists():
        db_url = make_url(app.config["SQLALCHEMY_DATABASE_URI"])
        db_name = db_url.database
        if not db_name:
            raise RuntimeError("DATABASE_URL must include a database name")

        server_url = db_url.set(database=None)
        bootstrap_engine = create_engine(server_url)
        try:
            with bootstrap_engine.begin() as conn:
                conn.execute(
                    text(
                        "CREATE DATABASE IF NOT EXISTS `"
                        + db_name
                        + "` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                    )
                )
            app.logger.info("Ensured database '%s' exists on host '%s'.", db_name, db_url.host)
        finally:
            bootstrap_engine.dispose()

        db.engine.dispose()

    def run_init_sql_if_needed():
        required_tables = {
            "users",
            "cars",
            "tracks",
            "employees",
            "events",
            "event_registrations",
            "inspection_rules",
            "inspections",
            "inspection_items",
            "enterprise_admins",
            "vendor_accounts",
            "mobile_refresh_tokens",
            "social_login_identities",
            "mobile_social_auth_codes",
            "password_reset_requests",
            "social_posts",
            "social_comments",
            "social_reactions",
            "social_shares",
            "community_groups",
            "community_group_members",
            "driver_connections",
            "user_blocks",
            "community_reports",
            "track_subscriptions",
            "track_driver_classes",
            "driver_class_changes",
            "driver_notes",
            "run_groups",
            "run_group_assignments",
            "event_class_slots",
            "event_lineup_lanes",
            "spectator_ticket_orders",
            "driver_ticket_orders",
            "spectator_ticket_types",
            "spectator_carts",
            "spectator_cart_items",
            "spectator_orders",
            "spectator_order_items",
            "track_layouts",
            "track_waiver_templates",
            "driver_waivers",
            "private_rental_slots",
            "private_rental_bookings",
            "scanner_devices",
            "rfid_tags",
            "rfid_tag_settings",
            "enterprise_payment_methods",
            "rfid_tag_cart_items",
            "rfid_tag_orders",
            "rfid_tag_order_items",
            "scanner_observations",
            "track_car_statuses",
            "track_runs",
            "track_run_participants",
            "track_run_votes",
            "camera_devices",
            "track_run_videos",
        }
        inspector = inspect(db.engine)
        existing = set(inspector.get_table_names())

        if required_tables.issubset(existing):
            app.logger.info("Database schema already present.")
            return

        init_sql_path = (Path(app.root_path).parent / "sql" / "init.sql").resolve()
        if not init_sql_path.exists():
            app.logger.error("Schema missing and init.sql not found at %s", init_sql_path)
            return

        app.logger.warning("Schema missing; attempting automatic initialization from %s", init_sql_path)

        raw_sql = init_sql_path.read_text(encoding="utf-8")
        lines = []
        for line in raw_sql.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("--"):
                continue
            lines.append(line)
        statements = [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]

        with db.engine.begin() as conn:
            for statement in statements:
                conn.exec_driver_sql(statement)

        inspector = inspect(db.engine)
        existing = set(inspector.get_table_names())
        if required_tables.issubset(existing):
            app.logger.info("Schema initialized successfully from init.sql.")
        else:
            app.logger.error("Schema initialization ran but required tables are still missing.")

    def ensure_schema_with_models():
        db.create_all()

        with db.engine.begin() as conn:
            _migrate_driver_waiver_status(conn)
            conn.exec_driver_sql(
                "ALTER TABLE private_rental_invitations ADD COLUMN IF NOT EXISTS read_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE private_rental_slots ADD COLUMN IF NOT EXISTS automatic TINYINT(1) NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE private_rental_slots ADD COLUMN IF NOT EXISTS cleared_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE private_rental_policies ADD COLUMN IF NOT EXISTS extra_sessions JSON NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_runs ADD COLUMN IF NOT EXISTS event_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_car_statuses ADD COLUMN IF NOT EXISTS event_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_car_statuses ADD COLUMN IF NOT EXISTS is_eligible TINYINT(1) NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_car_statuses ADD COLUMN IF NOT EXISTS eligibility_reason VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS must_change_password TINYINT(1) NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS community_suspended_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS must_change_password TINYINT(1) NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE enterprise_admins ADD COLUMN IF NOT EXISTS must_change_password TINYINT(1) NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS must_change_password TINYINT(1) NOT NULL DEFAULT 0"
            )
            for account_table in ("users", "employees", "enterprise_admins", "vendor_accounts"):
                conn.exec_driver_sql(
                    f"ALTER TABLE {account_table} ADD COLUMN IF NOT EXISTS deleted_at DATETIME NULL"
                )
            conn.exec_driver_sql(
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'office_staff'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE event_registrations ADD COLUMN IF NOT EXISTS checkin_code VARCHAR(64) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE event_registrations ADD COLUMN IF NOT EXISTS checked_in_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE event_registrations ADD COLUMN IF NOT EXISTS checked_in_by_employee_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS static_qr_code VARCHAR(64) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE cars ADD COLUMN IF NOT EXISTS static_qr_code VARCHAR(64) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE cars ADD COLUMN IF NOT EXISTS image_url VARCHAR(500) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS thumbnail_image_path VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS event_start_time TIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS event_end_time TIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS vendor_price_cents INT NOT NULL DEFAULT 10000"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS driver_capacity INT NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS spectator_capacity INT NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS vendor_capacity INT NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS driver_price_cents INT NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS spectator_price_cents INT NOT NULL DEFAULT 2500"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS track_layout_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS waiver_template_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS waiver_revision INT NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS event_type VARCHAR(20) NOT NULL DEFAULT 'public'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS run_voting_enabled TINYINT(1) NOT NULL DEFAULT 0"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS private_owner_user_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE events ADD COLUMN IF NOT EXISTS private_guest_notes TEXT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE tracks ADD COLUMN IF NOT EXISTS spectator_payment_provider VARCHAR(50) NOT NULL DEFAULT 'stripe'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE tracks ADD COLUMN IF NOT EXISTS logo_image_path VARCHAR(500) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE tracks ADD COLUMN IF NOT EXISTS run_gap_seconds INT NOT NULL DEFAULT 8"
            )
            conn.exec_driver_sql(
                "ALTER TABLE tracks ADD COLUMN IF NOT EXISTS stripe_secret_key VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE tracks ADD COLUMN IF NOT EXISTS stripe_webhook_secret VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_email_templates ADD COLUMN IF NOT EXISTS ticket_design VARCHAR(30) NOT NULL DEFAULT 'pit_pass'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS public_key VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS secret_key VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS webhook_secret VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS merchant_id VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS extra_config TEXT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS mode VARCHAR(10) NOT NULL DEFAULT 'live'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS test_public_key VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS test_secret_key VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS test_webhook_secret VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS test_merchant_id VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_payment_methods ADD COLUMN IF NOT EXISTS test_extra_config TEXT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_order_items ADD COLUMN IF NOT EXISTS checked_in_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_order_items ADD COLUMN IF NOT EXISTS checked_in_by_employee_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_order_items ADD COLUMN IF NOT EXISTS qr_code VARCHAR(64) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_order_items ADD COLUMN IF NOT EXISTS ticket_category VARCHAR(20) NOT NULL DEFAULT 'spectator'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_ticket_types ADD COLUMN IF NOT EXISTS ticket_category VARCHAR(20) NOT NULL DEFAULT 'spectator'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_ticket_orders ADD COLUMN IF NOT EXISTS ticket_category VARCHAR(20) NOT NULL DEFAULT 'spectator'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS guest_phone VARCHAR(30) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS vendor_business_name VARCHAR(150) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS vendor_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_carts ADD COLUMN IF NOT EXISTS vendor_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_ticket_orders ADD COLUMN IF NOT EXISTS vendor_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_ticket_orders ADD COLUMN IF NOT EXISTS guest_phone VARCHAR(30) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS payment_status VARCHAR(30) NOT NULL DEFAULT 'pending'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS payment_mode VARCHAR(10) NOT NULL DEFAULT 'live'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS provider_session_id VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS provider_transaction_id VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS paid_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE spectator_orders ADD COLUMN IF NOT EXISTS failure_reason VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_ticket_orders ADD COLUMN IF NOT EXISTS payment_status VARCHAR(30) NOT NULL DEFAULT 'pending'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_ticket_orders ADD COLUMN IF NOT EXISTS payment_mode VARCHAR(10) NOT NULL DEFAULT 'live'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_ticket_orders ADD COLUMN IF NOT EXISTS provider_session_id VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_ticket_orders ADD COLUMN IF NOT EXISTS provider_transaction_id VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_ticket_orders ADD COLUMN IF NOT EXISTS paid_at DATETIME NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_ticket_orders ADD COLUMN IF NOT EXISTS failure_reason VARCHAR(255) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(50) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS driver_class CHAR(1) NOT NULL DEFAULT 'C'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_driver_classes MODIFY COLUMN driver_class VARCHAR(50) NOT NULL DEFAULT 'C'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE driver_class_changes MODIFY COLUMN previous_class VARCHAR(50) NOT NULL, MODIFY COLUMN new_class VARCHAR(50) NOT NULL"
            )
            check_exists = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_schema = DATABASE() AND table_name = 'event_class_slots' AND constraint_name = 'chk_event_class_slot_code' AND constraint_type = 'CHECK'"
            ).scalar()
            if check_exists:
                conn.exec_driver_sql(
                    "ALTER TABLE event_class_slots DROP CHECK chk_event_class_slot_code"
                )
            conn.exec_driver_sql(
                "ALTER TABLE event_class_slots MODIFY COLUMN class_code VARCHAR(50) NOT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_image_url VARCHAR(500) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE social_login_identities ADD COLUMN IF NOT EXISTS refresh_token_encrypted TEXT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE community_reports ADD COLUMN IF NOT EXISTS share_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS image_url VARCHAR(500) NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE social_posts ADD COLUMN IF NOT EXISTS track_run_id INT NULL"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_run_videos ADD COLUMN IF NOT EXISTS source_key VARCHAR(80) NOT NULL DEFAULT 'camera-1'"
            )
            conn.exec_driver_sql(
                "ALTER TABLE track_run_videos ADD COLUMN IF NOT EXISTS source_name VARCHAR(120) NOT NULL DEFAULT 'Camera 1'"
            )
            video_indexes = {row[2] for row in conn.exec_driver_sql("SHOW INDEX FROM track_run_videos")}
            if "uniq_run_camera_video" in video_indexes:
                conn.exec_driver_sql("ALTER TABLE track_run_videos DROP INDEX uniq_run_camera_video")
            if "uniq_run_camera_source_video" not in video_indexes:
                conn.exec_driver_sql("ALTER TABLE track_run_videos ADD UNIQUE INDEX uniq_run_camera_source_video (run_id, camera_id, source_key)")

        with db.engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE employees SET role = 'office_staff' WHERE role IS NULL OR role NOT IN ('track_staff', 'office_staff')"
            )
            conn.exec_driver_sql(
                "ALTER TABLE employees MODIFY COLUMN role VARCHAR(20) NOT NULL DEFAULT 'track_staff'"
            )
            conn.exec_driver_sql(
                "UPDATE users SET username = LOWER(SUBSTRING_INDEX(email, '@', 1)) WHERE username IS NULL OR username = ''"
            )
            conn.exec_driver_sql(
                "UPDATE users SET driver_class = 'C' WHERE driver_class IS NULL OR driver_class NOT IN ('A','B','C')"
            )
            conn.exec_driver_sql(
                "INSERT IGNORE INTO track_driver_class_options (track_id, name, sort_order, created_at) SELECT t.id, defaults.name, defaults.sort_order, NOW() FROM tracks t JOIN (SELECT 'A' AS name, 0 AS sort_order UNION ALL SELECT 'B', 1 UNION ALL SELECT 'C', 2) defaults WHERE NOT EXISTS (SELECT 1 FROM track_driver_class_options existing WHERE existing.track_id = t.id)"
            )
            conn.exec_driver_sql(
                "INSERT IGNORE INTO track_driver_classes (track_id, user_id, driver_class, created_at, updated_at) SELECT DISTINCT e.track_id, er.user_id, CASE WHEN u.driver_class IN ('A','B','C') THEN u.driver_class ELSE 'C' END, NOW(), NOW() FROM event_registrations er JOIN events e ON e.id = er.event_id JOIN users u ON u.id = er.user_id"
            )
            conn.exec_driver_sql(
                "INSERT IGNORE INTO track_driver_classes (track_id, user_id, driver_class, created_at, updated_at) SELECT ts.track_id, ts.user_id, CASE WHEN u.driver_class IN ('A','B','C') THEN u.driver_class ELSE 'C' END, NOW(), NOW() FROM track_subscriptions ts JOIN users u ON u.id = ts.user_id"
            )
            conn.exec_driver_sql(
                "UPDATE users u JOIN (SELECT id, CONCAT(LOWER(SUBSTRING_INDEX(email, '@', 1)), '-', id) AS fallback_username FROM users) x ON x.id = u.id SET u.username = x.fallback_username WHERE u.username IN (SELECT t.username FROM (SELECT username FROM users GROUP BY username HAVING COUNT(*) > 1) t)"
            )
            conn.exec_driver_sql(
                "UPDATE users SET static_qr_code = CONCAT('DRV-', UPPER(SUBSTRING(MD5(CONCAT(id, email)), 1, 8))) WHERE static_qr_code IS NULL OR static_qr_code = ''"
            )
            conn.exec_driver_sql(
                "UPDATE cars SET static_qr_code = CONCAT('CAR-', UPPER(SUBSTRING(MD5(CONCAT(id, user_id, make, model, car_year)), 1, 8))) WHERE static_qr_code IS NULL OR static_qr_code = ''"
            )
            conn.exec_driver_sql(
                "UPDATE event_registrations er JOIN cars c ON c.id = er.car_id SET er.checkin_code = c.static_qr_code WHERE er.checkin_code IS NULL OR er.checkin_code = ''"
            )
            conn.exec_driver_sql(
                "UPDATE spectator_order_items SET qr_code = CONCAT('TKT-', UPPER(REPLACE(UUID(), '-', ''))) WHERE qr_code IS NULL OR qr_code = ''"
            )
            conn.exec_driver_sql(
                "UPDATE spectator_ticket_types SET ticket_category = 'spectator' WHERE ticket_category IS NULL OR ticket_category NOT IN ('spectator', 'vendor')"
            )
            conn.exec_driver_sql(
                "UPDATE spectator_order_items SET ticket_category = 'spectator' WHERE ticket_category IS NULL OR ticket_category NOT IN ('spectator', 'vendor')"
            )
            conn.exec_driver_sql(
                "UPDATE spectator_ticket_orders SET ticket_category = 'spectator' WHERE ticket_category IS NULL OR ticket_category NOT IN ('spectator', 'vendor')"
            )

        with db.engine.begin() as conn:
            conn.exec_driver_sql(
                "ALTER TABLE event_registrations MODIFY COLUMN checkin_code VARCHAR(64) NOT NULL"
            )
            try:
                conn.exec_driver_sql(
                    "CREATE UNIQUE INDEX idx_users_static_qr_code ON users (static_qr_code)"
                )
            except Exception:
                pass
            try:
                conn.exec_driver_sql("CREATE UNIQUE INDEX idx_users_username ON users (username)")
            except Exception:
                pass
            try:
                conn.exec_driver_sql(
                    "CREATE UNIQUE INDEX idx_social_posts_user_run ON social_posts (user_id, track_run_id)"
                )
            except Exception:
                pass
            try:
                conn.exec_driver_sql(
                    "CREATE UNIQUE INDEX idx_cars_static_qr_code ON cars (static_qr_code)"
                )
            except Exception:
                pass
            try:
                conn.exec_driver_sql("DROP INDEX idx_event_registrations_checkin_code ON event_registrations")
            except Exception:
                pass
            try:
                conn.exec_driver_sql(
                    "CREATE INDEX idx_event_registrations_checkin_code ON event_registrations (checkin_code)"
                )
            except Exception:
                pass
            try:
                conn.exec_driver_sql(
                    "CREATE UNIQUE INDEX idx_spectator_order_items_qr_code ON spectator_order_items (qr_code)"
                )
            except Exception:
                pass

        legacy_multi_ticket_orders = (
            SpectatorOrder.query.join(
                SpectatorOrderItem,
                SpectatorOrderItem.order_id == SpectatorOrder.id,
            )
            .filter(SpectatorOrderItem.quantity > 1)
            .distinct()
            .all()
        )
        if legacy_multi_ticket_orders:
            from .services.ticket_service import ensure_order_ticket_codes

            for order in legacy_multi_ticket_orders:
                ensure_order_ticket_codes(order)
            db.session.commit()
            app.logger.info(
                "Split %s existing spectator orders into individual QR tickets.",
                len(legacy_multi_ticket_orders),
            )

        demo_track = Track.query.filter_by(name="Demo Speedway").first()
        if not demo_track:
            demo_track = Track(name="Demo Speedway", city="Austin", state="TX")
            db.session.add(demo_track)
            db.session.flush()

        demo_employee = Employee.query.filter_by(email="employee@track.local").first()
        if not demo_employee:
            demo_employee = Employee(
                track_id=demo_track.id,
                full_name="Demo Employee",
                email="employee@track.local",
                password_hash=generate_password_hash("ChangeMe123!"),
                role="office_staff",
            )
            db.session.add(demo_employee)

        demo_admin = EnterpriseAdmin.query.filter_by(email="admin@enterprise.local").first()
        if not demo_admin:
            demo_admin = EnterpriseAdmin(
                full_name="Enterprise Admin",
                email="admin@enterprise.local",
                password_hash=generate_password_hash("ChangeMe123!"),
            )
            db.session.add(demo_admin)

        db.session.commit()

    with app.app_context():
        try:
            ensure_database_exists()
            try:
                run_init_sql_if_needed()
            except Exception:
                app.logger.exception("init.sql execution failed; falling back to ORM schema creation.")
            ensure_schema_with_models()
        except Exception as exc:
            app.logger.exception("Automatic schema initialization failed: %s", exc)

    @app.context_processor
    def inject_roles():
        from flask_login import current_user
        from flask import url_for

        def asset_url(stored_value):
            if not stored_value:
                return None
            if stored_value.startswith("uploads/"):
                return url_for("static", filename=stored_value)
            read_key = app.config.get("S3_READ_ACCESS_KEY")
            read_secret = app.config.get("S3_READ_SECRET_KEY")
            if read_key and read_secret:
                return build_presigned_read_url(
                    stored_value,
                    bucket=app.config["S3_BUCKET"],
                    endpoint_url=app.config["S3_API_ENDPOINT_URL"],
                    access_key=read_key,
                    secret_key=read_secret,
                )
            return None

        return {
            "is_user": getattr(current_user, "account_type", None) == "user",
            "is_employee": getattr(current_user, "account_type", None) == "employee",
            "is_admin": getattr(current_user, "account_type", None) == "admin",
            "is_vendor": getattr(current_user, "account_type", None) == "vendor",
            "is_office_staff": (
                getattr(current_user, "account_type", None) == "admin"
                or (
                    getattr(current_user, "account_type", None) == "employee"
                    and getattr(current_user, "role", None) == "office_staff"
                )
            ),
            "asset_url": asset_url,
        }

    @app.before_request
    def schema_health_check():
        from flask import current_app, g

        if getattr(g, "_schema_checked", False):
            return
        g._schema_checked = True
        required_tables = {
            "users",
            "cars",
            "tracks",
            "employees",
            "events",
            "event_registrations",
            "inspection_rules",
            "inspections",
            "inspection_items",
            "enterprise_admins",
            "vendor_accounts",
            "mobile_refresh_tokens",
            "social_login_identities",
            "mobile_social_auth_codes",
            "password_reset_requests",
            "social_posts",
            "social_comments",
            "social_reactions",
            "social_shares",
            "community_groups",
            "community_group_members",
            "driver_connections",
            "user_blocks",
            "community_reports",
            "track_subscriptions",
            "track_driver_classes",
            "driver_class_changes",
            "driver_notes",
            "run_groups",
            "run_group_assignments",
            "event_class_slots",
            "event_lineup_lanes",
            "spectator_ticket_orders",
            "driver_ticket_orders",
            "spectator_ticket_types",
            "spectator_carts",
            "spectator_cart_items",
            "spectator_orders",
            "spectator_order_items",
            "track_layouts",
            "track_waiver_templates",
            "driver_waivers",
            "private_rental_slots",
            "private_rental_bookings",
            "private_rental_invitations",
            "scanner_devices",
            "rfid_tags",
            "enterprise_payment_methods",
            "scanner_observations",
            "track_car_statuses",
            "track_runs",
            "track_run_participants",
            "camera_devices",
            "track_run_videos",
        }
        try:
            inspector = inspect(db.engine)
            existing = set(inspector.get_table_names())
            g.schema_ready = required_tables.issubset(existing)
        except Exception:
            g.schema_ready = False
        if not g.schema_ready:
            try:
                ensure_database_exists()
                try:
                    run_init_sql_if_needed()
                except Exception:
                    current_app.logger.exception("init.sql recovery failed; using ORM fallback.")
                ensure_schema_with_models()
                inspector = inspect(db.engine)
                existing = set(inspector.get_table_names())
                g.schema_ready = required_tables.issubset(existing)
            except Exception as exc:
                current_app.logger.exception("Automatic DB recovery attempt failed: %s", exc)
            current_app.logger.warning(
                "Database schema missing. Automatic init is enabled; if it still fails, run your DB client with sql/init.sql manually."
            )

    return app
