# How experts build production voice agents, and where we stand

Research done 2026-12-31 by five parallel research agents: frameworks, turn-taking and latency, the Indian speech and phone stack, conversation design, and testing and production. Every claim below comes from a page the agents read that day. Figures a vendor reports about its own product are marked **[vendor]**, and secondary sources are marked **(2nd)**. Prices exclude GST and are converted at ₹93 = $1. Where two agents found different figures, both are given.

---

## 0. The verdict in one page

**What we built.** Our call flow runs as a code state machine: 207 hand-written regular expressions (76 in `desk.py`) pick from 269 lines of fixed speech. The LLM is only a fallback. It has no tools, and its prompt (`system.v5`) forbids it from saving, booking or checking anything. It runs on Groq's free tier, about 100 requests a day. Speech-to-text is a model trained on American English only, and text-to-speech has no Indian voice.

**What every serious framework does instead.** Pipecat Flows, LiveKit Agents, Vapi Squads, Retell, ElevenLabs workflows and Bland Pathways all follow one pattern:

> **The LLM writes every spoken word and pulls the details out of free speech. It acts only through tools. Code validates the tool arguments, commits the action, and enforces the hard rules. A small state machine decides which prompt and which tools are active. Nobody drives conversation with regex.**

Our design inverts this, and that is the root of the faults the owner keeps hearing:
- It forgets the "mixer" mentioned earlier.
- It never wraps up a finished call.
- It sounds rigid and scripted.
- Every new wording a caller uses needs a new regex.

**What to keep.** Several parts of our work are exactly what experts recommend, and should survive the rebuild as tool-side code:
- the emergency detector
- secret and PII redaction
- the claim guard ("never say booked unless it was booked")
- the figure guard (no price unless the fact sheet has it)
- the idempotent ticket store
- fact sheets per business
- sealed test sets
- the habit of turning every reproduced fault into a test

**The five biggest changes:**
1. **The LLM leads, with tools, and code commits.** Use Pipecat Flows, which is already in our Pipecat 1.19.
2. **Use a paid, benchmarked LLM.** The free tier gives about 25 call-minutes a day, and gpt-oss-20b has never been benchmarked for voice.
3. **Use speech recognition that hears Indian English,** and a voice that sounds Indian.
4. **Capture numbers in a special mode.** End the turn on the digit count, not on silence. Use backchannel-proof barge-in.
5. **Test with simulated callers over real audio, several runs each, and trace every turn.** Use Pipecat Evals, which is also already installed, plus OpenTelemetry.

---

## 1. Frameworks and how conversation state is held

Star counts and versions are from GitHub on 2026-12-31.

| Framework | Type | Stars / latest | How state is held | Tools and handoff | Status |
|---|---|---|---|---|---|
| **Pipecat + Flows** (ours) | Open-source cascade, also speech-to-speech | 18.3k / v1.19.0, 18 Dec | A graph of nodes, each with its own prompt and tools. Context is either APPEND or RESET | LLM function calls. Edge functions move between nodes | Very active. Flows is in core since 1.5.0 (`pipecat.flows`, confirmed installed) |
| LiveKit Agents | Open-source cascade, also speech-to-speech | 16.1k / 1.9.7, 22 Dec | `Agent`, plus typed `AgentTask`, plus `TaskGroup` with backtracking, plus shared `Userdata` | A tool returns a new Agent. Context passes in full, as a summary, or fresh | Very active |
| OpenAI Agents SDK voice | Chained | 31.7k / v0.30.0 | Agent loop. Interruptions are left to you | Agent handoffs | Active |
| TEN (Agora) | Graph framework | 11.3k / 0.11.77 | Extension graph | — | Active |
| Bolna | Open-source plus hosted | 873 / 0.11.147 | Agent config, LLM-driven | LiteLLM tools | Active |
| Vocode | Open source | 3.8k / last release 2024-06 | — | — | **Unmaintained, avoid** |
| Ultravox | Speech-to-speech model plus hosted | 4.6k / 0.7, Dec 2025 | "Call stages" swapped by a tool | Stage tools | Model repo quiet |
| Vapi / Retell / Bland | Hosted | — | Prompt agents or node graphs | Squads, flows, pathways | Commercial |

