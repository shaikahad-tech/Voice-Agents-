.PHONY: ingest queue cost-report backup serve models bench-numbers numbers-report test-call test lint bench-speech bench-speech-quick bench-speech-linux cost-model

# Fetches the speech models the first time (about 700 MB), then serves http://127.0.0.1:8700.
serve: models
	uv run python -m voice_agent

models:
	uv run python -m voice_agent.models

# The spoken-number gate: 800 simulated dialogues. Use a new SEED after any change to the capture code.
bench-numbers:
	uv run python -m tools.numbers_gate run --seed $(SEED)

numbers-report:
	uv run python -m tools.numbers_gate report --gate gate-640281 --gate-misses gate-772903-misses --first gate-260412 gate-780113 gate-905518

# Read a business's documents into its database: make ingest BUSINESS=mithila. Without BUSINESS, all of them.
ingest:
	@for b in $(or $(BUSINESS),$(basename $(notdir $(wildcard businesses/*.toml)))); do uv run python -m voice_agent.ingest $$b || exit 1; done

# Open tickets and callbacks: make queue BUSINESS=mithila
queue:
	uv run python -m tools.desk queue $(BUSINESS)

# What calls cost, from the records: make cost-report DAYS=30 RENT=0
cost-report:
	uv run python -m tools.cost_report --days $(or $(DAYS),30) --rent $(or $(RENT),0)

# Encrypted, and restored once as a test: make backup TO=/Volumes/disk/voice KEY=~/voice-backup.key
backup:
	uv run python -m tools.backup make "$(TO)" --key "$(KEY)"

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
# Files are copied into a volume, because Docker may not be allowed to read this folder.
bench-speech-linux:
	sh bench/linux.sh


cost-model:
	@uv run --offline python -m cost.model
