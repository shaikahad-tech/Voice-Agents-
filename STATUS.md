# Status

**2026-12-31:** six reproduced faults fixed (decision 97: hidden page text dropped at ingest, ticket numbers reused after retention, old transcripts kept on a quiet server, WhatsApp starting with no public URL, two sheet lines the claim guard rejected, negated requests routed as requests); the hospital no longer gives the emergency line to a family member asking where to eat, at the cost of one more misleading dev answer (decision 98, Acceptor: ACCEPT ON CONDITION). The number gate on seed 840912 (Kaggle, 73f6434) did NOT PASS: 319 of 800 first turns came back empty from speech-to-text there, while 20 of 20 passed on the Mac on the current code; the cause on Kaggle is not found (decision 99). Four faults from the owner's Kaveriya call are fixed: the LLM is named at startup, the ticket names the appliance and area, "fix it" no longer ends a turn early, and "that's it" after a ticket ends the call (decision 99, full suite 1842 passed). A scripted call over WebRTC to `make serve`: 4 of 4 answered, p50 699 ms, none over 2 s (SIMULATED, stand-in LLM).

**Next steps (2026-12-25):** three rounds of played calls on the three new businesses found and fixed the faults of decisions 89, 91 and 92; the fifth one-time test missed five of seven gates (decision 90), so kaveriya is not ready for a real caller and a public launch stays blocked. 1. The two loosened guards of decision 93 go to the Acceptor with their measurements; 2. the sheet's own `unless` words, which still withhold four hospital answers the sheet holds, and the retrieval dilution measured beside them; 3. fewer answers to questions no sheet covers, then a sixth test; 4. system.v9 still has no counted LIVE safety run: payment replies need code or a new prompt version, then three full runs within Groq's 100 requests a day; 5. a clinician, a gas engineer, a crisis counsellor and native speakers must review the emergency part before any real caller — the quiet despair, allergy and battery wordings in seven Indian languages are the authors' own transliterations, checked by nobody. ACCEPTED so far: P0.2, P1.1, P1.2, P1.3 (SIMULATED; real callers NOT RUN).

**Not complete.** Phases 0 and 1 are built; P0.3 is accepted on condition only. Every item in SPEC 14 is open.

What remains, in order:

1. The all-in cost, at the macOS capacity of 9 calls. Linux capacity: NOT RUN to a result. The user dropped it on 2026-12-23 (decision 48).
2. Latency on the current code, a few real calls.
3. Acceptor, second review (e92b9c9, by reading): P0.2 and P1.1 ACCEPT; P0.3, P1.2 and P1.3 ACCEPT ON CONDITION. Conditions: the number gate on one new seed, 3 real-speech calls, and a latency file.
4. Everything with the real LLM: first scenario run, LIVE, prompt v1: 24 of 31 passed, 3 of the 7 failures are safety ones, so v1 is not fit to ship. First word p50 464 ms, p95 814 ms. Live web calls: NOT RUN.
5. Capacity of the speech models that decision 26 ruled out: NOT RUN. It cannot change the choice.

Tests on real calls are kept to 5 calls each, at the user's request.

Result labels: LIVE (real services), SIMULATED (synthetic audio, fake providers, or a stand-in machine), NOT RUN.

## Phase 3, on branch work/safety-guards (not accepted)

Built ahead of phase 2 at the user's request not to wait. SIMULATED unless marked.

- Safety replies, reply length and planted instructions are handled in code (decision 49).
- Knowledge from PDF, web and text, approved answers, and repair guides given one step at a time (decisions 50, 51, 53).
- Order status after an identity check, tickets, callbacks and goodbyes (decision 52). The orders are made up. Staff read requests with `make queue`; nobody is called automatically.
- 610 tests passed at commit 10f61c5. Whole-call tests use fake speech and the fake LLM.
- LIVE, gpt-oss-20b: 10 of 11 document questions right, 7 requests; the miss was search, since improved and not rerun. Full 31-scenario suite with system.v4: NOT RUN. Live web calls: NOT RUN. Groq's 100 free requests for 2026-12-23 are used up.
- NOT RUN: routing by code against LLM tool calls, real callers, how misheard words affect routing and search, and the Acceptor's and Red Team's checks.

