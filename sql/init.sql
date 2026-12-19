CREATE DATABASE IF NOT EXISTS carbook CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE carbook;

CREATE TABLE IF NOT EXISTS users (
  id INT AUTO_INCREMENT PRIMARY KEY,
  first_name VARCHAR(100) NOT NULL,
  last_name VARCHAR(100) NOT NULL,
  username VARCHAR(50) NULL UNIQUE,
  email VARCHAR(255) NOT NULL UNIQUE,
  phone VARCHAR(30) NOT NULL,
  driver_class CHAR(1) NOT NULL DEFAULT 'C',
  static_qr_code VARCHAR(64) NULL UNIQUE,
  date_of_birth DATE NOT NULL,
  street VARCHAR(255) NOT NULL,
  city VARCHAR(100) NOT NULL,
  state VARCHAR(100) NOT NULL,
  postal_code VARCHAR(20) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  must_change_password TINYINT(1) NOT NULL DEFAULT 0,
  community_suspended_at DATETIME NULL,
  deleted_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tracks (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(200) NOT NULL UNIQUE,
  city VARCHAR(100) NOT NULL,
  state VARCHAR(100) NOT NULL,
  run_gap_seconds INT NOT NULL DEFAULT 8,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS employees (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  full_name VARCHAR(150) NOT NULL,
  email VARCHAR(255) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  must_change_password TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME NULL,
  role VARCHAR(20) NOT NULL DEFAULT 'track_staff',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_employees_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS enterprise_admins (
  id INT AUTO_INCREMENT PRIMARY KEY,
  full_name VARCHAR(150) NOT NULL,
  email VARCHAR(255) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  must_change_password TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS vendor_accounts (
  id INT AUTO_INCREMENT PRIMARY KEY,
  full_name VARCHAR(150) NOT NULL,
  business_name VARCHAR(150) NOT NULL,
  email VARCHAR(255) NOT NULL UNIQUE,
  phone VARCHAR(30) NOT NULL,
  business_address VARCHAR(500) NOT NULL,
  website VARCHAR(500) NULL,
  logo_image_path VARCHAR(500) NULL,
  description TEXT NULL,
  password_hash VARCHAR(255) NOT NULL,
  must_change_password TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS system_email_settings (
  id INT PRIMARY KEY DEFAULT 1,
  is_enabled TINYINT(1) NOT NULL DEFAULT 0,
  server VARCHAR(255) NULL,
  port INT NOT NULL DEFAULT 587,
  security VARCHAR(20) NOT NULL DEFAULT 'starttls',
  username VARCHAR(255) NULL,
  password_encrypted TEXT NULL,
  sender_name VARCHAR(150) NULL,
  sender_email VARCHAR(255) NULL,
  updated_by_admin_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_system_email_settings_admin FOREIGN KEY (updated_by_admin_id) REFERENCES enterprise_admins(id)
    ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS enterprise_payment_methods (
  id INT AUTO_INCREMENT PRIMARY KEY,
  provider VARCHAR(50) NOT NULL UNIQUE,
  is_enabled TINYINT(1) NOT NULL DEFAULT 1,
  mode VARCHAR(10) NOT NULL DEFAULT 'live',
  public_key VARCHAR(255) NULL,
  secret_key VARCHAR(255) NULL,
  webhook_secret VARCHAR(255) NULL,
  test_public_key VARCHAR(255) NULL,
  test_secret_key VARCHAR(255) NULL,
  test_webhook_secret VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cars (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  make VARCHAR(100) NOT NULL,
  model VARCHAR(100) NOT NULL,
  car_year INT NOT NULL,
  color VARCHAR(100) NULL,
  static_qr_code VARCHAR(64) NULL UNIQUE,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_cars_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS events (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  event_name VARCHAR(200) NOT NULL,
  event_date DATE NOT NULL,
  waiver_template_id INT NULL,
  waiver_revision INT NOT NULL DEFAULT 0,
  private_guest_notes TEXT NULL,
  thumbnail_image_path VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_events_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  INDEX idx_events_track_date (track_id, event_date)
);

CREATE TABLE IF NOT EXISTS event_registrations (
  id INT AUTO_INCREMENT PRIMARY KEY,
  event_id INT NOT NULL,
  user_id INT NOT NULL,
  car_id INT NOT NULL,
  checkin_code VARCHAR(64) NOT NULL,
  checked_in_at DATETIME NULL,
  checked_in_by_employee_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_event_reg_event FOREIGN KEY (event_id) REFERENCES events(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_event_reg_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_event_reg_car FOREIGN KEY (car_id) REFERENCES cars(id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_event_reg_checkin_employee FOREIGN KEY (checked_in_by_employee_id) REFERENCES employees(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT uniq_event_user_signup UNIQUE (event_id, user_id),
  INDEX idx_event_reg_user (user_id),
  INDEX idx_event_reg_car (car_id),
  INDEX idx_event_reg_checkin_code (checkin_code)
);

CREATE TABLE IF NOT EXISTS inspection_rules (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  rule_text VARCHAR(255) NOT NULL,
  active TINYINT(1) NOT NULL DEFAULT 1,
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_inspection_rules_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS inspections (
  id INT AUTO_INCREMENT PRIMARY KEY,
  event_registration_id INT NOT NULL UNIQUE,
  inspected_by_employee_id INT NOT NULL,
  passed TINYINT(1) NOT NULL DEFAULT 0,
  notes VARCHAR(500) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_inspections_registration FOREIGN KEY (event_registration_id) REFERENCES event_registrations(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_inspections_employee FOREIGN KEY (inspected_by_employee_id) REFERENCES employees(id)
    ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS inspection_items (
  id INT AUTO_INCREMENT PRIMARY KEY,
  inspection_id INT NOT NULL,
  inspection_rule_id INT NOT NULL,
  checked TINYINT(1) NOT NULL DEFAULT 0,
  CONSTRAINT fk_inspection_items_inspection FOREIGN KEY (inspection_id) REFERENCES inspections(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_inspection_items_rule FOREIGN KEY (inspection_rule_id) REFERENCES inspection_rules(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_inspection_rule UNIQUE (inspection_id, inspection_rule_id)
);

CREATE TABLE IF NOT EXISTS social_posts (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  event_id INT NULL,
  event_registration_id INT NULL UNIQUE,
  track_run_id INT NULL,
  post_type VARCHAR(30) NOT NULL DEFAULT 'event_signup',
  title VARCHAR(200) NOT NULL,
  body VARCHAR(600) NULL,
  image_url VARCHAR(500) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_social_posts_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_social_posts_event FOREIGN KEY (event_id) REFERENCES events(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_social_posts_registration FOREIGN KEY (event_registration_id) REFERENCES event_registrations(id)
    ON DELETE SET NULL ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS social_comments (
  id INT AUTO_INCREMENT PRIMARY KEY,
  post_id INT NOT NULL,
  user_id INT NOT NULL,
  body VARCHAR(400) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_social_comments_post FOREIGN KEY (post_id) REFERENCES social_posts(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_social_comments_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS social_reactions (
  id INT AUTO_INCREMENT PRIMARY KEY,
  post_id INT NOT NULL,
  user_id INT NOT NULL,
  reaction VARCHAR(20) NOT NULL DEFAULT 'like',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_social_reactions_post FOREIGN KEY (post_id) REFERENCES social_posts(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_social_reactions_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_social_reaction UNIQUE (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS social_shares (
  id INT AUTO_INCREMENT PRIMARY KEY,
  post_id INT NOT NULL,
  user_id INT NOT NULL,
  body VARCHAR(300) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_social_shares_post FOREIGN KEY (post_id) REFERENCES social_posts(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_social_shares_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_social_share UNIQUE (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS community_groups (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(120) NOT NULL UNIQUE,
  description VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS community_group_members (
  id INT AUTO_INCREMENT PRIMARY KEY,
  group_id INT NOT NULL,
  user_id INT NOT NULL,
  joined_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_group_members_group FOREIGN KEY (group_id) REFERENCES community_groups(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_group_members_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_group_member UNIQUE (group_id, user_id)
);

CREATE TABLE IF NOT EXISTS driver_connections (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_one_id INT NOT NULL,
  user_two_id INT NOT NULL,
  requested_by_user_id INT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'pending',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_driver_connections_user_one FOREIGN KEY (user_one_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_driver_connections_user_two FOREIGN KEY (user_two_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_driver_connections_requested_by FOREIGN KEY (requested_by_user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_driver_connection UNIQUE (user_one_id, user_two_id),
  INDEX idx_driver_connections_status (status)
);

CREATE TABLE IF NOT EXISTS user_blocks (
  id INT AUTO_INCREMENT PRIMARY KEY,
  blocker_user_id INT NOT NULL,
  blocked_user_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_user_blocks_blocker FOREIGN KEY (blocker_user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_user_blocks_blocked FOREIGN KEY (blocked_user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_user_block UNIQUE (blocker_user_id, blocked_user_id),
  INDEX idx_user_blocks_blocked (blocked_user_id)
);

CREATE TABLE IF NOT EXISTS community_reports (
  id INT AUTO_INCREMENT PRIMARY KEY,
  reporter_user_id INT NULL,
  reported_user_id INT NULL,
  post_id INT NULL,
  comment_id INT NULL,
  share_id INT NULL,
  content_type VARCHAR(20) NOT NULL,
  reason VARCHAR(40) NOT NULL,
  details VARCHAR(500) NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'open',
  resolution_note VARCHAR(500) NULL,
  reviewed_by_admin_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  reviewed_at DATETIME NULL,
  CONSTRAINT fk_community_reports_reporter FOREIGN KEY (reporter_user_id) REFERENCES users(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_community_reports_reported_user FOREIGN KEY (reported_user_id) REFERENCES users(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_community_reports_post FOREIGN KEY (post_id) REFERENCES social_posts(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_community_reports_comment FOREIGN KEY (comment_id) REFERENCES social_comments(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_community_reports_share FOREIGN KEY (share_id) REFERENCES social_shares(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_community_reports_admin FOREIGN KEY (reviewed_by_admin_id) REFERENCES enterprise_admins(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  INDEX idx_community_reports_status (status),
  INDEX idx_community_reports_created (created_at)
);

CREATE TABLE IF NOT EXISTS track_subscriptions (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  user_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_track_subscriptions_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_track_subscriptions_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT uniq_track_subscription UNIQUE (track_id, user_id)
);

CREATE TABLE IF NOT EXISTS track_waiver_templates (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  title VARCHAR(255) NOT NULL,
  boldsign_template_id VARCHAR(255) NOT NULL,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  required_for_checkin TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_waiver_templates_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS driver_waivers (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  driver_id INT NOT NULL,
  event_id INT NULL,
  waiver_template_id INT NOT NULL,
  boldsign_document_id VARCHAR(255) NULL,
  boldsign_signer_email VARCHAR(255) NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'not_sent',
  signing_url TEXT NULL,
  signed_pdf_url TEXT NULL,
  webhook_payload JSON NULL,
  sent_at DATETIME NULL,
  viewed_at DATETIME NULL,
  signed_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_driver_waivers_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_driver_waivers_driver FOREIGN KEY (driver_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_driver_waivers_event FOREIGN KEY (event_id) REFERENCES events(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_driver_waivers_template FOREIGN KEY (waiver_template_id) REFERENCES track_waiver_templates(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  INDEX idx_driver_waivers_document_id (boldsign_document_id),
  INDEX idx_driver_waivers_status (status)
);

INSERT INTO tracks (name, city, state)
VALUES ('Demo Speedway', 'Austin', 'TX')
ON DUPLICATE KEY UPDATE name = VALUES(name);

INSERT INTO employees (track_id, full_name, email, password_hash, role)
SELECT t.id, 'Demo Employee', 'employee@track.local',
       'scrypt:32768:8:1$hpe5m7nSpcXe2SyA$4c1de5076c48f33169830766d0a522823db14513e9e6620a281ec39ca14fa9950a1800cca5498b97adb80d8c3f3bcd7d1fd5c2d6d2a7ecca64204a5f32ebfe41',
       'office_staff'
FROM tracks t
WHERE t.name = 'Demo Speedway'
  AND NOT EXISTS (
    SELECT 1 FROM employees e WHERE e.email = 'employee@track.local'
  );

ALTER TABLE tracks
  ADD COLUMN IF NOT EXISTS layout_image_path VARCHAR(255) NULL,
  ADD COLUMN IF NOT EXISTS logo_image_path VARCHAR(500) NULL;

ALTER TABLE events
  ADD COLUMN IF NOT EXISTS event_type VARCHAR(20) NOT NULL DEFAULT 'public',
  ADD COLUMN IF NOT EXISTS private_owner_user_id INT NULL,
  ADD COLUMN IF NOT EXISTS private_guest_notes TEXT NULL,
  ADD COLUMN IF NOT EXISTS waiver_template_id INT NULL;

CREATE TABLE IF NOT EXISTS private_rental_slots (
  id INT AUTO_INCREMENT PRIMARY KEY,
  track_id INT NOT NULL,
  name VARCHAR(120) NOT NULL DEFAULT 'Private track rental',
  slot_date DATE NOT NULL,
  start_time TIME NOT NULL,
  end_time TIME NOT NULL,
  price_cents INT NOT NULL DEFAULT 0,
  driver_limit INT NOT NULL DEFAULT 1,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  cleared_at DATETIME NULL,
  created_by_employee_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_private_rental_slots_track FOREIGN KEY (track_id) REFERENCES tracks(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_private_rental_slots_employee FOREIGN KEY (created_by_employee_id) REFERENCES employees(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT uniq_private_rental_slot_window UNIQUE (track_id, slot_date, start_time, end_time),
  INDEX idx_private_rental_slots_track_date (track_id, slot_date)
);

CREATE TABLE IF NOT EXISTS private_rental_invitations (
  id INT AUTO_INCREMENT PRIMARY KEY,
  event_id INT NOT NULL,
  recipient_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  read_at DATETIME NULL,
  CONSTRAINT fk_rental_invite_event FOREIGN KEY (event_id) REFERENCES events(id) ON DELETE CASCADE,
  CONSTRAINT fk_rental_invite_recipient FOREIGN KEY (recipient_id) REFERENCES users(id) ON DELETE CASCADE,
  UNIQUE KEY uniq_private_rental_invitation (event_id, recipient_id),
  INDEX idx_private_rental_invitation_recipient (recipient_id)
);

CREATE TABLE IF NOT EXISTS private_rental_bookings (
  id INT AUTO_INCREMENT PRIMARY KEY,
  slot_id INT NOT NULL,
  user_id INT NOT NULL,
  car_id INT NOT NULL,
  event_id INT NULL UNIQUE,
  amount_cents INT NOT NULL DEFAULT 0,
  payment_method VARCHAR(50) NOT NULL DEFAULT 'stripe',
  payment_mode VARCHAR(10) NOT NULL DEFAULT 'live',
  payment_status VARCHAR(30) NOT NULL DEFAULT 'pending',
  provider_session_id VARCHAR(255) NULL,
  provider_checkout_url TEXT NULL,
  provider_transaction_id VARCHAR(255) NULL,
  paid_at DATETIME NULL,
  failure_reason VARCHAR(255) NULL,
  status VARCHAR(30) NOT NULL DEFAULT 'pending',
  expires_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_private_rental_bookings_slot FOREIGN KEY (slot_id) REFERENCES private_rental_slots(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_private_rental_bookings_user FOREIGN KEY (user_id) REFERENCES users(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_private_rental_bookings_car FOREIGN KEY (car_id) REFERENCES cars(id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_private_rental_bookings_event FOREIGN KEY (event_id) REFERENCES events(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  INDEX idx_private_rental_booking_slot_status (slot_id, status)
);

CREATE TABLE IF NOT EXISTS event_lineup_lanes (
  id INT AUTO_INCREMENT PRIMARY KEY,
  event_id INT NOT NULL,
  name VARCHAR(80) NOT NULL,
  description VARCHAR(240) NULL,
  sort_order INT NOT NULL DEFAULT 0,
  updated_by_employee_id INT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_event_lineup_lanes_event FOREIGN KEY (event_id) REFERENCES events(id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_event_lineup_lanes_employee FOREIGN KEY (updated_by_employee_id) REFERENCES employees(id)
    ON DELETE SET NULL ON UPDATE CASCADE,
  INDEX idx_event_lineup_lanes_order (event_id, sort_order)
);

CREATE TABLE IF NOT EXISTS mobile_refresh_tokens (
  id INT AUTO_INCREMENT PRIMARY KEY,
  account_type VARCHAR(20) NOT NULL,
  account_id INT NOT NULL,
  token_hash VARCHAR(64) NOT NULL UNIQUE,
  device_name VARCHAR(150) NULL,
  expires_at DATETIME NOT NULL,
  last_used_at DATETIME NULL,
  revoked_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX ix_mobile_refresh_tokens_account_type (account_type),
  INDEX ix_mobile_refresh_tokens_account_id (account_id),
  INDEX ix_mobile_refresh_tokens_expires_at (expires_at),
  INDEX idx_mobile_session_account (account_type, account_id)
);
