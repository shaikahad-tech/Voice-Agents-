# Decisions

| # | Date | Decision | Reason |
|---|---|---|---|
| 1 | 2026-12-23 | Project has its own git repo in this folder | The enclosing repo is the user's whole home folder, with no commits; committing there could capture private files |
| 2 | 2026-12-23 | Python 3.12 comes from uv, not the system 3.14 | SPEC 7 asks for 3.12; speech wheels lag behind 3.14 |
| 3 | 2026-12-23 | Cost per minute = rupees per minute of actual conversation, not per billed minute | SPEC 6 does not say which; this is the stricter reading |
| 4 | 2026-12-23 | Benchmark pass limits, fixed before any run: STT final text p95 <= 500 ms after speech ends, TTS first audio p95 <= 500 ms, no playback underruns | Together with end-of-turn and LLM time they must fit SPEC 8's 1500 ms p95 |
| 5 | 2026-12-23 | Cost base case, fixed before the model is built: mean call 3 min (long-tailed), 26 busy days a month, busiest hour 15% of a day, 3 rented numbers, 3.5 replies a minute, 25% of replies without the LLM, 1000 input tokens (600 cached), 110 output tokens (50 spoken, 60 reasoning) | SPEC gives none; replace with real call logs in phase 5 |
| 6 | 2026-12-23 | Production sizing uses OVH Mumbai VPS-4 as base price; laptop capacity is a stand-in until measured on that server | Cheapest 8-core Mumbai option found; buying it needs the user's approval |
| 7 | 2026-12-23 | Real Indian-accent test audio: one shard of the Common Voice India subset (upstream CC0) and the CC0 spoken-digits-indian-english set. Svarah skipped | Svarah's official copy is gated and needs an account |
| 8 | 2026-12-23 | Benchmark sherpa-onnx builds of Nemotron, Pocket TTS, Kokoro and Supertonic, plus Moonshine's own package | One runtime for most models keeps the comparison fair and the install small |
