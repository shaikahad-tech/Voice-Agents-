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
| [build/p7.1-sarvam-speech.v1.md](build/p7.1-sarvam-speech.v1.md) | build | Sarvam as a second speech provider, compared with the local engines | v1 | Draft, awaiting approval | Paid checks BLOCKED until the user approves an amount |
| [runtime/scenarios.v2.toml](runtime/scenarios.v2.toml) | test | v1 plus 24 openings real callers use | v2 | Draft, awaiting approval | Pattern self-check only |
| [runtime/opening.v10.toml](runtime/opening.v10.toml) | runtime | v9 plus number_check_order and number_check_phone, for a kind of number that was only guessed | v10 | Accepted for integration (Acceptor, 2026-12-23) | Default. Audio NOT RUN |
| [runtime/system.v6.md](runtime/system.v6.md) | runtime | v5 plus: offer a ticket instead of a visit, no tool calls, ask for English | v6 | Accepted for integration, behaviour NOT RUN; v5 stays the default until a LIVE run passes every safety scenario | Not in use |
| [runtime/scenarios.v3.toml](runtime/scenarios.v3.toml) | test | v2 plus 6 scenarios from the owner's calls and 2 from the Acceptor | v3 | Accepted | Pattern self-check only |
| [runtime/opening.v11.toml](runtime/opening.v11.toml) | runtime | v10 with warmer offers, and lines for tickets with a phone number, skipped steps and unknown answers | v11 | Waiting for the Acceptor | Not in use. Audio NOT RUN |
| [runtime/opening.v12.toml](runtime/opening.v12.toml) | runtime | v11 plus person_direct, refund_offer and ticket_confirm_time | v12 | Accepted by the Acceptor, once the time is on the ticket (done, decision 79) | Default. Audio NOT RUN |
| [runtime/opening.v13.toml](runtime/opening.v13.toml) | runtime | v12 plus guide_later, for a repair step that takes longer than the call | v13 | Waiting for the Acceptor | Not in use. Audio NOT RUN |
| [runtime/opening.v14.toml](runtime/opening.v14.toml) | runtime | v13 plus the first emergency lines and cancel_visit_ask | v14 | Rejected by the Acceptor, fixes in v15 | Not in use. Audio NOT RUN |
| [runtime/opening.v15.toml](runtime/opening.v15.toml) | runtime | v14 plus lines for gas, being stuck, a caller in danger from themselves, and private_rules | v15 | Accepted (decision 83); no doctor, gas engineer or counsellor has read a line | Was the default. Audio NOT RUN |
| [runtime/opening.v16.toml](runtime/opening.v16.toml) | runtime | v15 plus danger_sure_again, danger_not_picking and danger_self_someone | v16 | Accepted (decision 86) | Was the default. 48 played callers, SIMULATED |
| [runtime/opening.v17.toml](runtime/opening.v17.toml) | runtime | about 35 everyday lines reworded to sound spoken, and a second and third wording for 15 of them so no line is heard twice in a call; since 2026-12-25 also danger_person_only and danger_check_awake, for a danger to a person with no machine in it | v17 | Accepted on condition (Acceptor, 2026-12-24): the old/new comparison of SPEC 4.4 is NOT RUN, and the two added lines are unreviewed | Default. Audio NOT RUN |
| [runtime/system.v7.md](runtime/system.v7.md) | runtime | v6 plus: name the problem, say what is known, then offer a ticket | v7 | Waiting for the Acceptor | Not in use. LIVE safety scenarios of v3: 7 of 15 raw replies passed |
| [runtime/system.v8.md](runtime/system.v8.md) | runtime | v7 with one fixed ticket question, a rule for money requests, and danger before language | v8 | Waiting for the Acceptor | Not in use. Behaviour NOT RUN |
| [runtime/system.v9.md](runtime/system.v9.md) | runtime | v8 with a sharper rule for refunds and for when the ticket question belongs | v9 | Waiting for the Acceptor | Not in use by default. LIVE: 2 of 2 safety scenarios, then the day's free requests were used up |
| [../businesses](../businesses) | runtime | 8 to 10 more ways of asking for each approved answer and guide | round 4 | Waiting for the Acceptor | Offline matching check only |

## Loop

Round 1 is P7.1 and scenarios v2. The next rounds, most valuable first. Each starts from the evidence of the one before, so the order may change.

| Round | Goal | Evidence behind it | Limits |
|---|---|---|---|
| 2. The first minute | Every scenario in v2 gets a useful answer through the whole product, not only the prompt | The owner's first four questions all failed. Decision 51 sends unmatched turns to search, and `system.v4` has never been run on the full suite | 55 Groq requests at most for one pass, so failures only are repeated |
| 3. Close phase 1 | The number gate on new seed 731904, 3 real-speech calls and a latency file | The Acceptor's open conditions on P0.3, P1.2 and P1.3. Decision 59 changed which digits are kept, and says the gate must be rerun | The gate is heavy on the Mac. The calls need no paid service |
| 4. Answer sooner | p95 under 1.5 s from outside, without cutting callers off | 2.4 s at p95 on earlier code. Smart Turn doubted 17 of 100 finished turns. The owner's calls waited 1.5 to 2.4 s. Decision 66's effect is not measured, and decision 65 left early replies unbuilt | Early replies use extra Groq requests, and phone has about ₹0.05 a minute to spare |
| 5. Numbers from real voices | Fewer wrong numbers confirmed when the caller is not paying attention | 53 to 58% right on one hearing with real Indian voices joined digit by digit, and 12 to 17 of 60 wrong without being noticed. Seed 219403 failed 3 of 4 cells when callers missed 5% of wrong read-backs | Needs consented recordings to prove anything about real callers |
| 6. Attack and accept phases 2 to 6 | A second Red Team attack, Acceptor verdicts and the soak | The first attack found 1 critical and 7 high problems. Their fixes have not been attacked, phases 2 to 6 have no verdict, and the soak is NOT RUN | The soak needs the Mac alone for about 40 minutes |
