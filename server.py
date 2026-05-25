"""FastAPI server bridging Twilio Media Streams <-> Sarvam <-> gpt-4o-mini."""

from __future__ import annotations

import asyncio
import audioop
import base64
import io
import json
import os
import time
import wave
from pathlib import Path
from typing import Optional, Union

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from twilio.rest import Client as TwilioClient

import sarvam_client
from agent import Agent
from prompts import opening_line


load_dotenv()

PUBLIC_HOST = (
    os.environ.get("PUBLIC_HOST", "")
    .strip()
    .removeprefix("https://")
    .removeprefix("http://")
    .rstrip("/")
)
LEADS_PATH = Path(__file__).with_name("leads.json")
STATIC_DIR = Path(__file__).with_name("static")

# VAD tuning (μ-law 8 kHz, 20 ms frames)
FRAME_MS = 20
FRAME_BYTES_ULAW = 160              # 8000 Hz * 0.02s
SILENCE_RMS = 500                   # threshold on linear16 RMS
SILENCE_MS = 450                    # silence duration that ends an utterance
MIN_UTTERANCE_MS = 350              # ignore blips shorter than this
MAX_UTTERANCE_MS = 15000            # hard cap

# Twilio media stream needs a moment after `start` before it can play frames
# reliably — without this, the first chunk of the greeting gets eaten.
INITIAL_PLAYBACK_DELAY_S = 0.35

# Send audio in 200 ms batches (10 × 20 ms frames). Pacing per-20ms-frame on
# Windows is jittery (OS timer ~15 ms) and starves Twilio's playout buffer,
# causing choppy audio. Larger batches + a single sleep per batch are reliable.
TTS_BATCH_FRAMES = 10
TTS_BATCH_BYTES = TTS_BATCH_FRAMES * 160         # 1600 bytes ulaw
TTS_BATCH_INTERVAL_S = 0.18                       # slightly under 200 ms

# Pre-synthesized filler audio (μ-law 8 kHz, ready to push to Twilio) used to
# bridge the STT+LLM+TTS gap after a user utterance ends.
FILLER_TEXTS = ["હં, એક ક્ષણ.", "સારું, જોઈ લઉં.", "હા, એક સેકન્ડ."]
_FILLER_CACHE: list[bytes] = []
_GREETING_CACHE: Optional[bytes] = None


app = FastAPI(title="Real Estate Cold-Outreach Agent")
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# Live dashboard subscribers (the demo UI). Each conversation broadcasts STT,
# LLM, TTS and call lifecycle events to every connected dashboard WS.
_dashboard_ws: set[WebSocket] = set()


async def broadcast(event: dict) -> None:
    if not _dashboard_ws:
        return
    payload = json.dumps(event, ensure_ascii=False)
    dead = []
    for ws in _dashboard_ws:
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _dashboard_ws.discard(ws)


def _load_leads() -> list[dict]:
    if not LEADS_PATH.exists():
        return []
    return json.loads(LEADS_PATH.read_text(encoding="utf-8"))


def _wav_from_pcm(pcm16: bytes, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm16)
    return buf.getvalue()


