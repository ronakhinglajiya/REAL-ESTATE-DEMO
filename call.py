"""CLI to place an outbound cold call via Twilio.

  python call.py +91XXXXXXXXXX
  python call.py +91XXXXXXXXXX --from +1...   # override caller-id

The agent qualifies the lead via a short Gujarati questionnaire and recommends
the best-fit property from leads.json — no lead index needed.
"""

from __future__ import annotations

import argparse
import os
import sys

from dotenv import load_dotenv
from twilio.rest import Client


def main() -> int:
    load_dotenv()
    p = argparse.ArgumentParser()
    p.add_argument("to", help="Destination number in E.164 format, e.g. +91XXXXXXXXXX")
    p.add_argument("--from", dest="from_", default=None, help="Override caller-id")
    args = p.parse_args()

    host = os.environ.get("PUBLIC_HOST", "").strip().rstrip("/")
    if not host:
        print("PUBLIC_HOST not set in .env (your ngrok host)", file=sys.stderr)
        return 2

    sid = os.environ["TWILIO_ACCOUNT_SID"]
    tok = os.environ["TWILIO_AUTH_TOKEN"]
    from_num = args.from_ or os.environ["TWILIO_FROM_NUMBER"]

    client = Client(sid, tok)
    voice_url = f"https://{host}/voice/outbound"
    print(f"[call] dialing {args.to} from {from_num}  voiceUrl={voice_url}")
    call = client.calls.create(
        to=args.to,
        from_=from_num,
        url=voice_url,
        method="POST",
    )
    print(f"[call] sid={call.sid}  status={call.status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
