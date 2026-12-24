## Learned User Preferences

- Do hands-on steps yourself on the user's Mac instead of handing them over. Keep working through the remaining work without check-ins; if one item needs the user, note it and carry on with the rest. Asking before spending money or creating accounts still applies.
- For steps on websites, use the user's own Chrome, not the built-in browser pane.
- Use the installed Cursor skills and plugins where they fit the task.
- Keep call test runs small, about 5 calls each, to protect provider limits. Do not repeat a 40-call run without asking.
- Run heavy work, such as large accuracy tests and benchmarks, on the user's Kaggle instead of their Mac, which overheats. Keep only light work on the Mac.
- Use Kaggle's GPU whenever a job is faster on one, and say so when a job is not: speech models in PyTorch and any training gain from it, while the spoken-number gate stays on the same processor as the Mac, because its evidence rests on both giving the same text.
- Judge calls by how effective they are: the caller's problem gets solved, not just answered. Study examples of similar real calls online and apply what works.
- Improve the product in repeated rounds of test, fix and retest, with several dedicated subagents writing and choosing the prompts.
- Spend at most ₹20 on Sarvam speech unless the user raises the limit.

## Learned Workspace Facts

- To save or replace a provider key, have the user run `sh tools/set_key.sh` for Groq or `sh tools/set_key.sh sarvam` for Sarvam. It opens a pop-up and writes `.env`, so the key never goes through the chat.
- The GitHub repository is public, and the user wants it kept public. Check commits for keys, call records and personal details before a push, and push only when the user says so.
