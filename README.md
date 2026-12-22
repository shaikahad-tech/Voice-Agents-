# Voice support agent for Indian businesses

An English voice agent that answers customer calls for several businesses from one server. Speech recognition and the voice run on the server's own CPU. Only the language model is a paid service, and a local stand-in replaces it when you have no key.

**This project is not finished.** Web calls work. WhatsApp, phone, the knowledge base, support tools, and human handoff do not exist yet. [STATUS.md](STATUS.md) lists what is done, what was measured, and what is still open.

## Start a call on your machine

You need [uv](https://docs.astral.sh/uv/), about 3 GB of free disk space, and a microphone.

1. Start the server. The first start downloads the packages and about 700 MB of speech models.

	```bash
	make serve
	```

2. Wait for `ready on http://127.0.0.1:8700`, then open that address in a browser.
3. Choose a business, press **Start call**, and allow the microphone.
4. Wait for the opening line to finish, then speak.

Without a key, the stand-in repeats what you said. It proves that the call works. It says nothing about answer quality.

## Use the real language model

1. Create a free key at [console.groq.com](https://console.groq.com/keys).
2. Copy `.env.example` to `.env`, set `VOICE_LLM=groq`, and put your key in `GROQ_API_KEY`.
3. Restart `make serve`.

The free tier allows 100 requests a day, which is about 100 replies. `.env` is never committed.

## Commands

| Command | What it does |
|---|---|
| `make serve` | Downloads missing models, then runs the server |
| `make test` | Runs every test with stand-in speech and a stand-in language model |
| `make test-call` | Calls a running server, speaks, and times the replies from outside |
| `make bench-numbers SEED=n` | Runs the spoken-number gate with 800 simulated conversations. Use a new seed after any change to the capture code |
| `make cost-model` | Prints the cost per minute by channel and volume |
| `make bench-speech` | Compares speech models. It takes about two hours on an idle machine |
| `uv run python -m tools.live_llm` | Scores the real language model on the scenario suite. It needs a Groq key |

## Where things are

| Path | Contents |
|---|---|
| `voice_agent/` | The server. [ARCHITECTURE.md](ARCHITECTURE.md) explains the parts |
| `businesses/` | One file per business: name, facts, and order number length. The three here are fictional |
| `prompts/runtime/` | The live system prompt and every fixed line, as versioned files |
| `cost/` | Sourced prices, usage assumptions, and the cost model |
| `docs/evidence/` | Measured results, generated from raw data |
| `docs/licences.md` | Licence of every model, voice, and library |

## Before you use this with real callers

- Ask a lawyer about Indian telecom, call recording, and data protection rules. This project does not check them for you.
- Results in `docs/evidence/` marked SIMULATED come from synthetic voices or a laptop. They do not prove how the agent performs with your callers or on your server.
- `/api/session` hands out call tokens to anyone, so it works only when the server is bound to your own machine. A public server needs its own sign-in in front of it.
