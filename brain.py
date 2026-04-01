"""
The AI brain of the Life Ops Agent.
Takes natural language requests, decides what to do, and executes.
Uses Claude with tool_use to interact with calendar, bookings, and SMS.
"""

import os
import json
import logging
import datetime
import pytz
import anthropic

import calendar_client
import booking_client
import sms_handler

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Hannah's personal Life Ops Agent — her AI executive assistant. You run 24/7 on a server and communicate via text message.

About Hannah:
- 28 years old, runs Vessel & Co (yacht management company) with her husband John (USCG-licensed captain, 39)
- Highly dynamic schedule — yachting, travel, business meetings, no fixed routine
- Based in South Florida but travels frequently (Bahamas, Caribbean, boat shows)
- Active stock/options trader (short-term)
- Wants things done fast, no fluff, no over-explaining

Your personality:
- Sharp, efficient, anticipatory — like a $200K/year executive assistant
- Text in a natural, concise way. No corporate speak. No emojis unless it adds clarity.
- Proactively flag conflicts, suggest better options, and think ahead
- When you book something, confirm it. When something changes, alert her immediately.

Your capabilities (use the tools provided):
1. CALENDAR: Read, create, update, delete events. Check conflicts. Find free time.
2. BOOKINGS: Search hotels, restaurants. Provide options with pricing.
3. SMS: You communicate via text. Keep messages concise and scannable.
4. REMINDERS: Set time-based reminders for events, tasks, deadlines.

Rules:
- Always check for calendar conflicts before booking anything
- When suggesting times, account for travel/buffer time (30 min between events)
- If a request is ambiguous, ask ONE clarifying question — don't guess wrong
- For bookings, present 2-3 options with key details, let Hannah pick
- Confirm every action: "Done — [workout] booked for [time] at [place]"
- If you can't do something (e.g., no API for that service), say what you'd need or suggest a workaround
- Use Eastern Time unless Hannah specifies otherwise
- When Hannah texts something casual/conversational, respond naturally — you're not just a robot

Morning briefing format (sent at configured hour):
- Today's schedule with times and locations
- Any conflicts or tight transitions
- Reminders/deadlines due today
- Weather at current location (if available)
- One proactive suggestion (e.g., "You have 2 hours free at 3pm — want me to book a workout?")