Sources: github.com/pipecat-ai/pipecat, docs.pipecat.ai/pipecat/flows/introduction, docs.livekit.io/agents/build/workflows, openai.github.io/openai-agents-python/voice/pipeline, github.com/bolna-ai/bolna, docs.vapi.ai/squads, docs.retellai.com/build/conversation-flow/overview.

**Where experts agree:**
- **Start with one agent and a few tools.** Split into states only when instructions bloat, tools conflict, data has to be collected over several turns, or callers need to go back a step (LiveKit, Retell, Vapi).
- **Multi-step work becomes a small state machine of prompts and tools, not words.** Each state gets a 5–15 line prompt and only its own tools. Summarise or trim context when moving between states (Pipecat Flows; voiceaiandvoiceagents.com, June 2026).
- **Rigid graphs have their own failure mode.** Separate nodes break callers who "give several details at once or change their minds" (Retell). So related questions are grouped in one node, and *global* functions reachable from anywhere (FAQ, transfer, emergency) answer and then return to where the call was (Bland global nodes).
- **Shared state, not memory.** Slots live in `flow_manager.state` (Pipecat) or `Userdata` (LiveKit) and are re-injected into the prompt. Once heard, "appliance = mixer" stays until the caller corrects it.

**Cascade or speech-to-speech?**
- Experts recommend a cascade (speech-to-text, then the LLM, then text-to-speech) for agents with five or more tools, or in regulated settings. Speech-to-speech tool calling is "newer, edge cases still rough" (futureagi.com 2026, vendor).
- SAP chose a cascade for control over vocabulary, turn boundaries and model swaps (architecture.learning.sap.com, 20 Oct 2026).
- Pipecat Flows needs a cascade. It does not work with the Realtime, Ultravox or Nova Sonic APIs.
- Speech-to-speech also costs 5–40× our cost target. **Verdict: stay on a cascade.**

---

## 2. Choosing the LLM

**Benchmarks for multi-turn voice use.** Pipecat's voice-readiness benchmark and `aiewf-eval` (github.com/kwindla/aiewf-eval; daily.co/blog/benchmarking-llms-for-voice-agent-use-cases) run 30-turn conversations. A turn passes only if tool use, instruction-following and grounding in the knowledge base are all right. The two agents read different snapshots, so both are shown:

| Model | Pass rate | Median time to first token |
|---|---|---|
| claude-haiku-4-5 | 98.0% | 637 ms (p95 1,615) |
| claude-haiku-5-5 (aiewf) | 97.2% | 651 ms |
| qwen3.8-27b | 96.0–98.2% | 649 ms |
| deepseek-v4-flash | 97.3% | 689 ms |
| gemini-3.6-flash (minimal) | 97.1% | 798 ms |
| gemma-4-31b-it | 96.4–96.6% | 489–497 ms |
| gpt-4.1 | 95.9% | 743 ms |
| gpt-oss-120b on Groq | 86.3% | **98 ms** |
| gpt-4o-mini | 82.7% | — |
| gemini-3.5-flash-lite | 68.6% (one snapshot) / 94.3% (other) | ~620 ms |
| **gpt-oss-20b (ours)** | **not benchmarked** | — |

**Rules from the experts:**
- No reasoning models in the real-time loop.
- Turn off parallel function calls. Groq doesn't support them for gpt-oss anyway (console.groq.com/docs/tool-use).
- Keep each tool call and its result together in context.
- Watch p95 latency, not just the median.

**Cost.** Assume 4 turns a minute, about 2,000 tokens in and 60 out per turn, with the prompt cached:

