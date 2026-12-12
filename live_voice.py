"""Stand-alone GPT-Live WebSocket transport, using the reviewed native audio key.
See https://developers.openai.com/api/docs/guides/voice-websockets.
"""
import asyncio
import base64
import json

from realtime_voice import RATE, RealtimeSession, RealtimeVoiceError, websocket_connection

LIVE_MODEL = "gpt-live-1.1"
LIVE_VOICES = ("marin", "gleam", "halo", "nira", "ripple", "meridian", "willow")


def live_connection(token, owner):
    return websocket_connection(token, owner, live=True)


class LiveVoiceSession(RealtimeSession):
    """No delegated backend, automatic retries, app grants or transcript storage."""
    audio_append_event = "session.input_audio.append"

    def __init__(self, token, owner, audio, *, voice="marin", minutes=15, connector=live_connection, **context):
        if voice not in LIVE_VOICES:
            raise RealtimeVoiceError("Select a supported Live voice.")
        super().__init__(token, owner, audio, minutes=minutes, connector=connector, **context)
        self.voice = voice
        self.finalized = False
        self.configuration = {"type": "session.start", "session": {
            "model": LIVE_MODEL, "store": False, "delegation": {"type": "client"},
            "instructions": self.configuration["session"]["instructions"] +
                "Respond directly. There is no delegation backend. Never delegate work.",
            "audio": {"format": {"type": "audio/pcm", "rate": RATE}, "output": {"voice": voice}}}}

    def status(self):
        state = super().status()
        state.update(model=LIVE_MODEL, engine="live", finalized=self.finalized)
        return state

    async def _handshake(self, socket):
        await socket.send(json.dumps(self.configuration))
        ack = await self._receive(socket)
        try:
            session = ack["session"]
            model = session["model"]
            valid = (ack["type"] == "session.started" and isinstance(model, str)
                     and (model == LIVE_MODEL or model.startswith(LIVE_MODEL+"-"))
                     and session.get("store") is False
                     and session["audio"]["format"] == self.configuration["session"]["audio"]["format"]
                     and session["audio"]["output"]["voice"] == self.voice
                     and (session.get("delegation") is None or session["delegation"]["type"] == "client"))
        except (KeyError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise RealtimeVoiceError("GPT-Live did not confirm the reviewed audio configuration. Microphone stayed closed.")

    def mute(self, muted):
        with self.lock:
            if type(muted) is not bool or self._stopped or not self._ready:
                raise RealtimeVoiceError("Wait for GPT-Live to connect before changing microphone state.")
            self._muted = muted
            self._epoch += 1
            self._schedule((None, {"type":"session.input_audio." + ("mute" if muted else "unmute")}))
        return True

    async def _read_events(self, socket):
        while not self._stopped and not self.finalized:
            await self.handle_event(await self._receive(socket), socket)

    async def handle_event(self, event, socket):
        if self._stopped:
            return
        kind = event["type"]
        if kind == "session.output_audio.delta":
            delta = event.get("delta")
            try:
                if not isinstance(delta, str) or not 0 < len(delta) <= 262144:
                    raise ValueError()
                pcm = base64.b64decode(delta, validate=True)
                if not pcm or len(pcm) % 2:
                    raise ValueError()
            except (ValueError, TypeError):
                raise RealtimeVoiceError("GPT-Live returned invalid PCM audio.") from None
            await asyncio.to_thread(self.audio.play, pcm, "live")
        elif kind == "session.output_transcript.delta":
            if isinstance(event.get("delta"), str):
                self._caption = (self._caption + event["delta"])[-1200:]
        elif kind == "session.closed":
            self.finalized = True
        elif kind == "error" or kind.startswith(("delegation.", "response.", "session.delegation.")):
            raise RealtimeVoiceError("GPT-Live could not continue this audio-only session. No work was delegated or retried.")

    async def _finish_stream(self, socket):
        # The native microphone and all senders are stopped before finalization.
        if self.finalized:
            return
        try:
            async with asyncio.timeout(5):
                await socket.send(json.dumps({"type":"session.close"}))
                while (await self._receive(socket))["type"] != "session.closed":
                    pass
                self.finalized = True
        except Exception:
            self._error = self._error or "GPT-Live closed without final usage confirmation."
