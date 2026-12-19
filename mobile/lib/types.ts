export type Account = {
  id: number;
  type: 'user' | 'employee' | 'admin' | 'vendor';
  name: string;
  email: string;
  must_change_password: boolean;
  role?: 'track_staff' | 'office_staff';
  track_id?: number;
  track_name?: string;
  business_name?: string;
};

export type TrackEvent = {
  id: number;
  name: string;
  date: string;
  waiver_status?: 'signed' | 'missing' | 'not_required';
  start_time?: string | null;
  end_time?: string | null;
  type: string;
  track: { id: number; name: string; location: string };
  prices: { driver: number; spectator: number; vendor: number };
  has_driver_ticket?: boolean;
  has_event_access?: boolean;
  ticket_status?: string;
  is_past?: boolean;
  has_ended?: boolean;
  can_view_live_track?: boolean;
  can_edit_private_day?: boolean;
  guest_notes?: string | null;
  availability?: Record<string, { capacity: number; sold: number; remaining: number | null; unlimited: boolean; sold_out: boolean }>;
};

export type EventDetail = TrackEvent & {
  can_manage_guests?: boolean;
  checklist?: {
    waiver: 'signed' | 'missing' | 'not_required';
    checked_in: boolean;
    inspection: 'passed' | 'needs_attention' | 'not_started';
  };
  tickets?: EventPass[];
  registration?: { checked_in_at: string | null; ticket_code: string; car: { label: string }; qr_value?: string } | null;
  vendors?: { id: number | null; business_name: string }[];
  checked_in_count?: number;
  ticket_summary?: Record<'spectator' | 'driver' | 'vendor', { purchased: number; checked_in: number }>;
};

export type EventPass = {
  kind: string;
  code: string | null;
  ticket_type: string;
  checked_in_at: string | null;
  qr_value: string | null;
  wallet: { apple?: string; google?: string };
};

export type RentalSlot = {
  id: number;
  name: string;
  date: string;
  start_time: string;
  end_time: string;
  price: number;
  driver_limit: number;
  track: { id: number; name: string; logo_url?: string | null };
  status: 'open' | 'held' | 'booked';
};

export type RentalAvailability = { today: string; rentals: RentalSlot[] };

export type Car = {
  id: number;
  year: number;
  make: string;
  model: string;
  color?: string | null;
  label: string;
  image_url?: string | null;
};

export type RunParticipant = {
  driver: {
    id: number;
    username: string;
    name: string;
    initials: string;
    image_url?: string | null;
  };
  car: Car;
  entered_at: string;
  exited_at?: string | null;
};

export type RunVideo = {
  id: number;
  name: string;
  status: string;
  url?: string | null;
  uploaded_at?: string | null;
};

export type DriverRun = {
  can_share?: boolean;
  id: number;
  status: string;
  started_at: string;
  ended_at?: string | null;
  duration_seconds?: number | null;
  event?: TrackEvent | null;
  track: { id: number; name: string; location: string };
  car?: Car | null;
  entered_at?: string | null;
  exited_at?: string | null;
  participants: RunParticipant[];
  videos: RunVideo[];
  shared: boolean;
};
