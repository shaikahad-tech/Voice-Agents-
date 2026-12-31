#!/bin/sh
# Asks for a provider's key in a Mac pop-up and saves it in .env. The key is never printed.
# Run: sh tools/set_key.sh          for Groq
#      sh tools/set_key.sh sarvam   for Sarvam AI
#      sh tools/set_key.sh anthropic   for Claude (Anthropic)
cd "$(dirname "$0")/.." || exit 1
umask 077
case ${1:-groq} in
groq) who=Groq name=GROQ_API_KEY start=gsk_ ;;
sarvam) who=Sarvam name=SARVAM_API_KEY start=sk_ ;;
anthropic) who=Anthropic name=ANTHROPIC_API_KEY start=sk-ant- ;;
*) echo 'use: sh tools/set_key.sh [groq|sarvam|anthropic]'; exit 1 ;;
esac
why="Paste your NEW $who key here (Cmd+V), then click Save. It goes only into the .env file of your voice era project."
while :; do
	key=$(osascript - "$why" "voice era: $who key" <<'A'
on run argv
	activate
	return text returned of (display dialog (item 1 of argv) default answer "" with hidden answer with title (item 2 of argv) buttons {"Cancel", "Save"} default button "Save" cancel button "Cancel")
end run
A
	) || { echo 'Cancelled: nothing was saved.'; exit 1; }
	key=$(printf %s "$key" | tr -d '[:space:]')
	case $key in
	*[!A-Za-z0-9_-]*) why='That has unexpected characters in it. Copy the key again and paste it here.' ;;
	"$start"????????????????????*) break ;;
	*) why="That does not look like a $who key: it should start with $start. Copy the key again and paste it here." ;;
	esac
done
tmp=$(mktemp .env.XXXXXX) || exit 1
{ printf '%s=%s\n' "$name" "$key"; grep -v "^$name=" .env; } > "$tmp" && mv "$tmp" .env && echo 'Key saved.'
