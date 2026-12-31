#!/bin/sh
# Kaveriya eval suite runner. The default is a DRY RUN: it parses and checks every scenario with Pipecat Evals' own
# loader and prints how many model requests a live run would make. It calls no model and opens no connection.
#
#   sh evals/run.sh                 dry run (the default; free)
#   sh evals/run.sh --smoke         start the bot with NO model and check the transport and the greeting (free)
#   sh evals/run.sh --live [opts]   the only way to call a model; prints the request estimate and asks first
#   sh evals/run.sh --score DIR     score a finished run (pass^3, end state, tool audit); free
#
# --live options:
#   --llm anthropic|groq|ollama   the agent's model (default anthropic, model claude-haiku-5-5; paid, needs the
#                                 owner's approval and ANTHROPIC_API_KEY). groq uses the owner's daily free quota.
#   --model NAME                  override the model name
#   --only NAME                   one scenario, e.g. kaveriya_routing/owner_call_mixer_regression
#   --repeat N                    runs per scenario (default 3, for pass^3)
#   --concurrency N               runs at once (default 2)
#   --yes                         skip the typed confirmation (still prints the estimate)
#
# The judge and the simulated caller are the Pipecat Evals defaults: a local Ollama serving gemma4:12b (~7.6 GB).
# It is not installed on the Mac and must not be pulled there: run --live on Kaggle (GPU), where
#   curl -fsSL https://ollama.com/install.sh | sh && (ollama serve &) && ollama pull gemma4:12b
# makes it available on localhost:11434. --live refuses to start without it.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY=python3
MANIFEST="$HERE/kaveriya/manifest.yaml"

mode=dry llm=anthropic model="" only="" repeat=3 concurrency=2 yes=0 score_dir=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry) mode=dry ;;
    --smoke) mode=smoke ;;
    --live) mode=live ;;
    --score) mode=score; score_dir="$2"; shift ;;
    --llm) llm="$2"; shift ;;
    --model) model="$2"; shift ;;
    --only) only="$2"; shift ;;
    --repeat) repeat="$2"; shift ;;
    --concurrency) concurrency="$2"; shift ;;
    --yes) yes=1 ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

# Run the harness from an empty folder, so its .env lookup (it walks up from the working directory) finds nothing
# on a dry or smoke run. A live run is started from the project, where the owner's .env holds the keys.
SCRATCH=$(mktemp -d "${TMPDIR:-/tmp}/kaveriya-evals.XXXXXX")
trap 'rm -rf "$SCRATCH"' EXIT

case "$mode" in
  dry)
    cd "$SCRATCH" && "$PY" "$HERE/check.py" validate --manifest "$MANIFEST"
    echo "dry run: no model was called. Add --smoke for a free wiring check, or --live to run for real."
    ;;

  smoke)
    cd "$SCRATCH"
    name="smoke-$(date +%Y%m%d_%H%M%S)"
    EVAL_AGENT_LLM=none "$PY" "$HERE/suite.py" "$HERE/kaveriya/manifest.smoke.yaml" --name "$name" || true
    if grep -q '"passed": true' "$HERE/runs/$name/results.jsonl" 2>/dev/null &&
       grep -h '^EVAL_END_STATE ' "$HERE/runs/$name/logs/"*caller_turn*.log 2>/dev/null | grep -q '"caller_turns": 1,'; then
      echo "smoke: PASS (bot started, the greeting reached the harness, a caller turn reached the gate, the end state was reported; no model was called)"
    else
      echo "smoke: FAIL, see $HERE/runs/$name/" >&2; exit 1
    fi
    ;;

  live)
    case "$llm" in anthropic|groq|ollama) ;; *) echo "--llm must be anthropic, groq or ollama" >&2; exit 2 ;; esac
    if ! curl -fsS -m 3 http://localhost:11434/api/tags 2>/dev/null | grep -q 'gemma4:12b'; then
      echo "no local Ollama with gemma4:12b on localhost:11434: the judge and the simulated caller need it." >&2
      echo "Run --live on Kaggle (see --help). Nothing was called." >&2
      exit 3
    fi
    (cd "$SCRATCH" && "$PY" "$HERE/check.py" validate --manifest "$MANIFEST") | sed -n '/^[0-9]* scenarios:/,$p'
    echo
    echo "LIVE RUN: agent model = $llm${model:+ ($model)}, repeat $repeat, ${only:-all scenarios}."
    [ "$repeat" = 3 ] || echo "(the estimate above is for x3; scale it by $repeat/3)"
    [ -n "$only" ] && echo "(--only runs one scenario: about 1/46 of the estimate)"
    if [ "$yes" != 1 ]; then
      printf 'Type yes to spend these requests: '
      read -r answer
      [ "$answer" = yes ] || { echo "stopped, nothing was called"; exit 1; }
    fi
    name="live-$llm-$(date +%Y%m%d_%H%M%S)"
    cd "$ROOT"
    set -- "$MANIFEST" --name "$name" --repeat "$repeat" --concurrency "$concurrency"
    [ -n "$only" ] && set -- "$@" --scenario "$only"
    # The owner's .env (ANTHROPIC_API_KEY or GROQ_API_KEY) reaches the bot through the Pipecat runner's own
    # load_dotenv; this script never reads it.
    EVAL_AGENT_LLM="$llm" EVAL_AGENT_MODEL="$model" VOICE_FLOW=agent "$PY" "$HERE/suite.py" "$@" || true
    "$PY" "$HERE/check.py" score "$HERE/runs/$name" --manifest "$MANIFEST"
    ;;

  score)
    cd "$SCRATCH" && "$PY" "$HERE/check.py" score "$score_dir" --manifest "$MANIFEST"
    ;;
esac