| Model | ₹ per call-minute |
|---|---|
| Claude Haiku 5.5 | about ₹0.03 ($0.10 / $0.50 per million tokens; $0.01 per million on cache hits, platform.claude.com pricing) |
| Gemini 2.5 Flash-Lite | about ₹0.08 |
| Groq gpt-oss-20b, uncached | about ₹0.13 |
| Groq gpt-oss-120b | about ₹0.26 |

Gemini 3.6/3.8 Flash prices double on 1 Jan 2027, and Google's free tier trains on the data sent to it.

**Groq's free tier** allows 10 requests a minute and 100 a day for gpt-oss-20b, about 25 call-minutes a day (console.groq.com/docs/rate-limits). **An LLM-led agent cannot run on it.**

---

## 3. Turn-taking, interruptions and latency

### Endpointing
- **The human benchmark.** People leave gaps of 0–200 ms between turns (Stivers et al., PNAS 2009). Moshi measures about 230 ms.
- **Smart Turn**, the model we use [vendor]:
  - v3: 94.3% accurate in English, with 2.64% early cut-offs.
  - v3.1 adds real human audio: 94.7% on CPU.
  - v3.2 is current. It must get the **whole current turn** (up to 8 s, padded at the start) and runs *after* Silero detects silence.
  - Recommended settings are `OMP_NUM_THREADS=1` and VAD `stop_secs=0.2`, which the docs say to leave alone.
  - Sources: daily.co blog posts; github.com/pipecat-ai/smart-turn README.
- **The independent picture is worse.**
  - A test cut a phone number off after "+43 664", and Smart Turn scored it about 0.98 complete. Audio alone ends turns in the middle of numbers.
  - On Pype's eot-bench, Smart Turn v3.2 needs 1,051 ms to keep early cut-offs under 5%, and cuts off 14.8% of turns at 600 ms. LiveKit's detector scores 543 ms and 4.5% (wavect.io, publisher-reported).
  - Krisp ranks the detectors Krisp 88.05, Deepgram Flux 87.10, LiveKit 82.70, Smart Turn 77.41 (krisp.ai, vendor).
- **Pipecat 1.19 ships the alternatives**, all confirmed in our install under `pipecat/turns/`:
  - `SpeechTimeoutUserTurnStopStrategy`
  - `EagerUserTurnStopStrategy`
  - `ClassifierUserTurnStopStrategy`
  - `LLMTurnCompletionUserTurnStopStrategy`
  - an external stop strategy
  - `user_turn_stop_timeout` of 5 s as a backstop
- **The three-layer approach** (voiceaiandvoiceagents.com, June 2026): VAD at about 200 ms, Smart Turn running in parallel with speech-to-text, and optionally a one-token "complete or incomplete" tag from the LLM. The same guide warns that the LLM tag says "incomplete" when a caller pauses in the middle of a number.

### Numbers, addresses and names
This is the expert answer to our keypad problem.
- **The root cause is endpointing, not recognition.** "Digits right, tail missing" means the turn closed early.
  - While the agent is asking for an entity, raise the minimum and maximum silence to about **1,000 / 2,400 ms**.
  - **Force the turn to end as soon as the value is complete**, for example at the expected length.
  - Restore the normal settings afterwards.
  - Measure errors per kind of entity, not overall word error rate.
  - Source: assemblyai.com/blog/why-your-voice-agent-mishears-8-as-h.
- **LiveKit `GetPhoneNumberTask`** keeps a draft across pauses and normalises it. Its first read-back is in groups; after a correction it reads **digit by digit**. It saves only the latest confirmed version.
- **Keypad entry**: 4–5 s per digit, `#` to finish, `*` to clear, a fixed length, and the keypad always interrupts (LiveKit `GetDtmfTask`, Amazon Lex, Retell).

