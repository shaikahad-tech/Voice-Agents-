"""Chooses the LLM. The local fake uses the same service class as Groq, so tests cover the real path."""

import socket
import subprocess
import sys
import time
import urllib.request

from pipecat.services.groq.llm import GroqLLMService

from voice_agent.config import Settings

MAX_OUTPUT_TOKENS = 300  # a safety stop, well above the 110 that decision 5 plans for: reasoning plus one short sentence


def make_llm(settings: Settings, system: str) -> GroqLLMService:
    url = {"base_url": settings.llm_url} if settings.llm_url else {}
    llm = GroqLLMService(
        api_key=settings.llm_key or "fake", **url,
        settings=GroqLLMService.Settings(model=settings.llm_model, reasoning_effort=settings.llm_reasoning, max_completion_tokens=MAX_OUTPUT_TOKENS,
                                         system_instruction=system))
    # The client retries twice by default, with growing delays. One quick retry leaves time to tell the caller.
    llm._client = llm._client.with_options(max_retries=1)
    return llm


class FakeLlm:
    """The stand-in as a child process. It exits when this process does, because its stdin closes."""

    def __init__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        code = ("import os,sys,threading,uvicorn;"
                "threading.Thread(target=lambda:(sys.stdin.read(),os._exit(0)),daemon=True).start();"
                f"uvicorn.run('voice_agent.fake_llm:app',host='127.0.0.1',port={port},log_level='error')")
        self.root = f"http://127.0.0.1:{port}"
        self._proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{self.root}/seen", timeout=1).read()
                return
            except OSError:
                time.sleep(0.1)
        self.close()
        raise RuntimeError("the fake LLM did not start")

    @property
    def url(self):
        return f"{self.root}/v1"

    def close(self):
        self._proc.kill()
        self._proc.wait()
