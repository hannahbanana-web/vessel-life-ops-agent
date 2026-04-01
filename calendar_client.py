"""
Google Calendar integration for the Life Ops Agent.
Handles reading, creating, updating, and conflict-checking events.
"""

import os
import json
import datetime
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
]


def get_calendar_service():
    """Build and return an authenticated Google Calendar service."""
    token_json = os.environ.get("GOOGLE_TOKEN_JSON")
    if not token_json:
        raise ValueError("GOOGLE_TOKEN_JSON environment variable not set")

    token_data = json.loads(token_json)
    creds = Credentials.from_authorized_user_info(token_data, SCOPES)

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        # Update the env var with refreshed token (for Railway persistence)
        new_token = json.loads(creds.to_json())
        os.environ["GOOGLE_TOKEN_JSON"] = json.dumps(new_token)

    return build("calendar", "v3", credentials=creds)


def get_upcoming_events(days=7, max_results=50):
    """Fetch upcoming events for the next N days."""
    service = get_calendar_service()
    now = datetime.datetime.utcnow()
    time_max = now + datetime.timedelta(days=days)

    events_result = (
        service.events()
        .list(
            calendarId="primary",
            timeMin=now.isoformat() + "Z",
            timeMax=time_max.isoformat() + "Z",
            maxResults=max_results,
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    return events_result.get("items", [])


def get_today_events():
    """Get all events for today."""
    import pytz

    tz_name = os.environ.get("TIMEZONE", "America/New_York")
    tz = pytz.timezone(tz_name)
    now = datetime.datetime.now(tz)
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)

    service = get_calendar_service()
    events_result = (
        service.events()
        .list(
            calendarId="primary",
            timeMin=start_of_day.isoformat(),
            timeMax=end_of_day.isoformat(),
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    return events_result.get("items", [])


def create_event(summary, start_time, end_time, location=None, description=None):
    """
    Create a calendar event.
    start_time and end_time should be ISO format strings or datetime objects.
    """
    service = get_calendar_service()

    event = {
        "summary": summary,
        "start": {"dateTime": _to_iso(start_time), "timeZone": os.environ.get("TIMEZONE", "America/New_York")},
        "end": {"dateTime": _to_iso(end_time), "timeZone": os.environ.get("TIMEZONE", "America/New_York")},
    }
    if location:
        event["location"] = location
    if description:
        event["description"] = description

    created = service.events().insert(calendarId="primary", body=event).execute()
    return created


def check_conflicts(start_time, end_time):
    """Check if a proposed time slot has conflicts."""
    service = get_calendar_service()

    body = {
        "timeMin": _to_iso(start_time),
        "timeMax": _to_iso(end_time),
        "items": [{"id": "primary"}],
    }
    result = service.freebusy().query(body=body).execute()
    busy = result.get("calendars", {}).get("primary", {}).get("busy", [])
    return busy  # Empty list means no conflicts


def find_free_slots(date, duration_minutes=60, start_hour=7, end_hour=21):
    """
    Find available time slots on a given date.
    Returns list of (start, end) tuples.
    """
    import pytz

    tz_name = os.environ.get("TIMEZONE", "America/New_York")
    tz = pytz.timezone(tz_name)

    if isinstance(date, str):
        date = datetime.datetime.strptime(date, "%Y-%m-%d").date()

    day_start = tz.localize(datetime.datetime.combine(date, datetime.time(start_hour, 0)))
    day_end = tz.localize(datetime.datetime.combine(date, datetime.time(end_hour, 0)))

    # Get all events for that day
    service = get_calendar_service()
    events = (
        service.events()
        .list(
            calendarId="primary",
            timeMin=day_start.isoformat(),
            timeMax=day_end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
        .get("items", [])
    )

    # Build busy blocks
    busy = []
    for event in events:
        start = event["start"].get("dateTime")
        end = event["end"].get("dateTime")
        if start and end:
            busy.append(
                (
                    datetime.datetime.fromisoformat(start),
                    datetime.datetime.fromisoformat(end),
                )
            )

    # Find gaps
    free_slots = []
    current = day_start
    duration = datetime.timedelta(minutes=duration_minutes)

    for busy_start, busy_end in sorted(busy):
        if current + duration <= busy_start:
            free_slots.append((current, busy_start))
        current = max(current, busy_end)

    if current + duration <= day_end:
        free_slots.append((current, day_end))

    return free_slots


def delete_event(event_id):
    """Delete an event by ID."""
    service = get_calendar_service()
    service.events().delete(calendarId="primary", eventId=event_id).execute()


def update_event(event_id, updates):
    """
    Update an event. `updates` is a dict of fields to patch.
    E.g., {"summary": "New title", "location": "New place"}
    """
    service = get_calendar_service()
    event = service.events().get(calendarId="primary", eventId=event_id).execute()
    event.update(updates)
    updated = (
        service.events()
        .update(calendarId="primary", eventId=event_id, body=event)
        .execute()
    )
    return updated


def _to_iso(dt):
    """Convert datetime or string to ISO format."""
    if isinstance(dt, str):
        return dt
    return dt.isoformat()