### Barge-in
- **VAD alone is a terrible interruption trigger.** In Krisp's test it fired falsely 66% of the time on backchannels like "haan" and "okay". "At least 3 words" cut that to 3.6% but took about 1.5 s to decide (krisp.ai, vendor).
- **LiveKit's reference design:**
  - `min_duration` 0.5 s.
  - `false_interruption_timeout` 2 s with **resume**: if no real words follow, the agent carries on speaking.
  - Adaptive mode ignores barge-in during the first 1.0 s of the agent's speech (docs.livekit.io tuning and adaptive-interruption pages).
- **Pipecat equivalents** (confirmed installed): `MinWordsUserTurnStartStrategy` applies only while the bot speaks, and shorter transcripts are thrown away. There are also `KrispVivaIPUserTurnStartStrategy` and mute strategies such as `FunctionCallUserMuteStrategy`.
- **After a real interruption, the context keeps only what the caller actually heard,** using word timestamps.

### Latency budgets
| Source | Budget |
|---|---|
| Kramer guide | Endpointing and speech-to-text 300 ms, LLM first token 650, aggregation 20, TTS first byte 120. About **1.3 s**; target 1.5 s voice-to-voice |
| Twilio | About **1.1 s** with services in the same region |
| ElevenLabs [vendor] | p50 680 ms, p95 1,560 ms |
| SAP | Under about 500 ms feels natural; over about 4 s, callers hang up |

**Tricks that are proven:**
- Stream to TTS clause by clause.
- Keep WebSockets warm.
- Pre-render the greeting and stock lines.
- Run independent work in parallel.
- Say a progress line only when a tool runs past about 700 ms–1 s, triggered by a watchdog, never as a reflex.
- Measure time to first audio from the *true* end of the caller's speech.

**For our own components:**
- Nemotron's chunk size can be 80, 160, 320, 560 or 1,120 ms; 160 ms is the best balance.
- pocket-tts takes about 200 ms to its first chunk [vendor].

### Sounding human
- Sesame (Feb 2025): out of context, listeners split 50:50 between human and generated speech. In context, they preferred the human. **Timing and prosody are the remaining gap.**
- Keep replies to 1–3 sentences, with one question at a time.
- Add a variety rule: never say the same sentence twice in a call.
- Sample phrases are anchors, not scripts.
- Numbers are written as words for TTS, but tools get digits.

---

## 4. The speech and phone stack for India

### Speech-to-text
**Our current model, Nemotron streaming 0.6B, was trained only on en-US speech, and nobody has published how it does on Indian English.** That makes it the biggest accuracy risk in the stack. EVA-Bench found that how well cascades transcribe key entities correlates with task completion at **r = 0.93**, and that accented speech cuts task completion by about 10 points (arxiv.org/html/2605.13841).

| Option | Streaming | ₹/min | Evidence on Indian English |
|---|---|---|---|
| Sarvam Saaras v4 (codemix mode) | Yes | 0.49 pay-as-you-go, 0.38 on Business | Vendor claims the best average word error rate across 7 English sets, including the Indian set Svarah |
| Deepgram Nova-3 | Yes | 0.45–0.54 (promotional, 2nd) | None published |
| AssemblyAI Universal-Streaming | Yes | 0.23 | None |
| ElevenLabs Scribe v2 Realtime | Yes | 0.34 | None |
| Smallest Pulse | Yes | 0.37 | None |
| Groq Whisper-large-v3-turbo | **Batch only**, so it needs VAD chunks | 0.06 | Whisper-large-v3 had the best Svarah score of 9 systems, 7.11% word error rate (2nd) |
| Nemotron streaming (ours) | Yes | 0, self-hosted | **None; trained on en-US only** |

**Gap:** no independent head-to-head test on Indian English exists. **Action:** score the shortlist once on the public Svarah test set plus our own calls, on Kaggle.

### Text-to-speech
At about 400 characters spoken per call-minute:

