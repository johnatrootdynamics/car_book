from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app


def track_timezone():
    try:
        return ZoneInfo(current_app.config.get("TRACK_TIMEZONE") or "America/New_York")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def track_now():
    return datetime.now(track_timezone())


def event_end_at(event):
    if event.event_end_time is None:
        return datetime.combine(event.event_date + timedelta(days=1), time.min, tzinfo=track_timezone())
    return datetime.combine(event.event_date, event.event_end_time, tzinfo=track_timezone())


def event_end_utc(event):
    return event_end_at(event).astimezone(timezone.utc).replace(tzinfo=None)


def event_has_ended(event, *, now=None):
    now = now if now is not None else track_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=track_timezone())
    return now.astimezone(timezone.utc) >= event_end_at(event).astimezone(timezone.utc)


def format_track_time(instant, pattern):
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(track_timezone()).strftime(pattern)
