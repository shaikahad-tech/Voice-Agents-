#!/bin/sh
# Asks for a Groq key in a Mac pop-up and saves it in .env. The key is never printed. Run: sh tools/set_key.sh
cd "$(dirname "$0")/.." || exit 1
umask 077
why='Paste your NEW Groq key here (Cmd+V), then click Save. It goes only into the .env file of your voice era project.'
while :; do
	key=$(osascript - "$why" <<'A'
on run argv
	activate
	return text returned of (display dialog (item 1 of argv) default answer "" with hidden answer with title "voice era: Groq key" buttons {"Cancel", "Save"} default button "Save" cancel button "Cancel")
end run
A
	) || { echo 'Cancelled: nothing was saved.'; exit 1; }
	key=$(printf %s "$key" | tr -d '[:space:]')
	case $key in
	*[!A-Za-z0-9_]*) why='That has unexpected characters in it. Copy the key in Groq again and paste it here.' ;;
	gsk_????????????????????*) break ;;
	*) why='That does not look like a Groq key: it should start with gsk_. Copy the key in Groq again and paste it here.' ;;
	esac
done
tmp=$(mktemp .env.XXXXXX) || exit 1
{ printf 'GROQ_API_KEY=%s\n' "$key"; grep -v '^GROQ_API_KEY=' .env; } > "$tmp" && mv "$tmp" .env && echo 'Key saved.'
