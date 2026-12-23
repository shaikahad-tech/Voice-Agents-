# Architecture

One Python process per server handles calls. Speech models run in separate worker processes on the same machine and are shared by every call and every business.

```text
Browser ──WebRTC──┐
WhatsApp ─WebRTC──┼─> call server (asyncio, one Pipecat pipeline per call) ──HTTPS──> LLM
Phone ──WebSocket─┘        │ queues of audio and text
                           ├─> STT worker (1 process, batches all calls)
                           └─> TTS workers (n processes, one reply each at a time)
```

## Why this shape

| Option | Verdict |
|---|---|
| **A. Call server plus speech worker processes on one machine** | **Chosen.** One thing to deploy. Models load once. A crashed worker restarts without dropping the call server |
| B. Speech as separate network services | Rejected for now: more to run, secure and monitor, and it only pays off with more than one server. The worker interface below is the seam to move to it |
| C. Pipecat's built-in Moonshine and Pocket services | Rejected: each call loads its own copy of the model (0.3 to 1.1 GB) and runs it inside the call server |

## Modules (package `voice_agent/`)

| Module | Owns | Knows nothing about |
|---|---|---|
| `config.py` | Settings from environment, business files, price table; validated once at startup | Pipecat |
| `speech/pool.py` | Worker processes, warm-up, restart, bounded queues | Calls, Pipecat, businesses |
| `speech/services.py` | Thin Pipecat STT and TTS services over the pool | Which model runs |
| `llm.py` | Picks the LLM service (Groq, or the local fake) from config | Businesses |
| `call.py` | One call: pipeline, opening line, limits, clean shutdown | HTTP, transports' details |
| `record.py` | Per-turn records, latency and rupee cost; written off the audio path | Pipecat's internals beyond its frames |
| `server.py` | HTTP routes, session tokens, rate limit, health, metrics page | Speech and LLM internals |

## Interfaces

```python
class SttStream(Protocol):                      # one per call
    def feed(self, pcm16k: bytes) -> None: ...  # never blocks; drops and counts when the queue is full
    async def so_far(self) -> str: ...          # the turn's text up to now, read at each pause, before Smart Turn decides; raises SpeechLost
    def next_turn(self) -> None: ...            # start a fresh turn; one recogniser stream per turn (decision 31)
    async def close(self) -> None: ...

class Speech(Protocol):                         # one per server
    def listen(self, call_id: str) -> SttStream: ...
    def speak(self, text: str) -> AsyncIterator[bytes]: ...  # 24 kHz PCM; closing the iterator cancels the work
    def healthy(self) -> bool: ...
```

Provider choice lives in config only. A paid provider implements the same Pipecat service base class and is off by default.

## Turn timing

End of speech → Silero VAD stop (200 ms) → Smart Turn v3 decides → STT flushes its last chunk → LLM first clause → TTS first audio. `record.py` stores each gap. The time a caller really waits is measured from outside by a test caller that plays audio over WebRTC and listens for the reply.

## State ownership

Business ID and verification state live in the call object, set by the server from the signed token or the number called. They are never in the LLM's messages or tool arguments.
