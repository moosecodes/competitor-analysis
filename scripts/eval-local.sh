#!/usr/bin/env bash
# The report evals on this machine's Ollama, at no cost (make eval-local, make eval-local-baseline).
#
#   scripts/eval-local.sh run [case,case,…]   compare with evals/baseline.local.json
#   scripts/eval-local.sh baseline            every case; writes evals/baseline.local.json
#
# Every model setting is set here, whatever .env says, so no call goes to a paid API: the
# writer and both checkers on LOCAL_MODEL, the judge on LOCAL_JUDGE (another model family, so
# it stays independent of the checkers), embeddings on LOCAL_EMBEDDING. Search and lookups are
# replayed from the saved cases, as in every eval run. Ollama's default context (4096 tokens)
# cuts the prompts short, so each model runs as a 32k copy (<name>-32k), made here if missing.
#
# The local baseline is gpt-oss's, not production's: evals/baseline.json (OpenAI) is never
# touched. Compare local runs with local runs; a paid run is still the check of production.
set -euo pipefail

mode="${1:-run}"
cases="${2:-}"
model_base="${LOCAL_MODEL_BASE:-gpt-oss:20b}"
judge_base="${LOCAL_JUDGE_BASE:-qwen3:14b}"
embedding="${LOCAL_EMBEDDING:-nomic-embed-text}"
model="${LOCAL_MODEL:-gpt-oss-32k}"
judge="${LOCAL_JUDGE:-qwen3-14b-32k}"
ollama_url="${OLLAMA_URL:-http://localhost:11434}"
baseline="evals/baseline.local.json"

cd "$(dirname "$0")/.."

if ! curl -sf "$ollama_url/api/version" >/dev/null; then
  echo "Ollama isn't running at $ollama_url: open the Ollama app (or run ollama serve)." >&2
  exit 1
fi

have() { ollama list | awk 'NR > 1 {print $1}' | grep -qx "$1\(:latest\)\?"; }

for base in "$model_base" "$judge_base" "$embedding"; do
  if ! have "$base"; then
    echo "Missing the model $base: ollama pull $base" >&2
    exit 1
  fi
done

# A 32k-context copy of a model: the same weights, no download.
ensure_32k() {
  local name="$1" base="$2"
  have "$name" && return
  echo "Making $name ($base with a 32k context)…"
  local file
  file="$(mktemp)"
  printf 'FROM %s\nPARAMETER num_ctx 32768\n' "$base" >"$file"
  ollama create "$name" -f "$file" >/dev/null
  rm -f "$file"
}
ensure_32k "$model" "$model_base"
ensure_32k "$judge" "$judge_base"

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

echo "Local evals: $model writes and checks, $judge judges, $embedding embeds (Ollama at $ollama_url)."
cd backend
exec uv run python -m evals.run "${args[@]}"