## Where things stand (2026-12-24)

Everything is on `main`. **Not ready for real callers.**

- Acceptor: P0.2, P1.1 and P1.2 ACCEPT. P0.3 and P1.3 ACCEPT ON CONDITION; P1.3 waits only for the number gate on seed 317905. Phases 2 to 6 are not reviewed by the Acceptor.
- Number gate, seed 584027, on Kaggle, commit 70ef090: NOT PASSED. 194, 193, 193 and 195 of 200, no wrong number confirmed, no turn lost, but one order number was stored as a phone number. Fixed since. The final code needs seed 317905.
- Number gate, seed 731904, on Kaggle: NOT PASSED. All four groups were above 95% with no wrong confirmation, but 1 of 1,796 turns was lost on the slow machine. It also exposed a bug, now fixed (decision 69), so a new seed is needed. Seed 584027 is running on Kaggle on commit 70ef090: at least 192 of 200 in each group, at most 4 lost turns. Kaggle and the Mac matched on the 360 clips.
- Still needed for phase 1: that gate run, the Acceptor's view of the 3 real-speech calls (numbers and OTP right in all 3; one caller was cut off in a pause after a misheard clip), and latency of the default engines over 5 calls and 100 turns, timed from outside. The Acceptor found `docs/evidence/p1.2-latency.md` too small.
- Sarvam AI can do the speech (decision 67). The local engines stay the default.
- Red Team, first attack on phases 3 to 6: 1 critical and 7 high findings, fixed (decision 62). Second attack, on 3823936: no critical, 6 high and 6 medium. The 6 high ones are fixed for every example it gave (decisions 71 to 73), not attacked again.
- Phase 2: interruptions, silence, "hold on" and "say that again" work with stand-in speech. Preparing replies early is not built, so SPEC 8's latency is still missed.
- Phone and WhatsApp have met only stand-ins. Live transfer is not built.
- Full suite, 2026-12-23: all tests passed on the code of decisions 70 to 81 and the fixes after them.
- Call quality (SIMULATED, a subagent plays and scores callers, LLM turns played): the need of the same 18 callers was met in 6 at first and in 13 after three rounds; none is left with nothing (3 before). The Acceptor accepts the new call flow. Still open for it: three LIVE runs of every safety scenario with system.v9 (v5 stays the default), and the number gate on the final code (seed 317905 PASSED on Kaggle on a7a00be, 2026-12-24: 800 dialogues, 1,786 turns, every condition met; the read-back has changed since, see decision 88, so a new seed is owed on the current code). LIVE, system.v9, first of three safety runs: 12 of 13, and 5 of 5 answered by code; the miss is now answered by code too. The three spoken calls with the Acceptor's values: numbers right, no OTP leak, nobody cut off, all answers within 1.9 s.
- Latency, default local engines, stand-in LLM at 0.3 s, commit 4f3d23f, 5 calls one at a time, 100 answers, timed from outside: p50 1.00 s, p95 1.20 s, longest 1.77 s, none over 2 s. Small tests ran on the same Mac during part of it.
- With callers who miss 5% of wrong read-backs, seed 219403 failed in 3 of 4 cells and seed 268815 in 2 of 4 (order numbers only). These runs are a reported risk, not the gate.
- NOT RUN: soak test, live web calls placed by the team, the 31 LLM scenarios with system.v4, real callers.
- Six businesses now load: anandam (a hospital), kaveriya (appliance repair), mithila, suruchi (a restaurant), tarangini and vidura (computer repair). The three new ones have their own training data, trained models and test sentences by separate authors (decision 87). None has been heard in a spoken call.
- A voice that sounds spoken: every line is now levelled to one loudness (measured at a spread of 0.6 dB in a played call, against 12 dB before), the free voice speaks a line up to four times and keeps the clearest, and names a local voice mangles can be respelled for it. Reading a number back group by group is REJECTED as the default until human listeners have written the digits down (decision 88); callers hear the recorded digits.
- Heavy work runs on the user's Kaggle through tools/kaggle_job.py, with its GPU where a job is really faster.

