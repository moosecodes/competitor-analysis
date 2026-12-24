#!/usr/bin/env bash
# The report evals on this machine's Ollama, at no cost (make eval-local, make eval-local-baseline).
#
#   scripts/eval-local.sh run [case,case,…]   compare with evals/baseline.local.json
#   scripts/eval-local.sh baseline            every case; writes evals/baseline.local.json
#
# The models: LOCAL_MODEL (the writer and both checkers), LOCAL_JUDGE and LOCAL_EMBEDDING, if
# set; else .env's LLM_MODEL, JUDGE_MODEL and EMBEDDING_MODEL, when .env points at Ollama
# (OPENAI_BASE_URL on port 11434); else gpt-oss, Qwen3 14B and nomic-embed-text. Whatever .env
# says, every call goes to Ollama, so none reaches a paid API. The judge should be another model
# family from the writer's, so it stays independent of the checkers. Search and lookups are
# replayed from the saved cases, as in every eval run. Ollama's default context (4096 tokens)
# cuts the prompts short, so each model must run with num_ctx of at least 32768: a missing
# <base>-32k copy (e.g. gemma4-26b-32k of gemma4:26b) is made here, from a base that's pulled.
#
# The local baseline is the local models', not production's: evals/baseline.json (OpenAI) is
# never touched. Compare local runs with local runs; a paid run is still the check of production.
set -euo pipefail

mode="${1:-run}"
cases="${2:-}"
ollama_url="${OLLAMA_URL:-http://localhost:11434}"
baseline="evals/baseline.local.json"
min_ctx=32768

cd "$(dirname "$0")/.."

# A setting's value in .env: its last line, as the app reads it (later lines win).
env_value() {
  [ -f .env ] || return 0
  grep -E "^$1=" .env | tail -1 | cut -d= -f2- | sed -e 's/[[:space:]]*#.*$//' -e 's/^["'\'']//' -e 's/["'\'']$//' || true
}

env_model="" env_judge="" env_embedding=""
# Read whole before matching: with pipefail, grep -q quitting early could fail the pipeline.
base_url="$(env_value OPENAI_BASE_URL)"
if grep -qE '(localhost|127\.0\.0\.1):11434' <<<"$base_url"; then
  env_model="$(env_value LLM_MODEL)"
  env_judge="$(env_value JUDGE_MODEL)"
  env_embedding="$(env_value EMBEDDING_MODEL)"
  from=".env"
else
  from="the defaults (.env isn't on Ollama)"
fi
model="${LOCAL_MODEL:-${env_model:-gpt-oss-32k}}"
judge="${LOCAL_JUDGE:-${env_judge:-qwen3-14b-32k}}"
embedding="${LOCAL_EMBEDDING:-${env_embedding:-nomic-embed-text}}"

if ! curl -sf "$ollama_url/api/version" >/dev/null; then
  echo "Ollama isn't running at $ollama_url: open the Ollama app (or run ollama serve)." >&2
  exit 1
fi

# The model names compared literally (a "." in a name is not a pattern), from the whole list.
have() {
  local names
  names="$(ollama list | awk 'NR > 1 {print $1}')"
  grep -qxF -e "$1" -e "$1:latest" <<<"$names"
}

# A model with a context of at least min_ctx: as it is, or a <base>-32k copy made from its base
# (gemma4-26b-32k from gemma4:26b, gpt-oss-32k from gpt-oss), the same weights, no download.
ensure_context() {
  local name="$1"
  if have "$name"; then
    local ctx
    ctx="$(ollama show --parameters "$name" 2>/dev/null | awk '$1 == "num_ctx" {print $2}')"
    if [ -z "$ctx" ] || [ "$ctx" -lt "$min_ctx" ]; then
      echo "$name runs with a context of ${ctx:-4096} tokens, which cuts the prompts short: give it" >&2
      echo "num_ctx $min_ctx (or name a <base>-32k model, which this script makes)." >&2
      exit 1
    fi
    return
  fi
  local stem="${name%-32k}" base=""
  if [ "$stem" = "$name" ]; then
    echo "Missing the model $name: ollama pull $name" >&2
    exit 1
  fi
  local guess="${stem%-*}:${stem##*-}"
  if [ "$stem" != "${stem%-*}" ] && have "$guess"; then
    base="$guess"
  elif have "$stem"; then
    base="$stem"
  else
    echo "Missing $name and its base: ollama pull $guess (or $stem)" >&2
    exit 1
  fi
  echo "Making $name ($base with a ${min_ctx}-token context)…"
  local file
  file="$(mktemp)"
  printf 'FROM %s\nPARAMETER num_ctx %s\n' "$base" "$min_ctx" >"$file"
  ollama create "$name" -f "$file" >/dev/null
  rm -f "$file"
}
ensure_context "$model"
ensure_context "$judge"
if ! have "$embedding"; then
  echo "Missing the model $embedding: ollama pull $embedding" >&2
  exit 1
fi
if [ "$model" = "$judge" ]; then
  echo "Warning: the judge is the writer's model ($model), so judged precision isn't independent." >&2
fi

args=(--live --baseline "$baseline")
case "$mode" in
  run)
    [ -n "$cases" ] && args+=(--cases "$cases")
    ;;
  baseline)
    if [ -n "$cases" ]; then
      echo "The baseline is set from every case: leave CASES empty." >&2
      exit 1
    fi
    args+=(--update-baseline)
    # A complete run that's worse than the current local baseline is refused unless accepted.
    if [ "${ACCEPT_REGRESSION:-}" = 1 ]; then args+=(--accept-regression); fi
    ;;
  *)
    echo "Usage: scripts/eval-local.sh run [case,case,…] | baseline" >&2
    exit 1
    ;;
esac

export OPENAI_BASE_URL="$ollama_url/v1"
export OPENAI_API_KEY="ollama"  # Ollama ignores it; your OpenAI key stays out of local runs
export LLM_MODEL="$model"
export EMBEDDING_MODEL="$embedding"
export JUDGE_MODEL="$judge"
export WRITER_MODEL="" FACT_CHECK_MODEL="" SECOND_CHECK_MODEL="" ARTICLE_MODEL=""
export LLM_TEMPERATURE=""
export EVAL_CONCURRENCY="${EVAL_CONCURRENCY:-1}"  # one model on one machine: one case at a time

echo "Local evals, models from $from: $model writes and checks, $judge judges, $embedding embeds."
cd backend
exec uv run python -m evals.run "${args[@]}"
