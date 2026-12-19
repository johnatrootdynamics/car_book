from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import current_app


def track_timezone():
    try:
        return ZoneInfo(current_app.config.get("TRACK_TIMEZONE") or "America/New_York")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def track_now():
    return datetime.now(track_timezone())


def event_has_ended(event, *, now=None):
    now = now if now is not None else track_now()
    if event.event_date != now.date():
        return event.event_date < now.date()
    return event.event_end_time is not None and now.time() > event.event_end_time


def format_track_time(instant, pattern):
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(track_timezone()).strftime(pattern)
