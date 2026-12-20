"""One deliberate, text-only request to the owner's loopback model service."""

import asyncio
import json
import re

import httpx

from chat import ChatError

ENDPOINT = "http://127.0.0.1:11434/api/chat"
MODEL = "april-local"
MAX_BYTES = 512 * 1024


async def ask(text, *, transport=None):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 8000:
        raise ChatError("Enter a question of up to 8,000 characters.")
    request = {"model": MODEL, "stream": False,
               "messages": [{"role": "user", "content": text.strip()}],
               "options": {"num_predict": 1024}}

    async def read():
        async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                     timeout=httpx.Timeout(60, connect=3)) as client:
            async with client.stream("POST", ENDPOINT, json=request, headers={"Accept-Encoding": "identity"}) as r:
                if r.status_code != 200:
                    raise ChatError("AI PC unavailable. Check the local tunnel and the april-local model.")
                if (r.headers.get("content-type", "").split(";")[0].lower() != "application/json"
                        or r.headers.get("content-encoding", "identity") != "identity"):
                    raise ChatError("Unexpected AI PC response format.")
                raw = bytearray()
                async for chunk in r.aiter_bytes():
                    if len(raw) + len(chunk) > MAX_BYTES:
                        raise ChatError("The AI PC response exceeded its size limit.")
                    raw.extend(chunk)
                return json.loads(raw)

    try:
        reply = await asyncio.wait_for(read(), timeout=65)
    except (TimeoutError, httpx.HTTPError, ValueError, RecursionError):
        raise ChatError("Could not read the AI PC response. Check your local model and tunnel.") from None
    message = reply.get("message") if isinstance(reply, dict) else None
    if (not isinstance(message, dict) or message.get("role") != "assistant" or message.get("tool_calls")
            or reply.get("done") is not True or reply.get("error")
            or reply.get("model") not in (MODEL, MODEL + ":latest")
            or reply.get("done_reason") not in (None, "stop", "length")):
        raise ChatError("Expected a finished text response from april-local.")
    result = message.get("content")
    if (not isinstance(result, str) or not 1 <= len(result.strip()) <= 32000
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", result)):
        raise ChatError("The AI PC returned invalid text.")
    return {"text": result.strip(), "truncated": reply.get("done_reason") == "length"}
