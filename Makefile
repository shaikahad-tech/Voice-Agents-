.PHONY: serve models bench-numbers numbers-report test-call test lint bench-speech bench-speech-quick bench-speech-linux cost-model

# Fetches the speech models the first time (about 700 MB), then serves http://127.0.0.1:8700.
serve: models
	uv run python -m voice_agent

models:
	uv run python -m voice_agent.models

# The spoken-number gate: 800 simulated dialogues. Use a new SEED after any change to the capture code.
bench-numbers:
	uv run python -m tools.numbers_gate run --seed $(SEED)

numbers-report:
	uv run python -m tools.numbers_gate report --gate gate-431977 --gate-misses gate-662018-misses --first gate-260412 gate-780113

# Needs `make serve` running in another terminal. Speaks to all three businesses and times the replies.
test-call:
	uv run python -m tools.caller --turns 10

# No keys, network or models needed.
test:
	uv run pytest -q -n 4

lint:
	uv run ruff check bench cost tests tools voice_agent

bench-speech:
	uv run python -m bench.run full

bench-speech-quick:
	uv run python -m bench.run quick

# Run after bench-speech: tests the chosen pair on Linux, where macOS matrix hardware cannot help.
bench-speech-linux:
	docker run --rm -v "$(CURDIR)":/work -v voice-era-venv:/venv -v voice-era-cache:/root/.cache -w /work -e UV_PROJECT_ENVIRONMENT=/venv \
		python:3.12-slim sh -c "pip install -q uv && uv run --frozen python -m bench.run linux"

cost-model:
	@uv run --offline python -m cost.model
