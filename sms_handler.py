"""
Twilio SMS handler for the Life Ops Agent.
- Receives inbound texts from Hannah and routes them to the AI brain.
- Sends outbound alerts, confirmations, and briefings.
"""

import os
import logging
from twilio.rest import Client
from twilio.twiml.messaging_response import MessagingResponse

logger = logging.getLogger(__name__)


def get_twilio_client():
    """Build authenticated Twilio client."""
    sid = os.environ.get("TWILIO_ACCOUNT_SID")
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    if not sid or not token:
        logger.warning("Twilio credentials not configured — SMS disabled")
        return None
    return Client(sid, token)


def send_sms(message, to_number=None):
    """Send an SMS message."""
    client = get_twilio_client()
    if not client:
        logger.info(f"SMS skipped (no Twilio): {message[:80]}...")
        return None

    to = to_number or os.environ.get("MY_PHONE_NUMBER")
    from_number = os.environ.get("TWILIO_PHONE_NUMBER")

    if not to or not from_number:
        logger.warning("Phone numbers not configured")
        return None

    # Twilio SMS max is 1600 chars. Split if needed.
    if len(message) <= 1600:
        msg = client.messages.create(body=message, from_=from_number, to=to)
        logger.info(f"SMS sent: {msg.sid}")
        return msg.sid
    else:
        # Split into chunks at line breaks where possible
        chunks = _split_message(message, 1500)
        sids = []
        for i, chunk in enumerate(chunks):
            prefix = f"({i+1}/{len(chunks)}) " if len(chunks) > 1 else ""
            msg = client.messages.create(body=prefix + chunk, from_=from_number, to=to)
            sids.append(msg.sid)
        return sids


def send_briefing(title, body):
    """Send a formatted briefing message."""
    message = f"📋 {title}\n{'—' * 20}\n{body}"
    return send_sms(message)


def send_reminder(event_summary, time_str, location=None):
    """Send an event reminder."""
    loc = f"\n📍 {location}" if location else ""
    message = f"⏰ Reminder: {event_summary}\n🕐 {time_str}{loc}"
    return send_sms(message)


def send_confirmation(action, details):
    """Send a confirmation that an action was completed."""
    message = f"✅ Done: {action}\n{details}"
    return send_sms(message)


def send_alert(message_text):
    """Send an urgent alert."""
    message = f"🚨 {message_text}"
    return send_sms(message)


def _split_message(text, max_len):
    """Split a long message into chunks, preferring line breaks."""
    chunks = []
    while len(text) > max_len:
        # Find the last newline before max_len
        split_at = text.rfind("\n", 0, max_len)
        if split_at == -1:
            split_at = text.rfind(" ", 0, max_len)
        if split_at == -1:
            split_at = max_len
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip()
    if text:
        chunks.append(text)
    return chunks


def build_twiml_response(reply_text):
    """Build a TwiML response for an inbound SMS webhook."""
    resp = MessagingResponse()
    # Split long replies into multiple messages
    if len(reply_text) <= 1600:
        resp.message(reply_text)
    else:
        chunks = _split_message(reply_text, 1500)
        for chunk in chunks:
            resp.message(chunk)
    return str(resp)
