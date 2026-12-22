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
| 9 | 2026-12-23 | Benchmark noise: street traffic from the DEMAND corpus (Zenodo 1227121, STRAFFIC 16k), mixed at 10 dB SNR | Openly licensed recorded traffic noise; 10 dB is a caller at a busy roadside |
| 10 | 2026-12-23 | STT accuracy set: 30 texts per entity type, each in one of the three `say` voices in rotation, plus 80 Common Voice sentences and 80 spoken digits. Models run accuracy in parallel processes | Tripling synthetic voices adds hours, not evidence; accuracy does not depend on timing. Timing tests never run in parallel |
| 11 | 2026-12-23 | Single-stream STT latency uses a virtual clock: each chunk's real compute time is measured, arrival times are simulated. Must agree with a true real-time run within 50 ms at p50 on a sample, or real time is used | Same number without waiting for the audio to play. Capacity tests stay in real time |
| 12 | 2026-12-23 | STT choice is accuracy first (best exact match on 8 kHz plus noise), then streams per server | SPEC 7 wants the cheapest model that passes section 12, but its after-readback gate needs the finished agent; the closest proxy is single-pass accuracy |
| 13 | 2026-12-23 | Cost inputs left open by 5: call length lognormal, mean 3 min, median 2 min; 20 GB off-server backup; 3 rented numbers on WhatsApp too | Long-tailed calls are the normal shape; WhatsApp needs a number per business and assuming an existing one is free would flatter the cost |
| 14 | 2026-12-23 | Sensitivity low/base/high. Safe calls: half, measured, double. Mean call: 1.5, 3, 5 min. Tokens per reply: 700+70, 1000+110, 1500+200 (60% of input cached). Replies a minute: 2.5, 3.5, 5. USD/INR: 88, 92.5, 100. Busiest hour: 10, 15, 20% of a day. Numbers: 1, 3, 10. Caching: 60%, 0 | Fixed before the model exists |