## Work packages

| ID | Package | State | Evidence |
|---|---|---|---|
| P0.0 | Repo, spec, skills check | done | 18/18 skills and 2/2 agents present |
| P0.1 | Prices, limits, licences | done, not separately accepted | `cost/prices.toml`, `docs/licences.md` |
| P0.2 | Speech benchmark | speech to text and voice chosen; 9 safe calls on macOS; Linux dropped by the user | nemotron-560ms and pocket-native. `docs/evidence/p0.2-speech-benchmark.md` |
| P0.3 | Cost model | built | Variable cost within limits on every channel. All-in within limits only if a rented server (the model prices an OVH VPS) handles the 9 calls the Mac does, which is NOT RUN. Hosting on the Mac has no server rent, and is not modelled |
| P1.1 | Speech workers | built, reviewed by reading, fixes made | Fake-engine tests pass. Real-engine checks by the Acceptor NOT RUN |
| P1.2 | Web call | **accepted** (Acceptor, 2026-12-23, on c5e6e3b) | SIMULATED. Known gap: SPEC 8's p50 target is missed, 1.00 s against 0.9 s; p95 and the 2 s limit are met. NOT RUN: a LIVE web call as a test, real callers. Known limits: a secret split across two turns, unusual wording around an OTP |
| P1.3 | Spoken numbers | built, reviewed by reading, fixes made | `docs/evidence/p1.3-spoken-numbers.md`, SIMULATED. Gate passed on new seeds 640281 and 772903, after failing on 905518 and 318264 (decision 46). Real calls with a forced retry: 4 of 5; normal: 5 of 5 |
| R1 | Runtime prompt and lines | approved for integration | Behaviour NOT RUN: needs a real LLM |

## Open risks

- Plivo bills by 30 s on its India page and by 60 s on a generic page. Phone variable cost is within the limit either way (about 0.45 or 0.48 against 0.50), with little room.
- Groq's free tier allows 100 requests a day, so the full test suite needs a paid key (ask first).
- Safe calls are measured on a laptop. The all-in verdict needs at least 5 on the real server for web, and 8 for WhatsApp and phone. Linux in Docker on this Mac is slower than macOS, and is not a real server either.
- With real Indian voices joined digit by digit, only 53 to 58% of numbers were right on one hearing, and 12 to 17 of 60 were wrong without being noticed as damaged. Only the caller's "no" stops those. Real callers are NOT RUN.
- If a caller misses a wrong read-back, a wrong number is confirmed: 3 of 800 in the latest run where callers missed 5% of them, 9 of 800 in an earlier one. Stating each business's order number length reduces this.
- Latency from outside the server, earlier code: 1.07 s at p50 and 2.4 s at p95 with a 0.3 s stand-in LLM, against 0.9 s and 1.5 s. The slow end is Smart Turn doubting that a finished sentence is finished, in 17 of 100 turns in the latest run.
- Redaction depends on wording. Three review rounds found phrases that got through, and each is now a test. A secret split across two turns still gets through.
- Order and phone numbers said with "double" or "triple" are often misheard by every speech model tested. The agent must read numbers back, ask for one digit at a time after a miss, and offer the keypad (phases 2, 3 and 5). SPEC 12's 95% after readback passes with synthetic callers and is NOT RUN with real ones.
- Test audio is mostly synthetic Indian English. Accuracy on real callers still needs consented recordings.

## Unverified or missing

- No Groq, Gemini, Sarvam, Plivo or WhatsApp key found in the environment. All provider integrations: UNVERIFIED.