def _pcm_from_wav(wav_bytes: bytes) -> tuple[bytes, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        sr = w.getframerate()
        nch = w.getnchannels()
        sw = w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if nch == 2:
        frames = audioop.tomono(frames, sw, 1, 1)
    if sw != 2:
        frames = audioop.lin2lin(frames, sw, 2)
    if sr != 8000:
        frames, _ = audioop.ratecv(frames, 2, 1, sr, 8000, None)
    return frames, 8000


def _twiml_stream() -> str:
    host = PUBLIC_HOST or "REPLACE_WITH_NGROK_HOST"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Connect>
    <Stream url="wss://{host}/stream" />
  </Connect>
</Response>"""


async def _tts_to_ulaw(text: str, client: httpx.AsyncClient) -> bytes:
    wav = await sarvam_client.tts(text, client)
    pcm, _ = _pcm_from_wav(wav)
    return audioop.lin2ulaw(pcm, 2)


@app.on_event("startup")
async def warmup() -> None:
    """Pre-synthesize the greeting + filler audio so they play instantly."""
    global _GREETING_CACHE
    async with httpx.AsyncClient() as c:
        try:
            _GREETING_CACHE = await _tts_to_ulaw(opening_line(), c)
            print(f"[warmup] greeting: {len(_GREETING_CACHE)} bytes ulaw")
        except Exception as e:
            print(f"[warmup] greeting failed: {e}")
        for text in FILLER_TEXTS:
            try:
                ulaw = await _tts_to_ulaw(text, c)
                _FILLER_CACHE.append(ulaw)
                print(f"[warmup] filler {text!r}: {len(ulaw)} bytes ulaw")
            except Exception as e:
                print(f"[warmup] filler {text!r} failed: {e}")


@app.get("/")
async def root() -> RedirectResponse:
    return RedirectResponse(url="/dashboard", status_code=302)


@app.get("/health", response_class=PlainTextResponse)
async def health() -> str:
    g = "ok" if _GREETING_CACHE else "missing"
    return f"ok (greeting: {g}, fillers: {len(_FILLER_CACHE)})"


@app.get("/dashboard")
async def dashboard() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "dashboard.html"))


@app.get("/api/leads")
async def api_leads() -> JSONResponse:
    return JSONResponse(_load_leads())


@app.post("/api/call")
async def api_call(req: Request) -> JSONResponse:
    body = await req.json()
    to = (body.get("to") or "").strip()
    if not to.startswith("+") or len(to) < 8:
        raise HTTPException(status_code=400, detail="to must be E.164, e.g. +91XXXXXXXXXX")
    if not PUBLIC_HOST:
        raise HTTPException(status_code=500, detail="PUBLIC_HOST not set in .env")
    try:
        sid = os.environ["TWILIO_ACCOUNT_SID"]
        tok = os.environ["TWILIO_AUTH_TOKEN"]
        from_num = os.environ["TWILIO_FROM_NUMBER"]
    except KeyError as e:
        raise HTTPException(status_code=500, detail=f"missing env: {e.args[0]}")
    client = TwilioClient(sid, tok)
    voice_url = f"https://{PUBLIC_HOST}/voice/outbound"
    call = client.calls.create(to=to, from_=from_num, url=voice_url, method="POST")
    await broadcast({"type": "system", "text": f"Dialing {to} (sid {call.sid})"})
    return JSONResponse({"sid": call.sid, "status": call.status, "to": to})


@app.websocket("/ws/events")
async def ws_events(ws: WebSocket) -> None:
    await ws.accept()
    _dashboard_ws.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        _dashboard_ws.discard(ws)


@app.post("/voice/inbound", response_class=PlainTextResponse)
async def voice_inbound(request: Request) -> str:
    return _twiml_stream()


@app.post("/voice/outbound", response_class=PlainTextResponse)
async def voice_outbound(request: Request) -> str:
    return _twiml_stream()


@app.websocket("/stream")
async def stream(ws: WebSocket) -> None:
    await ws.accept()
    print("[ws] client connected")

    leads = _load_leads()
    stream_sid: Optional[str] = None
    agent: Optional[Agent] = None
    started_at: float = 0.0

    # State
    speaking = False
    utter_ulaw = bytearray()
    silence_ms = 0
    voiced_ms = 0
    http = httpx.AsyncClient()
    filler_idx = 0

    # Queue items: ("text", str) to synthesize-then-play, or ("ulaw", bytes)
    # to play pre-encoded audio immediately.
    speak_queue: asyncio.Queue[tuple[str, Union[str, bytes]]] = asyncio.Queue()

    async def _send_ulaw(ulaw: bytes) -> None:
        """Stream pre-encoded μ-law bytes to Twilio in 200 ms batches.

        One send per 200 ms keeps Twilio's playout buffer steady and avoids
        the OS-timer jitter that made per-20 ms-frame pacing choppy on Windows.
        """
        nonlocal speaking
        if not ulaw or stream_sid is None:
            return
        speaking = True
        try:
            for i in range(0, len(ulaw), TTS_BATCH_BYTES):
                batch = ulaw[i : i + TTS_BATCH_BYTES]
                payload = base64.b64encode(batch).decode("ascii")
                await ws.send_text(
                    json.dumps(
                        {
                            "event": "media",
                            "streamSid": stream_sid,
                            "media": {"payload": payload},
                        }
                    )
                )
                await asyncio.sleep(TTS_BATCH_INTERVAL_S)
            await ws.send_text(
                json.dumps(
                    {
                        "event": "mark",
                        "streamSid": stream_sid,
                        "mark": {"name": f"m-{int(time.time()*1000)}"},
                    }
                )
            )
        except Exception as e:
            print(f"[tts] send error: {e}")
        finally:
            speaking = False
            utter_ulaw.clear()

    async def _synth_and_send(text: str) -> None:
        nonlocal speaking
        if not text.strip() or stream_sid is None:
            return
        try:
            t0 = time.time()
            wav = await sarvam_client.tts(text, http)
            if not wav:
                return
            pcm, _ = _pcm_from_wav(wav)
            ulaw = audioop.lin2ulaw(pcm, 2)
            dt = time.time() - t0
            print(f"[tts] synth {len(text)} chars -> {len(ulaw)} bytes  in {dt:.2f}s")
            await broadcast({"type": "tts", "ms": int(dt * 1000)})
            await _send_ulaw(ulaw)
        except Exception as e:
            print(f"[tts] error: {e}")

    async def speaker_loop() -> None:
        # The very first item is the greeting — delay slightly so Twilio's
        # media stream is fully initialized before we send frames.
        first = True
        while True:
            kind, payload = await speak_queue.get()
            try:
                if kind == "__STOP__":
                    return
                if first:
                    first = False
                    wait = INITIAL_PLAYBACK_DELAY_S - (time.time() - started_at)
                    if wait > 0:
                        await asyncio.sleep(wait)
                if kind == "ulaw" and isinstance(payload, (bytes, bytearray)):
                    await _send_ulaw(bytes(payload))
                elif kind == "text" and isinstance(payload, str):
                    await _synth_and_send(payload)
            finally:
                speak_queue.task_done()

    speaker_task = asyncio.create_task(speaker_loop())

    async def handle_user_utterance(ulaw_bytes: bytes) -> None:
        nonlocal agent, filler_idx
        if agent is None:
            return
        t0 = time.time()
        try:
            # Fire filler immediately to bridge STT+LLM+TTS latency
            if _FILLER_CACHE:
                filler = _FILLER_CACHE[filler_idx % len(_FILLER_CACHE)]
                filler_idx += 1
                await speak_queue.put(("ulaw", filler))

            pcm = audioop.ulaw2lin(bytes(ulaw_bytes), 2)
            pcm16k, _ = audioop.ratecv(pcm, 2, 1, 8000, 16000, None)
            wav = _wav_from_pcm(pcm16k, sample_rate=16000)

            t_stt = time.time()
            transcript = await sarvam_client.stt(wav, http)
            stt_ms = int((time.time() - t_stt) * 1000)
            print(f"[stt] {stt_ms}ms >>> {transcript!r}")
            if not transcript:
                return
            await broadcast({"type": "user", "text": transcript})

            t_llm = time.time()
            reply = await agent.respond(transcript)
            llm_ms = int((time.time() - t_llm) * 1000)
            turn_ms = int((time.time() - t0) * 1000)
            print(f"[llm] {llm_ms}ms <<< {reply!r}")
            if reply:
                await speak_queue.put(("text", reply))
            print(f"[turn] total {turn_ms}ms")
            await broadcast({
                "type": "agent", "text": reply,
                "stt_ms": stt_ms, "llm_ms": llm_ms, "turn_ms": turn_ms,
            })
            if agent.ended:
                # Wait for the queued reply to finish playing before closing,
                # otherwise the last sentence gets cut off and we hit
                # "WebSocket not connected" errors during send.
                await speak_queue.join()
                await asyncio.sleep(0.4)
                try:
                    await ws.close()
                except Exception:
                    pass
        except Exception as e:
            print(f"[turn] error: {e}")

    try:
        while True:
            msg = await ws.receive_text()
            data = json.loads(msg)
            ev = data.get("event")

            if ev == "connected":
                print("[ws] connected event")
                continue

            if ev == "start":
                start = data.get("start", {})
                stream_sid = start.get("streamSid")
                if not leads:
                    print("[ws] no leads loaded — closing")
                    await ws.close()
                    return
                agent = Agent(leads=leads)
                started_at = time.time()
                print(f"[ws] start sid={stream_sid}  catalog_size={len(leads)}")
                await broadcast({"type": "call_start", "sid": stream_sid})
                opener = opening_line()
                agent.seed_assistant(opener)
                await broadcast({"type": "agent", "text": opener})
                if _GREETING_CACHE:
                    await speak_queue.put(("ulaw", _GREETING_CACHE))
                else:
                    await speak_queue.put(("text", opener))
                continue

            if ev == "media":
                if speaking:
                    continue
                payload = data.get("media", {}).get("payload")
                if not payload:
                    continue
                chunk = base64.b64decode(payload)
                pcm = audioop.ulaw2lin(chunk, 2)
                rms = audioop.rms(pcm, 2)
                if rms >= SILENCE_RMS:
                    utter_ulaw.extend(chunk)
                    voiced_ms += FRAME_MS
                    silence_ms = 0
                else:
                    if utter_ulaw:
                        utter_ulaw.extend(chunk)
                        silence_ms += FRAME_MS

                if voiced_ms >= MIN_UTTERANCE_MS and silence_ms >= SILENCE_MS:
                    finished = bytes(utter_ulaw)
                    utter_ulaw.clear()
                    voiced_ms = 0
                    silence_ms = 0
                    asyncio.create_task(handle_user_utterance(finished))
                    continue

                if voiced_ms + silence_ms >= MAX_UTTERANCE_MS and utter_ulaw:
                    finished = bytes(utter_ulaw)
                    utter_ulaw.clear()
                    voiced_ms = 0
                    silence_ms = 0
                    asyncio.create_task(handle_user_utterance(finished))
                continue

            if ev == "mark":
                continue

            if ev == "stop":
                print("[ws] stop event")
                break

    except WebSocketDisconnect:
        print("[ws] disconnected")
    except Exception as e:
        print(f"[ws] error: {e}")
    finally:
        await speak_queue.put(("__STOP__", ""))
        try:
            await asyncio.wait_for(speaker_task, timeout=1.0)
        except Exception:
            speaker_task.cancel()
        await http.aclose()
        await broadcast({"type": "call_end"})
        print("[ws] cleaned up")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5050")),
        reload=False,
    )
