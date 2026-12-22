# Status

**Not complete.** Phase 0 in progress. Every item in SPEC 14 is open.

Result labels: LIVE (real services), SIMULATED (synthetic audio, fake providers, or a stand-in machine), NOT RUN.

## Work packages

| ID | Package | State | Evidence |
|---|---|---|---|
| P0.0 | Repo, spec, skills check | done | 18/18 skills and 2/2 agents present |
| P0.1 | Prices, limits, licences | done, not separately accepted | `cost/prices.toml`, `docs/licences.md` |
| P0.2 | Speech benchmark | full run in progress | Quick run done (SIMULATED). Full run writes `docs/evidence/p0.2-speech-benchmark.md`. Linux run NOT RUN |
| P0.3 | Cost model | built, waiting for P0.2 capacity | 47 tests pass. `docs/evidence/p0.3-cost-model.md`. Not yet reviewed by the Acceptor |
| P1.1, P1.2, R1 | Speech workers, web call, runtime prompt | prompt requirements requested | `ARCHITECTURE.md` |

## Open risks

- Plivo bills by 30 s on its India page and by 60 s on a generic page. Phone variable cost is within the limit either way (about 0.45 or 0.48 against 0.50), with little room.
- Groq's free tier allows 100 requests a day, so the full test suite needs a paid key (ask first).
- Safe calls are measured on a laptop. The all-in verdict needs about 8 on the real server.
- Test audio is mostly synthetic Indian English. Accuracy on real callers still needs consented recordings.

## Unverified or missing

- No Groq, Gemini, Sarvam, Plivo or WhatsApp key found in the environment. All provider integrations: UNVERIFIED.
