# Runbook

For the person who runs the server. The Mac is the host for now (decision 48).

## Every day

1. Open [the metrics page](http://127.0.0.1:8700/metrics) and look at **Alerts now**.
2. List what callers asked for, and act on it. Nobody is called automatically.

	```bash
	make queue BUSINESS=mithila
	```

3. Close each request once it is done: `uv run python -m tools.desk done mithila 1001`.

**Nobody is told when something breaks.** Alerts appear only on the metrics page and in the log.

## When something breaks

| What you see | What callers hear | What to do |
|---|---|---|
| `LLM breaker` open | Answers from code still work; other questions get a callback offer | Check Groq's status and your limits. It tries again by itself |
| `speech workers` below full | Fewer calls are let in | Workers restart by themselves. If one keeps dying, restart the server |
| `near capacity`, or refused calls | "All our lines are busy", then a callback by keypad | Expected at busy times. More calls need another server |
| `disk` low | Nothing yet | Free some space. Below 2 GB, records may be lost |
| `records dropped` | Nothing | The disk is too slow or full |
| `capacity unknown` | Only one call at a time is let in | Run `make bench-speech` on this machine |
| `a phone call may still be open at the provider` | Nothing | End the call in Plivo's console. An open call costs money |
| `/health` does not answer | Calls fail | Restart the server, then read `data/server.log` |

## Restart

Press Ctrl-C once, or send SIGTERM. New calls are refused, and active calls get 60 seconds to finish.

## Go back to an earlier prompt

Set `VOICE_PROMPT_VERSION` or `VOICE_OPENING_VERSION` in `.env`, then restart. Prompts before v4 and openings before v6 switch off knowledge, tickets and lookups.

## Change what the agent knows

1. Edit `businesses/<id>.toml` for approved answers, guides and hours, or the files in `knowledge/<id>/`.
2. Run `make ingest BUSINESS=<id>`. Text that gives the assistant orders is held back and listed.
3. Restart the server if you changed the business file.

## Backups

1. Make a key once: `uv run python -m tools.backup key ~/voice-backup.key`. Copy it somewhere that is not this Mac and not the backup folder. **If it is lost, no backup can be opened.**
2. Back up to a disk or synced folder: `make backup TO=/Volumes/disk/voice KEY=~/voice-backup.key`. Each backup is restored once as a test, and the newest 14 are kept.
3. To restore, stop the server and restore into a new folder: `uv run python -m tools.backup restore FILE NEW_FOLDER --key KEY`. Check the counts, then move its `business` folder and `turns.jsonl` into `data/`.

A backup on this Mac alone does not protect against losing the Mac. Backups are not scheduled yet.

## What is kept, and for how long

| Data | Days |
|---|---|
| What callers and the agent said | 30 (`VOICE_KEEP_DAYS`) |
| Tickets | 180 |
| Callbacks | 90 |
| Lookups and writes | 30 |
| Failed identity checks | 2 |

Deleted data stays in older backups until they are replaced. Audio is not recorded.

## Start by itself

`deploy/voice-agent.plist` starts the server at login and restarts it. It is not installed. macOS may stop a background service from reading the Downloads folder, so move the project elsewhere first. Replace `FOLDER` and `UV` in the file, copy it to `~/Library/LaunchAgents/local.voice-agent.plist`, then run:

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.voice-agent.plist
```

## Limits of a laptop as the server

- Closing the lid ends every call. So do a macOS update, a power cut and lost Wi-Fi.
- It starts only after someone logs in.
- A MacBook Air has no fan, so hours of calls may slow it down. This has not been measured.
