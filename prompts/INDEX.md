# Prompt index

| Prompt | Kind | Purpose | Version | Status | Latest result |
|---|---|---|---|---|---|
| [build/p0.2-speech-benchmark.v1.md](build/p0.2-speech-benchmark.v1.md) | build | Choose speech models and measure calls per server | v1 | APPROVED 2026-12-23 | Full run in progress |
| [build/p0.3-cost-model.v1.md](build/p0.3-cost-model.v1.md) | build | Cost per minute by channel and volume, with verdicts | v1 | APPROVED 2026-12-23 | Built, awaiting P0.2 |
| [build/p1.1-speech-workers.v1.md](build/p1.1-speech-workers.v1.md) | build | Shared speech worker processes | v1 | APPROVED 2026-12-23 | Built, awaiting review |
| [build/p1.2-web-call.v1.md](build/p1.2-web-call.v1.md) | build | Full web call with latency and cost records | v1 | APPROVED 2026-12-23 | Built, awaiting review |
| [runtime/system.v1.md](runtime/system.v1.md) | runtime | Live system prompt | v1 | Approved for integration 2026-12-23 | Behaviour NOT RUN (needs a real LLM) |
| [runtime/opening.v1.toml](runtime/opening.v1.toml) | runtime | Opening line, disclosure and fixed lines | v1 | Approved for integration 2026-12-23 | NOT RUN |
| [runtime/scenarios.v1.toml](runtime/scenarios.v1.toml) | test | 31 scored scenarios for the system prompt | v1 | Approved for integration 2026-12-23 | Pattern self-check only |
| [build/p1.3-spoken-numbers.v1.md](build/p1.3-spoken-numbers.v1.md) | build | Read-back, digit retry and keypad for order and phone numbers | v1 | APPROVED 2026-12-23 | Built, awaiting verdict |
| [runtime/opening.v2.toml](runtime/opening.v2.toml) | runtime | v1 plus the number and keypad lines | v2 | Approved for integration 2026-12-23 | Audio NOT RUN |
| [runtime/opening.v3.toml](runtime/opening.v3.toml) | runtime | v2 plus "One moment." and a clearer wrong-length line; the default | v3 | Approved for integration 2026-12-23 | Audio NOT RUN |
| [build/p2.1-smooth-conversation.v1.md](build/p2.1-smooth-conversation.v1.md) | build | Turn-taking, interruptions, silence, cached audio | v1 | Draft, awaiting approval | Not started: waits for phase 1 acceptance |
| [runtime/opening.v4.toml](runtime/opening.v4.toml) | runtime | v3 plus silence and "hold on" lines, for phase 2 | v4 | Draft, awaiting approval | Not in use |
