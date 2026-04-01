"""
State management for the Life Ops Agent.
Handles reminders, conversation history, and persistent state.
"""

import os
import json
import logging
import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

STATE_FILE = "agent_state.json"

_default_state = {
    "reminders": [],
    "conversation_history": [],
    "last_briefing_date": None,
    "last_recap_date": None,
    "preferences": {
        "timezone": "America/New_York",
        "morning_briefing": True,
        "evening_recap": True,
        "workout_reminders": True,
    },
}


def load_state():
    """Load agent state from disk."""
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r") as f:
                state = json.load(f)
            # Merge with defaults for any missing keys
            for key, value in _default_state.items():
                if key not in state:
                    state[key] = value
            return state
    except Exception as e:
        logger.error(f"Error loading state: {e}")
    return _default_state.copy()


def save_state(state):
    """Save agent state to disk."""
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2, default=str)
    except Exception as e:
        logger.error(f"Error saving state: {e}")


def add_reminder(message, remind_at):
    """Add a reminder to the state."""
    state = load_state()
    reminder = {
        "id": len(state["reminders"]) + 1,
        "message": message,
        "remind_at": remind_at,
        "created_at": datetime.datetime.now().isoformat(),
        "sent": False,
    }
    state["reminders"].append(reminder)
    save_state(state)
    return reminder


def get_pending_reminders():
    """Get all unsent reminders that are due."""
    import pytz

    state = load_state()
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    now = datetime.datetime.now(tz)
    due = []

    for reminder in state["reminders"]:
        if reminder.get("sent"):
            continue
        try:
            remind_time = datetime.datetime.fromisoformat(reminder["remind_at"])
            if not remind_time.tzinfo:
                remind_time = tz.localize(remind_time)
            if remind_time <= now:
                due.append(reminder)
        except (ValueError, TypeError):
            # If we can't parse the time, skip it
            logger.warning(f"Could not parse reminder time: {reminder['remind_at']}")
            continue

    return due


def mark_reminder_sent(reminder_id):
    """Mark a reminder as sent."""
    state = load_state()
    for reminder in state["reminders"]:
        if reminder.get("id") == reminder_id:
            reminder["sent"] = True
            break
    save_state(state)


def add_conversation_message(role, content):
    """Add a message to conversation history (keep last 20 exchanges)."""
    state = load_state()
    state["conversation_history"].append(
        {"role": role, "content": content, "timestamp": datetime.datetime.now().isoformat()}
    )
    # Keep only last 20 messages to avoid token bloat
    if len(state["conversation_history"]) > 40:
        state["conversation_history"] = state["conversation_history"][-40:]
    save_state(state)


def get_conversation_history():
    """Get recent conversation history formatted for Claude."""
    state = load_state()
    history = []
    for msg in state["conversation_history"][-20:]:
        history.append({"role": msg["role"], "content": msg["content"]})
    return history


def clear_old_reminders(days=7):
    """Clean up old sent reminders."""
    state = load_state()
    cutoff = datetime.datetime.now() - datetime.timedelta(days=days)
    state["reminders"] = [
        r
        for r in state["reminders"]
        if not r.get("sent")
        or datetime.datetime.fromisoformat(r.get("created_at", "2099-01-01")) > cutoff
    ]
    save_state(state)
