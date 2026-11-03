"""Hosted-only optional speech API. No local STT/TTS engine or audio disk writes."""
from __future__ import annotations

import io
import wave
from collections.abc import Callable
from typing import Any, Protocol

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from services.api.dependencies import ApiContainer

MAX_AUDIO_BYTES = 1_000_000


class SpeechProvider(Protocol):
    async def transcribe(self, audio: bytes) -> str: ...


class VoiceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str = Field(min_length=1, max_length=120)


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1,max_length=4000)
    voice: str | None = Field(default=None,max_length=120)


def _unconfigured() -> JSONResponse:
    return JSONResponse(
        {"error":{"code":"speech_not_configured","message":
                  "Connect an approved hosted speech provider first."}},
        status_code=409,
    )


def _validate_wav(blob:bytes)->None:
    try:
        with wave.open(io.BytesIO(blob),"rb") as audio:
            if audio.getnchannels()!=1 or audio.getsampwidth()!=2 or audio.getframerate()!=16000:
                raise ValueError("invalid_audio_format")
            if not 0.2 <= audio.getnframes()/16000 <= 30:
                raise ValueError("invalid_audio_duration")
            if len(audio.readframes(audio.getnframes())) != audio.getnframes()*2:
                raise ValueError("invalid_audio_data")
    except (wave.Error,EOFError) as exc:
        raise ValueError("invalid_wav") from exc


def register_speech_routes(app:FastAPI,authorized:Callable[...,Any])->None:
    # Dict success and JSONResponse errors share this route; FastAPI must not
    # synthesize a Pydantic model from their union at application registration.
    @app.post("/voice/transcribe", response_model=None)
    async def transcribe(
        request:Request,active:ApiContainer=Depends(authorized),
    )->dict[str,str] | JSONResponse:
        if request.headers.get("content-type","").split(";")[0].strip().lower() != "audio/wav":
            raise HTTPException(415,"audio_wav_required")
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>MAX_AUDIO_BYTES:
                raise HTTPException(413,"audio_too_large")
        try:
            _validate_wav(bytes(data))
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        provider:SpeechProvider | None=getattr(app.state,"assistant_speech_provider",None)
        if provider is None:
            # The already-reviewed Cloudflare hosted STT adapter is opt-in;
            # do not load local Whisper/Piper even when legacy voice.enabled.
            try:
                from services.april_runtime.cloudflare_backend import CloudflareClient

                provider=CloudflareClient.configured()
            except Exception:
                return _unconfigured()
        try:
            text=await provider.transcribe(bytes(data))
        except Exception:
            return JSONResponse(
                {"error":{"code":"speech_unavailable","message":"Hosted STT failed."}},
                status_code=503,
            )
        return {"text":text,"provider":"cloudflare"}

    @app.post("/voice/speak")
    async def speak(
        payload:SpeakRequest,active:ApiContainer=Depends(authorized),
    )->Response:
        del payload,active
        return _unconfigured()

    @app.get("/voice/voices")
    async def voices(active:ApiContainer=Depends(authorized))->dict[str,Any]:
        del active
        return {"voices":[],"selected":None}

    @app.put("/voice/settings")
    async def voice_settings(
        payload:VoiceChoice,active:ApiContainer=Depends(authorized),
    )->Response:
        del payload,active
        return _unconfigured()