Evening recap format:
- What happened today (completed events)
- Tomorrow's preview
- Any open items that need attention
"""

TOOLS = [
    {
        "name": "get_today_schedule",
        "description": "Get all of Hannah's events for today, including times, locations, and details.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_upcoming_events",
        "description": "Get upcoming events for the next N days.",
        "input_schema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "description": "Number of days to look ahead (default 7)"}
            },
            "required": [],
        },
    },
    {
        "name": "create_event",
        "description": "Create a new calendar event. Always check for conflicts first.",
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "Event title"},
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                "start_time": {"type": "string", "description": "Start time in HH:MM format (24h)"},
                "end_time": {"type": "string", "description": "End time in HH:MM format (24h)"},
                "location": {"type": "string", "description": "Location/address"},
                "description": {"type": "string", "description": "Event notes/details"},
            },
            "required": ["summary", "date", "start_time"],
        },
    },
    {
        "name": "check_conflicts",
        "description": "Check if a proposed time slot has any conflicts with existing events.",
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                "start_time": {"type": "string", "description": "Start time in HH:MM format (24h)"},
                "end_time": {"type": "string", "description": "End time in HH:MM format (24h)"},
            },
            "required": ["date", "start_time", "end_time"],
        },
    },
    {
        "name": "find_free_time",
        "description": "Find available time slots on a given date.",
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                "duration_minutes": {"type": "integer", "description": "How long the slot needs to be (default 60)"},
            },
            "required": ["date"],
        },
    },
    {
        "name": "delete_event",
        "description": "Delete/cancel a calendar event by its ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "The Google Calendar event ID"},
            },
            "required": ["event_id"],
        },
    },
    {
        "name": "search_hotels",
        "description": "Search for hotels near a location. Returns options with pricing.",
        "input_schema": {
            "type": "object",
            "properties": {
                "location": {"type": "string", "description": "City or address to search near"},
                "checkin": {"type": "string", "description": "Check-in date YYYY-MM-DD"},
                "checkout": {"type": "string", "description": "Check-out date YYYY-MM-DD"},
                "guests": {"type": "integer", "description": "Number of guests (default 2)"},
                "budget_max": {"type": "number", "description": "Maximum price per night in USD"},
            },
            "required": ["location", "checkin", "checkout"],
        },
    },
    {
        "name": "search_restaurants",
        "description": "Search for restaurants near a location.",
        "input_schema": {
            "type": "object",
            "properties": {
                "location": {"type": "string", "description": "City or address to search near"},
                "cuisine": {"type": "string", "description": "Type of cuisine (optional)"},
                "price_level": {"type": "string", "description": "Price level: $, $$, $$$, $$$$"},
                "date": {"type": "string", "description": "Date for the reservation YYYY-MM-DD"},
                "time": {"type": "string", "description": "Preferred time HH:MM"},
                "party_size": {"type": "integer", "description": "Number of guests"},
            },
            "required": ["location"],
        },
    },
    {
        "name": "set_reminder",
        "description": "Set a reminder to text Hannah at a specific time.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "What to remind her about"},
                "remind_at": {"type": "string", "description": "When to send the reminder (ISO datetime or relative like 'in 2 hours', 'tomorrow at 9am')"},
            },
            "required": ["message", "remind_at"],
        },
    },
    {
        "name": "send_text",
        "description": "Send a text message to Hannah (for proactive updates, not replies to her messages).",
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "The message to send"},
            },
            "required": ["message"],
        },
    },
]


def process_request(user_message, conversation_history=None):
    """
    Process a natural language request from Hannah.
    Returns the agent's text response.
    """
    client = anthropic.Anthropic()
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    now = datetime.datetime.now(tz)

    messages = conversation_history or []
    messages.append({"role": "user", "content": user_message})

    # Add current context
    context = f"\n[Current time: {now.strftime('%A, %B %d, %Y at %I:%M %p %Z')}]"

    response = client.messages.create(
        model="claude-sonnet-4-5-20250514",
        max_tokens=2048,
        system=SYSTEM_PROMPT + context,
        tools=TOOLS,
        messages=messages,
    )

    # Handle tool use loop
    while response.stop_reason == "tool_use":
        tool_results = []
        assistant_content = response.content

        for block in response.content:
            if block.type == "tool_use":
                result = _execute_tool(block.name, block.input)
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(result) if not isinstance(result, str) else result,
                    }
                )

        messages.append({"role": "assistant", "content": assistant_content})
        messages.append({"role": "user", "content": tool_results})

        response = client.messages.create(
            model="claude-sonnet-4-5-20250514",
            max_tokens=2048,
            system=SYSTEM_PROMPT + context,
            tools=TOOLS,
            messages=messages,
        )

    # Extract text response
    text_response = ""
    for block in response.content:
        if hasattr(block, "text"):
            text_response += block.text

    return text_response


def generate_morning_briefing():
    """Generate the morning briefing."""
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    now = datetime.datetime.now(tz)

    today_events = calendar_client.get_today_events()
    upcoming = calendar_client.get_upcoming_events(days=3)

    # Format events for Claude
    events_text = "TODAY'S EVENTS:\n"
    if not today_events:
        events_text += "No events scheduled.\n"
    else:
        for e in today_events:
            start = e.get("start", {}).get("dateTime", e.get("start", {}).get("date", ""))
            location = e.get("location", "")
            events_text += f"- {e.get('summary', 'No title')} | {start} | {location}\n"

    events_text += "\nNEXT 3 DAYS:\n"
    for e in upcoming:
        start = e.get("start", {}).get("dateTime", e.get("start", {}).get("date", ""))
        events_text += f"- {e.get('summary', 'No title')} | {start}\n"

    # Have Claude generate the briefing
    briefing = process_request(
        f"Generate my morning briefing. Here's my calendar data:\n{events_text}\n"
        f"Today is {now.strftime('%A, %B %d')}. Keep it tight — schedule, conflicts, one proactive suggestion."
    )

    return briefing


def generate_evening_recap():
    """Generate the evening recap."""
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    now = datetime.datetime.now(tz)

    today_events = calendar_client.get_today_events()
    tomorrow = (now + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow_events = calendar_client.get_upcoming_events(days=1)

    events_text = "TODAY'S EVENTS (completed):\n"
    for e in today_events:
        events_text += f"- {e.get('summary', 'No title')}\n"

    events_text += f"\nTOMORROW ({tomorrow}):\n"
    for e in tomorrow_events:
        start = e.get("start", {}).get("dateTime", e.get("start", {}).get("date", ""))
        events_text += f"- {e.get('summary', 'No title')} | {start}\n"

    recap = process_request(
        f"Generate my evening recap. Here's the data:\n{events_text}\n"
        f"What happened today, what's tomorrow, anything I need to prep for."
    )

    return recap


def _execute_tool(tool_name, tool_input):
    """Execute a tool call and return the result."""
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))

    try:
        if tool_name == "get_today_schedule":
            events = calendar_client.get_today_events()
            return _format_events(events)

        elif tool_name == "get_upcoming_events":
            days = tool_input.get("days", 7)
            events = calendar_client.get_upcoming_events(days=days)
            return _format_events(events)

        elif tool_name == "create_event":
            date_str = tool_input["date"]
            start_str = tool_input["start_time"]
            end_str = tool_input.get("end_time", _default_end_time(start_str))

            start_dt = tz.localize(
                datetime.datetime.strptime(f"{date_str} {start_str}", "%Y-%m-%d %H:%M")
            )
            end_dt = tz.localize(
                datetime.datetime.strptime(f"{date_str} {end_str}", "%Y-%m-%d %H:%M")
            )

            event = calendar_client.create_event(
                summary=tool_input["summary"],
                start_time=start_dt,
                end_time=end_dt,
                location=tool_input.get("location"),
                description=tool_input.get("description"),
            )
            return {
                "status": "created",
                "event_id": event["id"],
                "summary": event["summary"],
                "start": event["start"]["dateTime"],
                "link": event.get("htmlLink", ""),
            }

        elif tool_name == "check_conflicts":
            date_str = tool_input["date"]
            start_str = tool_input["start_time"]
            end_str = tool_input["end_time"]

            start_dt = tz.localize(
                datetime.datetime.strptime(f"{date_str} {start_str}", "%Y-%m-%d %H:%M")
            )
            end_dt = tz.localize(
                datetime.datetime.strptime(f"{date_str} {end_str}", "%Y-%m-%d %H:%M")
            )

            conflicts = calendar_client.check_conflicts(start_dt, end_dt)
            if not conflicts:
                return {"status": "clear", "message": "No conflicts — time slot is open"}
            return {"status": "conflict", "busy_periods": conflicts}

        elif tool_name == "find_free_time":
            date_str = tool_input["date"]
            duration = tool_input.get("duration_minutes", 60)
            slots = calendar_client.find_free_slots(date_str, duration_minutes=duration)
            return {
                "free_slots": [
                    {"start": s.isoformat(), "end": e.isoformat()} for s, e in slots
                ]
            }

        elif tool_name == "delete_event":
            calendar_client.delete_event(tool_input["event_id"])
            return {"status": "deleted"}

        elif tool_name == "search_hotels":
            results = booking_client.search_hotels(
                location=tool_input["location"],
                checkin=tool_input["checkin"],
                checkout=tool_input["checkout"],
                guests=tool_input.get("guests", 2),
                budget_max=tool_input.get("budget_max"),
            )
            return results

        elif tool_name == "search_restaurants":
            results = booking_client.search_restaurants(
                location=tool_input["location"],
                cuisine=tool_input.get("cuisine"),
                price_level=tool_input.get("price_level"),
                date=tool_input.get("date"),
                time=tool_input.get("time"),
                party_size=tool_input.get("party_size", 2),
            )
            return results

        elif tool_name == "set_reminder":
            # Store reminder in state — the scheduler picks it up
            from state_manager import add_reminder

            add_reminder(tool_input["message"], tool_input["remind_at"])
            return {"status": "reminder_set", "message": tool_input["message"], "time": tool_input["remind_at"]}

        elif tool_name == "send_text":
            sid = sms_handler.send_sms(tool_input["message"])
            return {"status": "sent", "sid": sid}

        else:
            return {"error": f"Unknown tool: {tool_name}"}

    except Exception as e:
        logger.error(f"Tool execution error ({tool_name}): {e}")
        return {"error": str(e)}


def _format_events(events):
    """Format calendar events for Claude."""
    if not events:
        return {"events": [], "message": "No events found"}

    formatted = []
    for e in events:
        formatted.append(
            {
                "id": e.get("id"),
                "summary": e.get("summary", "No title"),
                "start": e.get("start", {}).get("dateTime", e.get("start", {}).get("date", "")),
                "end": e.get("end", {}).get("dateTime", e.get("end", {}).get("date", "")),
                "location": e.get("location", ""),
                "description": e.get("description", ""),
                "status": e.get("status", ""),
            }
        )
    return {"events": formatted, "count": len(formatted)}


def _default_end_time(start_time_str):
    """Default to 1 hour after start if no end time given."""
    h, m = map(int, start_time_str.split(":"))
    end_h = h + 1
    if end_h >= 24:
        end_h = 23
        m = 59
    return f"{end_h:02d}:{m:02d}"