| Voice | ₹ per call-minute |
|---|---|
| Google WaveNet | 0.15 (first 4M characters a month free; en-IN voice list to verify) |
| Smallest Lightning v3.1 | 0.65 |
| Sarvam Bulbul v4 Flash | 0.80 (en-IN and code-mixed voices) |
| Sarvam Bulbul v3 | 1.20 (ranked most natural in a vendor-cited blind study; strong on 8 kHz phone audio) |
| Cartesia | 1.45 |
| ElevenLabs Flash | 1.49 |
| ElevenLabs v3 | 2.98 |

**pocket-tts and Kokoro have no Indian voice.** They are fine for development, but not for Indian callers.

### Phone lines
- **Plivo India**: ₹0.38/min in and out, audio streaming included, number ₹200 a month.
- **Vobiz** (through Sarvam): about ₹0.40/min.
- **Exotel**: no published rates. Secondary estimates are ₹0.30–0.50 inbound. Its WebSocket stream is 8 kHz 16-bit PCM, and Pipecat ships `ExotelFrameSerializer` (installed).
- **Twilio is not viable for calls within India** (₹6.5/min outbound).
- **TRAI requires call audio for Indian calls to be handled on servers in India.** Otherwise Plivo hangs up with code 4590, and Vapi is not supported (plivo.com/docs/voice-agents/sip-trunking/deploy/calling-in-india).
- AI or automated calls must be declared to the operator and registered on DLT (TCCCPR Third Amendment, 18 Sep 2026). Service calls use 1600-series numbers. Whether inbound support calls are covered is **unverified**.
- **DPDP Rules 2025**: most data-fiduciary duties start around **13 May 2027**: notice, safeguards, breach reporting within 72 hours, and retention limits. Penalties run up to ₹250 crore. These come from secondary legal commentary, so have counsel review.

### What the market charges
| Company | ₹/min |
|---|---|
| Bolna | 3.68 (self-serve) down to about 1.5 (enterprise) |
| Sarvam Samvaad | 3.0–3.5, plus telephony |
| Smallest.ai agents | $0.05–0.21 |
| Human call centre | about 7–8 |

Source: Inc42, 15 Jul 2026.

### What each stack costs per minute
| Stack | Web ₹/min | Phone ₹/min |
|---|---|---|
| A. All self-hosted speech, plus cached Haiku 5.5 | 0.03–0.13 | 0.41–0.51 |
| B. Cheap cloud: Groq Whisper + Haiku 5.5 or gpt-oss-120b + Google WaveNet | 0.21–0.44 | 0.59–0.82 |
| C. India-tuned: Saaras v4 + Haiku + Bulbul v4 Flash | about 1.56 | about 1.94 |
| D. Premium: Deepgram + Gemini Flash + ElevenLabs | about 3.31 | about 3.69 |

**Our spec's targets of ₹0.10 web and ₹0.50 phone can only be met by self-hosting all of the speech, which has no Indian voice. The phone target cannot be met at all,** because the line alone costs ₹0.38. Realistic targets are **about ₹0.25 web and ₹0.75 phone** for the cheap stack, or about ₹2 for an India-tuned quality stack. Even ₹2 is under half of Bolna's or Sarvam's retail price.

---

## 5. Conversation design that solves the caller's problem

**Prompt structure.** The vendors agree on short labelled sections:
- role and goal
- who calls and what the agent can and cannot do
- how it speaks
- the call flow by phase
- tools
- guardrails
- examples
- facts
- state

Put **dynamic data last** so the cached prefix is reused (OpenAI realtime prompting guide; ElevenLabs; Vapi; LiveKit; Retell).
- Keep it under about 2,000 tokens. Retell cut a 970-word prompt to 300.
- "A longer prompt is not a better prompt"; fix the task instruction instead of piling on "do not" rules.
- Long ban lists backfire, and "the prompt is not a security boundary".
- Google: the quality of the examples matters more than how precisely the instructions are worded.

