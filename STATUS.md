# Status

**Not complete.** Phase 0 in progress. Every item in SPEC 14 is open.

Result labels: LIVE (real services), SIMULATED (synthetic audio, fake providers, or a stand-in machine), NOT RUN.

## Work packages

| ID | Package | State | Evidence |
|---|---|---|---|
| P0.0 | Repo, spec, skills check | done | 18/18 skills and 2/2 agents present |
| P0.1 | Prices, limits, licences | done, not separately accepted | `cost/prices.toml`, `docs/licences.md` |
| P0.2 | Speech benchmark | full run in progress (restarted once, decision 23) | Then `make bench-speech-linux`. Early finding: every model drops "double" and "triple" (`docs/evidence/raw/`) |
| P0.3 | Cost model | built, waiting for P0.2 capacity | Own tests pass. Not yet reviewed by the Acceptor |
| P1.1 | Speech workers | built, fake-engine tests pass | Real-engine checks NOT RUN until the benchmark ends. Not yet reviewed |
| P1.2 | Web call | built, whole-call tests pass with fake speech and fake LLM | Real speech, 100-turn latency run and soak NOT RUN. Not yet reviewed |
| R1 | Runtime prompt | approved for integration | Behaviour NOT RUN: needs a real LLM |

## Open risks

- Plivo bills by 30 s on its India page and by 60 s on a generic page. Phone variable cost is within the limit either way (about 0.45 or 0.48 against 0.50), with little room.
- Groq's free tier allows 100 requests a day, so the full test suite needs a paid key (ask first).
- Safe calls are measured on a laptop. The all-in verdict needs about 8 on the real server.
- Order and phone numbers said with "double" or "triple" are often misheard by every speech model tested. The agent must read numbers back, ask for one digit at a time after a miss, and offer the keypad (phases 2, 3 and 5). SPEC 12's 95% after readback is NOT RUN.
- Redaction works on one turn at a time. A card number split across two turns would get through.
- Test audio is mostly synthetic Indian English. Accuracy on real callers still needs consented recordings.

## Unverified or missing

- No Groq, Gemini, Sarvam, Plivo or WhatsApp key found in the environment. All provider integrations: UNVERIFIED.
