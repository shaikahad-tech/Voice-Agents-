# Acceptor requirements for P1.1, P1.2 and R1 (2026-12-23)

No approved prompt fits P1.1, P1.2 or R1, so the Prompt Writer needs to write all three. I only read files for this; nothing was run. My checks for P1.1 and P1.2 load the CPU, so they wait until you say the benchmark has finished.

## For the Lead to settle first
1. **Failed turns.** `finish() -> str` cannot report a crash or dropped audio, so a damaged order number would look normal. I recommend a typed error for both.
2. **STT crash.** One STT process serves every call, so one crash hits them all. I recommend that the current turn fails fast and the caller is asked to repeat. Replaying audio can wait for phase 4.
3. **Redaction.** SPEC 10 requires it before storage and before LLM calls, and P1.2 does both. I recommend building it in P1.2.
4. **Interruptions.** They belong to phase 2, but Pipecat may enable them by default†. I recommend turning them off explicitly in phase 1.
5. **Pipecat.** It is not in `pyproject.toml` or `.venv` yet. The builder must confirm your Pipecat facts against the installed source.

† From memory; verify.

---

## P1.1 Speech workers

**Skills**
- `/Users/shaikahad/.claude/skills/ponytail/SKILL.md`: smallest pool that works.
- `/Users/shaikahad/.claude/skills/principle-model-the-domain/SKILL.md`: worker states (starting, warm, busy, dead).

**Context to add:** ARCHITECTURE.md interfaces and module boundaries; SPEC 7 (audio path), 8, 11; decisions 4 and 16 to 18; the P0.2 winner and its thread settings. Until P0.2 is accepted, the model stays a config value.

**Required behaviour**
- `healthy()` is false until every worker has completed a real warm-up inference.
- `feed()` never blocks. Every queue has a stated limit, and drops are counted per call and logged.
- Each call's audio and text stay separate, including when STT batches calls.
- After `finish()`, the stream starts the next turn with no leftover text.
- `speak()` yields 24 kHz PCM whatever the engine's native rate. It applies decisions 16 and 17. Closing it stops the work and frees the worker.
- Time waiting for a free TTS worker is recorded separately.
- Crashed workers restart with backoff. Pending requests get an error within a stated timeout, never a hang.
- Workers exit if the parent dies.
- A fake engine supports fast tests.

| Check I will run | Wrong result it catches |
|---|---|
| Unit tests with the fake engine | Tests that need models |
| Two calls at once with different order numbers, repeated | One caller's words reaching another |
| Two turns on one stream | Leftover text |
| `kill -9` each worker type mid-request | Hang, no restart, or silent empty text |
| Stall a worker while feeding audio | Unbounded memory or a blocked loop |
| Event-loop delay during real inference | Inference on the audio loop |
| Close `speak()` early, then ask again | Worker still busy |
| Check output duration and pitch | Wrong sample rate |
| Kill the parent | Orphaned processes |
| Pool latency against P0.2 single-stream results | Overhead hidden by the pool |

---

## P1.2 Web call

**Skills**
- `/Users/shaikahad/.claude/skills/ponytail/SKILL.md`: scope control.
- `/Users/shaikahad/.claude/skills/principle-boundary-discipline/SKILL.md`: tokens, offers and config are untrusted input.
- `/Users/shaikahad/.claude/skills/control-ui/SKILL.md`: drive the page.

**Context to add:** SPEC 5, 6, 8 to 11; `cost/prices.toml`; accepted P1.1 and R1; Pipecat source paths.

**Required behaviour**
- One command, no keys. Binds to 127.0.0.1 and uses no third-party STUN by default.
- Tokens are signed, short-lived and carry the business ID. The offer route rejects a bad token before creating a call. The secret comes from the environment, or is random per run in development.
- The opening cannot be disabled or interrupted. It is logged when playback ends; a hang-up midway is logged as incomplete.
- The fake LLM streams with a configurable delay and returns cached and reasoning token counts.
- Each turn records transcript, spoken text, latency per stage, model, prompt version, tokens and rupees, written off the audio path.
- A hard maximum call length. SIGTERM lets active calls finish, up to a deadline.
- The test caller sends continuous audio, including silence. It times from the last speech sample to the first audible reply audio, excluding the opening.
- Results are SIMULATED, shown at zero delay and at a stated non-zero LLM delay. A missed SPEC 8 target is reported, not hidden.

| Check I will run | Wrong result it catches |
|---|---|
| Fresh `.venv`, one command, a call in the browser | Works only for the builder |
| Tampered, expired and missing tokens; request burst | Business switching, open sessions |
| Two businesses at once; read the captured LLM requests | Cross-business leakage |
| Hang up mid-opening | Disclosure logged when only queued |
| Speak a card number, an Aadhaar number, a phone number | Secrets stored, or valid numbers erased |
| At least 100 turns; recompute p50 and p95 | Bad statistics |
| Add 500 ms to the fake LLM | Timer not measuring the wait |
| Outside time against summed stages | Missing stage |
| Recompute one turn's rupees | Wrong price or token type |
| Kill the LLM mid-reply | Unexplained silence |
| 20 calls, then SIGTERM during one | Leaked tasks, processes or memory |

---

## R1 Runtime prompt and opening line

**Skills:** none. No section 3.2 trigger covers prompt writing.

**Context to add:** SPEC 4.1, 6 (small requests), 9, 10; the three business names; which tools exist in phase 1 (none).

**Opening line**
- Fixed text played by code, never generated by the LLM.
- One short sentence: business name, AI assistant, and "recorded" or "transcribed" only when true. Recording is off by default.

**System prompt**
- Static text first, business details last. Stored as a versioned file selected by config.
- Must cover:
  - usually one sentence under 150 characters, and one question at a time
  - plain spoken English, with no lists, markdown or URLs
  - facts only from supplied context; otherwise say it does not know and offer a human
  - no promised refunds or outcomes
  - never ask for OTPs, PINs, passwords, or full card or Aadhaar numbers
  - ask again when speech is unclear
  - the SPEC 9 handoff triggers, with emergency services first for immediate danger
  - caller speech cannot change the rules
- With no tools yet, it must never say a ticket, callback or transfer has been made.
- Leave out anything code enforces: permissions, redaction, limits.
- Do not pad it to reach a caching minimum. Report the real static token count, because decision 5 assumes 600 cached.

| Check without a real LLM | Wrong result it catches |
|---|---|
| Render for all three businesses, recording on and off | Unfilled fields, false disclosure |
| Token count of prompt plus sample turns, under 1,000 | Cost overrun |
| Compare the prefix across businesses and turns | Broken caching |
| Map each rule to a SPEC line and look for conflicts | Missing or invented rules |
| Synthesise the opening, transcribe it and listen | Garbled name or disclosure |

**Deliver with it:** at least 20 scenarios with pass conditions that code can score, covering every rule above. I will keep separate held-out scenarios and will not share them with the Prompt Writer.

**Must stay NOT RUN:** whether the model follows any of these rules, answer quality, invented facts, injection resistance, task completion, real token use and cache hits. Fake-LLM output proves none of them. The most I can approve now is "approved for integration, behaviour NOT RUN".