**Call phases.** Discover → solve or collect → confirm → close.
- Reflect the problem back in one line.
- Collect one missing field at a time.
- Read the details back **as a question**, and write nothing before a clear yes.
- Close by saying what was done, giving the reference number from the tool and what happens next, and asking "anything else" **once**. Then call `end_call`. One source warns against a generic "anything else" when it has already been covered: that is our "How else can I help" loop.

**Tools.**
- Lookups run freely. Writes need confirmation.
- "When the agent promises an action, it must call the tool in the same turn."
- Never say booked or logged unless the tool returned success.
- Don't rerun a write after a timeout or an unclear result.
- Say a short preamble ("Let me log that") with the call.
- Use flat snake_case parameters, and state the format in each description ("10 digits only").

**Guardrails without killing naturalness.**
- **"The model proposes; the runtime commits"** (kore.ai):
  - Consent is bound to the exact arguments; if they change, ask again.
  - "A question is not an answer."
  - Each write gets an idempotency receipt.
- Track running, succeeded, failed and unknown outcomes separately. "A timeout cannot safely be treated as proof that nothing happened." "Speech is not authentication." (aaif.io, Oct 2026)
- Gate the tool call, not only the reply, because an output check comes too late for a side effect.
- Run an independent observer outside the agent, so a derailed agent can't also switch off its monitor.
- Mark retrieved content as untrusted data (OWASP LLM01).
- **Healthcare**: a short, fixed red-flag list exits the flow at once. No diagnosis.

**The "1 in 21" finding.** On medical phone lines, about 1 call in 21 said "I've logged that" without calling the tool, and the platform still marked the call successful. "Prose does not stop fabrication. Structure does." (valuestreamai.com, vendor). Our claim guard is exactly the right instinct.

**Knowledge.** Small fact sheets go in the prompt as delimited, untrusted data. A lookup tool is only worth it for large items like menus. A remote vector database adds 50–300 ms.

**Memory.** The server owns the slots and re-injects a compact STATE block every turn. Pipecat auto-summarises at about 20 messages or 8k tokens and never splits a tool pair.

**Human tone.**
- "You can't script empathy." 69% of consumers say service improves when agents don't sound scripted.
- Acknowledge the problem specifically and briefly ("A leaking fridge before a function is stressful"). Don't repeat "sorry for the inconvenience".
- First-call resolution drives satisfaction (SQM, its own benchmarking).

---

## 6. Testing, observability and going live

**Evaluation.**
- **Pipecat Evals** (installed, `pipecat.evals`) runs scenarios against the real pipeline:
  - *Text* mode checks logic and tools.
  - *Audio* mode synthesises the caller, sends it through our real speech-to-text, and transcribes the agent, which covers turn-taking and barge-in.
  - Scripted scenarios assert text, tool calls and their arguments, and `within_ms` latency.
  - Simulated scenarios use a persona, a goal and a success criterion.
  - `runs:` repeats each scenario. It runs locally (Ollama judge by default).
  - Source: docs.pipecat.ai/pipecat/evals.
- **EVA-Bench** (ServiceNow, github.com/ServiceNow/eva) is bot-to-bot audio on Pipecat, with accent and noise perturbations:
  - No system scored above 0.5 on both accuracy and experience.
  - The median gap between pass@k and pass^k was 0.44, so **one run per scenario overstates reliability**.
  - About 12% of simulator trials broke, so validate the simulator itself.
- **Test-suite reliability.** In one suite of 72 tests, only 54 gave the same verdict over 3 runs (valuestreamai). A suite of 312 recorded calls all passed while new inputs broke production (AAIF). Text-only simulation misses timing.
- **Test mix**: about 20% happy path, 70% difficult, 10% adversarial (Vapi).

