.PHONY: test lint bench-speech bench-speech-quick bench-speech-linux cost-model

test:
	uv run pytest -q

lint:
	uv run ruff check bench cost tests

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
