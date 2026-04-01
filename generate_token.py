"""
Run this locally ONCE to generate your Google Calendar token.json.
Then paste the contents into Railway's GOOGLE_TOKEN_JSON env var.

Usage:
1. Go to Google Cloud Console > APIs & Services > Credentials
2. Create an OAuth 2.0 Client ID (Desktop app)
3. Download the JSON and save it as 'credentials.json' in this folder
4. Run: python generate_token.py
5. It opens a browser — sign in with your Google account
6. Copy the contents of the generated token.json into Railway
"""

import os
import json
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
]


def main():
    creds = None

    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists("credentials.json"):
                print("ERROR: credentials.json not found.")
                print("Download it from Google Cloud Console > APIs & Credentials > OAuth 2.0 Client IDs")
                return

            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)

        with open("token.json", "w") as f:
            f.write(creds.to_json())

    print("\n✅ Token generated successfully!")
    print("\nCopy this entire block into Railway's GOOGLE_TOKEN_JSON variable:\n")
    with open("token.json", "r") as f:
        print(f.read())


if __name__ == "__main__":
    main()