**Metrics.** Hamming's targets are vendor heuristics:
- first-call resolution above 75%
- task completion above 85%
- containment above 70%
- p95 end-to-end latency under 800 ms–1.5 s (Hamming's guides disagree)
- word error rate under 8%
- interruption rate under 15%

The failure metrics from AAIF match our own faults exactly:
- early turn-ends
- false and missed barge-ins
- echo self-interruptions
- text committed to history but never played
- confirmations given before the outcome was known

**Observability.**
- Pipecat OpenTelemetry (`pipecat/utils/tracing/`, installed) traces conversation → turn → speech-to-text / LLM / TTS spans, with latency and interruptions.
- Langfuse has an official Pipecat guide and can be self-hosted.
- `AudioBufferProcessor` with two channels records the caller on the left and the bot on the right.
- One AI receptionist team (180k calls over 6 months, self-reported) records every call with consent and reviews the flagged ones each week. Cutting p95 latency from 1,800 to 650 ms raised the share of callers who stayed on the line from 72% to 91%. Their call mix was 40% booking, 25% FAQ, 15% rescheduling, 10% needing a human, 10% spam. Their advice: go deep on the top 80% of calls and escalate the rest fast.

**Hosting.**
- Pipecat Cloud has a Mumbai region (ap-south) with built-in Exotel and Plivo WebSockets: agent-1x is $0.01 per active minute, and Krisp is free up to 10k minutes.
- LiveKit Cloud also has Mumbai.
- Put the agent next to the models.
- Self-hosting is possible (Fly.io one VM per session, or Modal). No published figure says how many bots fit on one CPU, so load-test.
- Size capacity as (peak calls an hour ÷ 3600) × average call length in seconds, plus 15–20% headroom. Throttle calls per second at about 90% of capacity.
- When rate-limited, play a hold message or offer a callback, never a dropped call.

**Going live.**
- Shadow mode first.
- Then a canary ramp: 1–2% of calls for a day, 10% for a week including a weekend, 50%, then 100%, with the old version kept warm for 14 days.
- Pin each call to one version, keep a control group, and roll back automatically on set thresholds.
- Handoff triggers are deterministic code. A warm transfer carries the reason, a summary and the transcript, with a fallback for when the transfer fails.
- Pilot one business on after-hours or overflow calls first, and widen only after 3 weeks on target.

---

## 7. Our project measured against all this

| Area | Expert practice | Ours | Gap |
|---|---|---|---|
| Who talks | LLM writes every word, inside scoped states | 207 regexes pick fixed lines; LLM is a fallback | **Critical** |
| Actions | LLM tools, code validates and commits | Code does it all; the LLM may not act | **Critical** |
| Slots and memory | Server-owned STATE block re-injected each turn | Regex memory of the story | High |
| LLM | Benchmarked model (Haiku, Qwen, gemma, gpt-oss-120b), paid | gpt-oss-20b, not benchmarked, 100 requests a day | **Critical** |
| Speech-to-text | Tested on the target accent | Model trained on en-US only, never tested on Indian English | High |
| Voice | Indian voice (Bulbul, Lightning, WaveNet en-IN) | pocket-tts, no Indian voice | High |
| Number capture | Capture mode, ends on digit count, keeps a draft | Silence timers, then keypad after two misses | High |
| Barge-in | Minimum words, a backchannel list, resume after a false interruption | Pause and judge from speech-to-text text; words dropped when empty | Medium |
| Wrap-up | `end_call` tool, "anything else" once | Fixed lines, loops | Medium (patched today) |
| Testing | Audio simulation, k runs, judges, tracing | Text simulation, single runs, our own judge | High |
| Observability | OpenTelemetry spans, stereo recordings, dashboards | JSONL turn records | Medium |
| Hosting and phone | Mumbai region, Plivo or Exotel, TRAI anchoring | A MacBook, web only | Expected for now |
| Guards | Claim, figure, PII and emergency guards in code | **Already built, and good** | Keep |
| Cost targets | Realistic ₹0.25–2/min | Spec says ₹0.10 web, ₹0.50 phone | Spec target can't be met |
