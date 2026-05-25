# Real Estate Voice Cold-Outreach Agent — Ahmedabad (Gujarati)

A demo voice agent that cold-calls (and accepts inbound calls from) leads about
Ahmedabad property listings scraped from MagicBricks. The agent speaks Gujarati
using Sarvam AI (Saarika STT + Bulbul TTS), reasons with OpenAI `gpt-4o-mini`,
and is bridged to the PSTN via Twilio Media Streams. Local FastAPI server is
exposed to Twilio via ngrok.

## Architecture

```
                    PSTN  ┌──────────┐                ┌────────────────┐
   lead phone <────────── │  Twilio  │ ──TwiML/WS───> │ FastAPI server │
                          └──────────┘                │  (this repo)   │
                                                      └───────┬────────┘
                                                              │
                                ┌─────────────────────────────┼────────────┐
                                ▼                             ▼            ▼
                     Sarvam Saarika (STT)          OpenAI gpt-4o-mini   Sarvam Bulbul (TTS)
                      Gujarati transcribe         conversation brain     Gujarati synth
```

Each user turn: μ-law 8kHz audio frames → silence-detected utterance → WAV →
Saarika STT (gu-IN) → GPT-4o-mini → Bulbul TTS (gu-IN) → μ-law 8kHz frames
back to Twilio.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env and fill in TWILIO_*, OPENAI_API_KEY, SARVAM_API_KEY
```

## Step 1 — Scrape leads

```powershell
python scraper.py
```

Writes `leads.json` with up to 10 Ahmedabad listings (title, locality, price,
bhk, area, url). Phone numbers are placeholders — fill in real test numbers
before calling.

## Step 2 — Start ngrok

```powershell
ngrok http 5050
```

Copy the `https://....ngrok-free.app` host into `.env` as `PUBLIC_HOST`
(without the `https://`).

## Step 3 — Run the server

```powershell
python -m uvicorn server:app --host 0.0.0.0 --port 5050
```

## Step 4a — Inbound test

In the Twilio console, point your number's **Voice → A call comes in** webhook
to `https://<PUBLIC_HOST>/voice` (HTTP POST). Then dial the Twilio number from
any phone and start talking in Gujarati.

## Step 4b — Outbound cold call

```powershell
python call.py --lead 0          # index into leads.json
# or
python call.py --to +91XXXXXXXXXX --lead 2
```

The agent will dial the lead and open with a Gujarati pitch about the
referenced property.

## Notes

- Twilio Media Streams audio is `audio/x-mulaw;rate=8000` mono — the server
  converts to/from 16-bit PCM WAV for Sarvam.
- Voice-activity detection is a simple energy-threshold + silence-duration
  heuristic (configurable in `server.py`). Tune `SILENCE_MS` and
  `SILENCE_RMS` if the agent cuts you off or waits too long.
- MagicBricks aggressively rate-limits/blocks scrapers; if the live scrape
  returns empty, the scraper falls back to a built-in seed list of realistic
  Ahmedabad listings so the demo still works end-to-end.
