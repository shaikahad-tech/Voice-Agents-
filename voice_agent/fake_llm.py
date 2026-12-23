"""A local stand-in for the LLM with the same streaming API as Groq. It proves the plumbing, never answer quality.

VOICE_FAKE_DELAY_S sets how long it thinks. Tests control it by POSTing to /control: delay_s, token_s, fail_after (tokens), status, reply.
"""

import asyncio
import json
import os
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
control = {"delay_s": float(os.environ.get("VOICE_FAKE_DELAY_S", 0)), "token_s": 0.002, "fail_after": None, "status": 200, "reply": None,
           "tool_errors": 0}
seen: list[dict] = []  # requests, for tests; bounded
cached: set[str] = set()


def _tokens(text):
    return max(1, len(text) // 4)  # roughly right for English; real counts come only from the real API


@app.post("/control")
async def set_control(request: Request):
    control.update(await request.json())
    return control


@app.get("/seen")
async def get_seen():
    return seen


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    seen.append(body)
    del seen[:-500]
    now = dict(control)
    await asyncio.sleep(now["delay_s"])
    if control["tool_errors"]:  # Groq answers this now and then, although no tool was offered
        control["tool_errors"] -= 1
        return JSONResponse({"error": {"message": "Tool choice is none, but model called a tool"}}, 400)
    if now["status"] != 200:
        return JSONResponse({"error": {"message": "the fake LLM was told to fail"}}, now["status"])
    system = next((m["content"] for m in body["messages"] if m["role"] == "system"), "")
    heard = next((m["content"] for m in reversed(body["messages"]) if m["role"] == "user"), "")
    words = (now["reply"] or f"I heard you say, {str(heard).strip().rstrip('.?!')[:80]}. How else can I help you today?").split(" ")
    prompt = sum(_tokens(str(m["content"])) for m in body["messages"])
    hit = _tokens(system) if system in cached else 0
    cached.add(system)

    async def stream():
        base = {"id": "fake", "object": "chat.completion.chunk", "created": int(time.time()), "model": body["model"]}

        def event(delta, finish=None, **extra):
            return f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}], **extra})}\n\n"

        yield event({"role": "assistant", "content": ""})
        for i, word in enumerate(words):
            if now["fail_after"] is not None and i >= now["fail_after"]:
                raise ConnectionError("the fake LLM was told to break off")
            await asyncio.sleep(now["token_s"])
            yield event({"content": word if i == 0 else f" {word}"})
        yield event({}, "stop")
        out = _tokens(" ".join(words)) + 20
        usage = {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out,
                 "prompt_tokens_details": {"cached_tokens": min(hit, prompt)}, "completion_tokens_details": {"reasoning_tokens": 20}}
        yield f"data: {json.dumps({**base, 'choices': [], 'usage': usage})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
