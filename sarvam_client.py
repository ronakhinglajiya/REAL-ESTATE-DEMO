"""Sarvam AI clients for Gujarati STT (Saarika) and TTS (Bulbul).

Both endpoints are REST. Audio in/out is 16-bit PCM WAV mono. Twilio uses
mu-law 8 kHz on its Media Stream, so callers must convert before/after.
"""

from __future__ import annotations

import base64
import os
from io import BytesIO

import httpx


SARVAM_BASE = "https://api.sarvam.ai"
LANG = "gu-IN"


def _key() -> str:
    k = os.environ.get("SARVAM_API_KEY")
    if not k:
        raise RuntimeError("SARVAM_API_KEY not set")
    return k


async def stt(wav_bytes: bytes, client: httpx.AsyncClient) -> str:
    """Transcribe Gujarati speech. wav_bytes is a complete RIFF/WAV blob."""
    model = os.environ.get("SARVAM_STT_MODEL", "saaras:v3")
    files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
    data = {"model": model, "language_code": LANG}
    headers = {"api-subscription-key": _key()}
    r = await client.post(
        f"{SARVAM_BASE}/speech-to-text",
        headers=headers,
        data=data,
        files=files,
        timeout=30.0,
    )
    r.raise_for_status()
    j = r.json()
    return (j.get("transcript") or "").strip()


async def tts(text: str, client: httpx.AsyncClient) -> bytes:
    """Synthesize Gujarati speech. Returns a 16-bit PCM WAV blob (mono)."""
    model = os.environ.get("SARVAM_TTS_MODEL", "bulbul:v2")
    speaker = os.environ.get("SARVAM_TTS_SPEAKER", "anushka")
    headers = {
        "api-subscription-key": _key(),
        "Content-Type": "application/json",
    }
    payload = {
        "inputs": [text],
        "target_language_code": LANG,
        "speaker": speaker,
        "model": model,
        "speech_sample_rate": 8000,  # match Twilio
        "enable_preprocessing": True,
    }
    r = await client.post(
        f"{SARVAM_BASE}/text-to-speech",
        headers=headers,
        json=payload,
        timeout=30.0,
    )
    r.raise_for_status()
    j = r.json()
    audios = j.get("audios") or []
    if not audios:
        return b""
    wav_b64 = audios[0]
    return base64.b64decode(wav_b64)
