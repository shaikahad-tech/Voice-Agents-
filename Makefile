.PHONY: serve test-call test lint bench-speech bench-speech-quick bench-speech-linux cost-model

serve:
	uv run python -m voice_agent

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
