## Learned User Preferences

- Do hands-on steps yourself on the user's Mac instead of handing them over. Keep working through the remaining work without check-ins; if one item needs the user, note it and carry on with the rest. Asking before spending money or creating accounts still applies.
- For steps on websites, use the user's own Chrome, not the built-in browser pane.
- Use the installed Cursor skills and plugins where they fit the task.
- Keep call test runs small, about 5 calls each, to protect provider limits. Do not repeat a 40-call run without asking.
- Run heavy work, such as large accuracy tests and benchmarks, on the user's Kaggle instead of their Mac, which overheats. Keep only light work on the Mac.
- Use Kaggle's GPU whenever a job is faster on one, and say so when a job is not: speech models in PyTorch and any training gain from it, while the spoken-number gate stays on the same processor as the Mac, because its evidence rests on both giving the same text.
- Judge calls by how effective they are: the caller's problem gets solved, not just answered. Study examples of similar real calls online and apply what works.
- Improve the product in repeated rounds of test, fix and retest, with a swarm of dedicated auto-looping subagents, one per business or task, writing and choosing the prompts; run them in parallel to finish faster.
- Spend at most ₹20 on Sarvam speech unless the user raises the limit.
- Keep going until the whole product works, not just until tests pass: voices that sound smart and smooth like a person, with live support.
- Leave part of Groq's 100 free requests a day for the user's own calls, and ask before moving to a paid key.
- When a push is due, hand it to a separate subagent that does nothing but push, so the agents still editing files are not disturbed.

## Learned Workspace Facts

- To save or replace a provider key, have the user run `sh tools/set_key.sh` for Groq or `sh tools/set_key.sh sarvam` for Sarvam. It opens a pop-up and writes `.env`, so the key never goes through the chat.
- The GitHub repository is public, and the user wants it kept public. Check commits for keys, call records and personal details before a push, and push only when the user says so. Enumerate every blob the commits introduce and read each from git's object store rather than trusting the net diff, which hides a file added and then deleted inside the range.
- Each business is a `businesses/<name>.toml` with its fact sheet in `training/<name>/facts.md` and its trained intent model at `businesses/<name>.intents.npz`; the pipeline covers restaurant, hospital and tech-support businesses alongside the appliance-repair one.
- Keep training and test material in separate hands: an agent writing a business's `test_*.jsonl` must not read that business's `train_*.jsonl`, and sealed sets are scored once.
- `~/.gitconfig` sends the GitHub credential helper to the real `gh` at `~/bin/gh auth git-credential`, for `github.com` and `gist.github.com` both, so pushes authenticate on their own; the empty `helper =` line above each entry is a deliberate reset and must stay. The pre-fix file is kept beside it as `~/.gitconfig.bak-20261225`.
- The Lead may not wave through a loosened safety, privacy or truthfulness guard. When fixing a fault needs one, name the loosening and its measurement in `DECISIONS.md` and hand it to the Acceptor.
- `tools/kaggle_job.py` bundles the working tree. A Kaggle job that needs a fixed commit must bundle with `git archive` instead when other agents are editing the tree, so the run tests that commit and not a moving copy.
- The owner rejected the regex-driven call design and wants the agent rebuilt the way production voice agents are built: an LLM with tools, and code that validates and commits each action. `REBUILD_PROMPT.md` and `docs/research/2026-12-31-how-experts-build-voice-agents.md` now guide the call-flow design in place of `SPEC.md`'s; SPEC's safety, privacy and honesty rules still hold.
