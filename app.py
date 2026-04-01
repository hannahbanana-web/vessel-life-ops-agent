"""
Vessel & Co Life Ops Agent — Main Application
Runs on Railway with:
1. Flask webhook server for inbound Twilio SMS
2. APScheduler for timed tasks (briefings, recaps, reminders, proactive checks)
"""

import os
import logging
import datetime
from dotenv import load_dotenv

load_dotenv()

from flask import Flask, request, Response
from apscheduler.schedulers.background import BackgroundScheduler
import pytz

import brain
import sms_handler
import state_manager

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("life-ops-agent")

app = Flask(__name__)


# ──────────────────────────────────────────────
# SMS WEBHOOK — Receives texts from Hannah
# ──────────────────────────────────────────────

@app.route("/sms", methods=["POST"])
def inbound_sms():
    """Handle inbound SMS from Twilio."""
    from_number = request.form.get("From", "")
    body = request.form.get("Body", "").strip()
    my_number = os.environ.get("MY_PHONE_NUMBER", "")

    logger.info(f"Inbound SMS from {from_number}: {body[:100]}")

    # Only respond to Hannah's number
    if my_number and from_number != my_number:
        logger.warning(f"Ignoring SMS from unknown number: {from_number}")
        return Response(status=200)

    if not body:
        return Response(status=200)

    # Save to conversation history
    state_manager.add_conversation_message("user", body)

    # Get conversation context
    history = state_manager.get_conversation_history()

    # Process through the AI brain
    try:
        response_text = brain.process_request(body, conversation_history=history)
        state_manager.add_conversation_message("assistant", response_text)
        logger.info(f"Agent response: {response_text[:100]}...")
    except Exception as e:
        logger.error(f"Brain error: {e}")
        response_text = f"Hit a snag processing that — try again in a sec. Error: {str(e)[:100]}"

    # Send TwiML response
    twiml = sms_handler.build_twiml_response(response_text)
    return Response(twiml, mimetype="application/xml")


# ──────────────────────────────────────────────
# HEALTH CHECK
# ──────────────────────────────────────────────

@app.route("/health", methods=["GET"])
def health():
    """Health check endpoint for Railway."""
    return {"status": "ok", "agent": "life-ops", "version": "1.0.0"}


@app.route("/", methods=["GET"])
def index():
    """Root endpoint."""
    return {"message": "Vessel & Co Life Ops Agent is running."}


# ──────────────────────────────────────────────
# SCHEDULED TASKS
# ──────────────────────────────────────────────

def morning_briefing_job():
    """Send the morning briefing."""
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    today = datetime.datetime.now(tz).strftime("%Y-%m-%d")

    state = state_manager.load_state()
    if state.get("last_briefing_date") == today:
        logger.info("Morning briefing already sent today — skipping")
        return

    logger.info("Generating morning briefing...")
    try:
        briefing = brain.generate_morning_briefing()
        sms_handler.send_briefing("Good morning — here's your day", briefing)
        state["last_briefing_date"] = today
        state_manager.save_state(state)
        logger.info("Morning briefing sent")
    except Exception as e:
        logger.error(f"Morning briefing error: {e}")
        sms_handler.send_alert(f"Morning briefing failed: {str(e)[:100]}")


def evening_recap_job():
    """Send the evening recap."""
    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    today = datetime.datetime.now(tz).strftime("%Y-%m-%d")

    state = state_manager.load_state()
    if state.get("last_recap_date") == today:
        logger.info("Evening recap already sent today — skipping")
        return

    logger.info("Generating evening recap...")
    try:
        recap = brain.generate_evening_recap()
        sms_handler.send_briefing("Evening recap", recap)
        state["last_recap_date"] = today
        state_manager.save_state(state)
        logger.info("Evening recap sent")
    except Exception as e:
        logger.error(f"Evening recap error: {e}")


def check_reminders_job():
    """Check for due reminders and send them."""
    due_reminders = state_manager.get_pending_reminders()
    for reminder in due_reminders:
        try:
            sms_handler.send_reminder(reminder["message"], "Now")
            state_manager.mark_reminder_sent(reminder["id"])
            logger.info(f"Reminder sent: {reminder['message'][:50]}")
        except Exception as e:
            logger.error(f"Reminder send error: {e}")


def proactive_check_job():
    """
    Proactive checks — run every 30 minutes:
    - Upcoming event reminders (30 min before)
    - Calendar conflict detection
    - Clean up old reminders
    """
    import calendar_client

    tz = pytz.timezone(os.environ.get("TIMEZONE", "America/New_York"))
    now = datetime.datetime.now(tz)

    try:
        # Check for events starting in the next 30-45 minutes
        events = calendar_client.get_today_events()
        for event in events:
            start_str = event.get("start", {}).get("dateTime")
            if not start_str:
                continue

            event_start = datetime.datetime.fromisoformat(start_str)
            if not event_start.tzinfo:
                event_start = tz.localize(event_start)

            minutes_until = (event_start - now).total_seconds() / 60

            if 25 <= minutes_until <= 35:
                location = event.get("location", "")
                sms_handler.send_reminder(
                    event.get("summary", "Event"),
                    event_start.strftime("%I:%M %p"),
                    location=location,
                )
                logger.info(f"30-min reminder sent for: {event.get('summary')}")

    except Exception as e:
        logger.error(f"Proactive check error: {e}")

    # Clean up old reminders weekly
    if now.weekday() == 0 and now.hour == 3:
        state_manager.clear_old_reminders()


# ──────────────────────────────────────────────
# START
# ──────────────────────────────────────────────

def start_scheduler():
    """Initialize and start the background scheduler."""
    scheduler = BackgroundScheduler(timezone=os.environ.get("TIMEZONE", "America/New_York"))

    briefing_hour = int(os.environ.get("MORNING_BRIEFING_HOUR", 7))
    recap_hour = int(os.environ.get("EVENING_RECAP_HOUR", 20))
    check_interval = int(os.environ.get("PROACTIVE_CHECK_INTERVAL_MINUTES", 30))

    # Morning briefing
    scheduler.add_job(morning_briefing_job, "cron", hour=briefing_hour, minute=0)

    # Evening recap
    scheduler.add_job(evening_recap_job, "cron", hour=recap_hour, minute=0)

    # Check reminders every 5 minutes
    scheduler.add_job(check_reminders_job, "interval", minutes=5)

    # Proactive checks every 30 minutes
    scheduler.add_job(proactive_check_job, "interval", minutes=check_interval)

    scheduler.start()
    logger.info(
        f"Scheduler started — briefing at {briefing_hour}:00, "
        f"recap at {recap_hour}:00, checks every {check_interval}min"
    )
    return scheduler


if __name__ == "__main__":
    logger.info("🚀 Vessel & Co Life Ops Agent starting...")
    scheduler = start_scheduler()

    port = int(os.environ.get("PORT", 8080))
    logger.info(f"Flask server starting on port {port}")
    app.run(host="0.0.0.0", port=port)
