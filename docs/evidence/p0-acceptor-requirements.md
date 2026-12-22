# Acceptor requirements for P0.2 and P0.3 (2026-12-23)

**Selection result:** `prompts/INDEX.md` is empty, so no prompt fits either package. The Prompt Writer needs to write two build prompts, each with the seven parts in SPEC 4.1. I will review both before work starts. No verdict is given here.

**Facts I checked on this machine**
- `say` has three en_IN voices: Aman, Tara and Rishi. Each wrote a different 16 kHz mono Int16 WAV directly, so ffmpeg is not needed.
- `afconvert` is present.
- Docker is linux/aarch64 with 10 CPUs and about 8.3 GB.
- The skill files named below exist.

Items marked † are from my memory. The builder must verify them.

---

## P0.2 Speech benchmark

**Skills**
- `/Users/shaikahad/.claude/skills/ponytail/SKILL.md`: smallest harness that works.
- `/Users/shaikahad/.claude/skills/benchmark-checklist/SKILL.md`: this run chooses between options.
- `/Users/shaikahad/.claude/skills/principle-explain-the-number/SKILL.md`: name what limits each number.

**Context to add**
- SPEC 2, 6, 7, 8, 12, the facts above, and P0.1's licence file path.
- Exact model IDs and pinned revisions, taken from current docs.
- Candidate real Indian-English corpora: Svarah, Common Voice†. Use one only if its licence allows it and no account is needed. Otherwise real-accent accuracy is NOT RUN and the STT choice is provisional.
- Do not commit `say` audio, because its licence is unchecked. Regenerate it.

**Required behaviour**
- **Commands:** `make bench-speech`, plus a quick mode. Raw per-utterance results are saved, and the report is generated from them.
- **Test set:** at least 30 each of order numbers, phone numbers, names and general sentences, in all three voices. Include "double five" and "triple nine". Never use a candidate TTS to make STT input.
- **Conditions:** clean; 8 kHz G.711 round trip; noise at stated SNRs; 8 kHz plus noise. Seeded.
- **Accuracy:** WER, plus exact match per entity type. This is single-pass, so it is not the SPEC 12 after-readback gate.
- **STT latency:** audio fed at real-time pace, timed from the last speech sample to final text. State what triggers finalisation.
- **TTS:** time to first non-silent audio, warm and cold separately; RTF = synthesis time / audio duration. State whether output truly streams.
- **Fairness:** CPU only, threads tuned for every model, at least 5 alternating runs, median and range.
- **Capacity:** pass limits written down before the run. Test STT alone, TTS alone, then the chosen pair together at a stated talk ratio. Say whether VAD and Smart Turn are included.
- **Memory:** peak, including child processes.
- **Failures:** a model that fails stays in the table as FAILED.
- **Licences:** code, weights and voices listed separately, including any espeak-ng dependency (GPL†).
- **Labels:** synthetic audio and laptop capacity are SIMULATED. Voice clarity is NOT RUN.

| Check I will run | Wrong result it catches |
|---|---|
| Quick mode from a fresh `.venv` | Works only on the builder's setup |
| Recompute WER, exact match and p50/p95 from raw results | Report does not match data |
| Score hand-made pairs: "double seven" = 77 passes, one wrong digit fails | Normaliser hiding errors |
| Listen to samples; inspect the 8 kHz spectrum and SNR | Conditions never applied |
| Feed silence and a truncated file | Invented text, hangs, bad timing |
| Confirm execution provider and device | Hidden GPU or CoreML use |
| Rerun at the safe stream count and one step above | Capacity guessed, or load generator was the limit |
| Break one model path | Failure silently dropped |
| Run the chosen pair in a Linux container (NOT RUN if no wheels) | macOS-only speed |

---

## P0.3 Cost model

**Skills**
- `/Users/shaikahad/.claude/skills/ponytail/SKILL.md`: a small calculator, not a framework.
- `/Users/shaikahad/.claude/skills/principle-explain-the-number/SKILL.md`: name what drives each result.

**Context to add**
- SPEC 6, 7, 8 (admission control), 13, and the output paths of P0.1 (prices) and P0.2 (capacity). The prompt can be written now, but I cannot accept the work until both exist.
- Ceilings at 10,000 minutes: ₹5,000 a month all-in for web or WhatsApp, ₹9,000 for phone.

**Required behaviour**
- **Inputs:** one data file. Every price has value, currency, unit, tax status, URL and date read. Assumptions are kept separate, each with a reason. FX rate is dated.
- **No guesses:** a missing price gives UNKNOWN, never zero or PASS. No free tiers or trial credits.
- **LLM:** input, cached input and output tokens, with reasoning tokens counted as billed; turns per minute; share of replies served without the LLM.
- **Telephony:** round up each call over a stated call-length distribution, never the average. Include any streaming fee. Headline is rupees per actual conversation minute; also show per billed minute.
- **Servers:** monthly minutes → busy-hour load → simultaneous calls by Erlang B at 1% blocking → divide by floor(70% of safe concurrency) → round up, minimum one. If that floor is zero, report infeasible.
- **Fixed costs:** server, storage, off-server backup, and rental per number with the number count stated.
- **Tax:** excluded everywhere, with tax-inclusive prices converted. Transfer legs excluded.
- **Output:** 3 channels × 3 volumes by component, variable and all-in. All-in targets are judged only at 10,000 minutes.
- **Sensitivity:** low/base/high for calls per server, call length, tokens per turn, turns per minute, FX, busy-hour share and number count. Rank them and give the break-even value where a target flips.
- **Verdict:** PASS, FAIL or UNKNOWN per target and channel. On FAIL, name the component and the closest design. Never adjust assumptions to pass. Results that use laptop capacity are SIMULATED.

| Check I will run | Wrong result it catches |
|---|---|
| `make cost-model` and its tests, offline | Hidden network or setup dependency |
| Recompute one full cell per channel by hand | Formula or unit errors |
| Calls of 61 s and 59 s at a 60 s pulse = 3 billed minutes for 2 talked | Rounding the average or total |
| Erlang B: 5 erlangs → 11 lines, 1 erlang → 5 lines | Sizing on average load |
| Safe concurrency of 1 | Divide by zero, or ignoring the 70% rule |
| Delete a price | Missing cost treated as free |
| Add 18% tax to a price marked inclusive | Tax counted in or removed twice |
| Double one price | Component not wired into the total |
| Open every cited URL that drives a verdict | Stale, misread or invented prices |
| Components sum to the total in every cell | Dropped or double-counted cost |

---

**For the Lead to log in `DECISIONS.md`**
1. Phone cost per minute uses actual conversation minutes as the denominator. SPEC 6 does not say which, and this is the stricter reading.
2. The P0.2 capacity pass limits, before the run. I suggest STT final text p95 ≤ 500 ms, TTS first audio p95 ≤ 500 ms, and no playback underruns. These are my proposal to fit SPEC 8's 1500 ms p95, not SPEC values.
3. Assumed call-length distribution, busy-hour share and number count. SPEC gives none, and they may decide the verdict.

**Open risk:** with only `say` audio, P0.2 can rank models but cannot show accuracy on real Indian callers. Consented or licensed human recordings are still needed for SPEC 12.

I changed no project files. My three test WAVs are in the session scratchpad.
