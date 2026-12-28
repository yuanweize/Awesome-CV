#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
cd "$ROOT"
# Per-user settings are private; explicit process environment overrides them.
if [[ -f meta/career-db/runtime.json ]]; then
  runtime_config="$(python3 "$HERE/runtime_config.py" meta/career-db/runtime.json)"
  while IFS='=' read -r name value; do
    [[ -n "$name" ]] || continue
    if [[ -z "${!name+x}" ]]; then export "$name=$value"; fi
  done <<< "$runtime_config"
fi
MODEL="${CAREER_EMBEDDING_MODEL:-microsoft/harrier-oss-v1-0.6b}"
REV="${CAREER_EMBEDDING_REVISION:-f9b9dc8d367d443f2479d27aa5d8d2850c0774ee}"
RERANKER="${CAREER_RERANKER_MODEL:-Qwen/Qwen3-Reranker-0.6B}"
RERANK_REV="${CAREER_RERANKER_REVISION:-e61197ed45024b0ed8a2d74b80b4d909f1255473}"
if [[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]]; then
  DEFAULT_DEVICE=mps
else
  DEFAULT_DEVICE=cpu
fi
DEVICE="${CAREER_MODEL_DEVICE:-$DEFAULT_DEVICE}"
DISC_MODEL="${CAREER_DISCOVERY_EMBEDDING_MODEL:-$MODEL}"
DISC_REV="${CAREER_DISCOVERY_EMBEDDING_REVISION:-$REV}"
export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"
export HF_HUB_DISABLE_TELEMETRY=1
if [[ "${CAREER_REMOTE_ONLY:-0}" == 1 ]]; then
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
  case "${1:-help}" in
    setup|models|index|search|context|benchmark|discovery-index|discover|mcp|intake-index|intake-search)
      if [[ -z "${CAREER_EMBEDDING_URL:-}" || ( -z "${CAREER_RERANKER_URL:-}" && "${CAREER_DISABLE_RERANK:-0}" != 1 ) ]]; then
        echo "Remote-only mode requires configured inference endpoints; no local model fallback." >&2; exit 1
      fi ;;
  esac
fi

base_run() { uv run --no-project --python 3.12 --with-requirements "$HERE/requirements.txt" python "$@"; }
model_run() {
  if [[ -n "${CAREER_EMBEDDING_URL:-}" && ( -n "${CAREER_RERANKER_URL:-}" || "${CAREER_DISABLE_RERANK:-0}" == 1 ) ]]; then
    base_run "$@"
  else
    uv run --no-project --python 3.12 --with-requirements "$HERE/requirements-model.txt" python "$@"
  fi
}
db_up() {
  if [[ -n "${CAREER_DATABASE_URL:-}" ]]; then
    echo "Using explicitly configured database; not starting local Docker"
    return
  fi
  local endpoint
  endpoint="$(docker context inspect "$(docker context show)" --format '{{.Endpoints.docker.Host}}')"
  case "$endpoint" in unix://*|npipe://*) ;; *) echo "Refusing implicit remote Docker deployment; configure CAREER_DATABASE_URL explicitly" >&2; return 1;; esac
  umask 077
  mkdir -p meta/career-db
  chmod 700 meta/career-db
  if [[ ! -e meta/career-db/db_password ]]; then
    python3 -c 'import secrets; print(secrets.token_hex(32))' > meta/career-db/db_password
  fi
  chmod 600 meta/career-db/db_password
  docker compose -p awesome-cv-career -f "$HERE/compose.yaml" up -d --wait
}
models() {
  if [[ "${CAREER_REMOTE_ONLY:-0}" == 1 || -n "${CAREER_EMBEDDING_URL:-}" ]]; then
    echo "Inference is remote. No model downloads are permitted on this host. Use the inference host model management interface."
    return
  fi
  model_run -c 'from huggingface_hub import snapshot_download; import sys; snapshot_download(sys.argv[1],revision=sys.argv[2]); snapshot_download(sys.argv[3],revision=sys.argv[4]); print("Pinned model snapshots available")' "$MODEL" "$REV" "$RERANKER" "$RERANK_REV"
}
case "${1:-help}" in
  setup)
    shift
    db_up
    base_run "$HERE/import_profile.py"
    if [[ -z "${CAREER_EMBEDDING_URL:-}" ]]; then models; fi
    model_run "$HERE/retrieve.py" --model "$MODEL" --model-revision "$REV" --device "$DEVICE" index
    ;;
  onboard)
    shift
    if [[ ! -f meta/master_cv.yaml ]]; then ./cv init; fi
    db_up
    uv run --no-project --python 3.12 --with-requirements "$HERE/requirements-intake.txt" python "$HERE/intake.py" "$@"
    if [[ -n "${CAREER_EMBEDDING_URL:-}" ]]; then
      collection="career-inbox"
      args=("$@")
      for ((i=0;i<${#args[@]};i++)); do
        if [[ "${args[i]}" == --collection && $((i+1)) -lt ${#args[@]} ]]; then collection="${args[i+1]}"; fi
        if [[ "${args[i]}" == --collection=* ]]; then collection="${args[i]#--collection=}"; fi
      done
      if ! "$ROOT/cv" career intake-index --collection "$collection"; then
        echo "Sources were preserved. Embedding is pending; run ./cv career intake-index after fixing inference." >&2
      fi
    fi
    ;;
  db-up) shift; db_up ;;
  models) shift; models ;;
  import) shift; base_run "$HERE/import_profile.py" "$@" ;;
  index) shift; model_run "$HERE/retrieve.py" --model "$MODEL" --model-revision "$REV" --device "$DEVICE" index "$@" ;;
  search)
    shift
    if [[ "${CAREER_DISABLE_RERANK:-0}" == 1 ]]; then
      model_run "$HERE/retrieve.py" --model "$MODEL" --model-revision "$REV" --device "$DEVICE" search "$@"
    else
      model_run "$HERE/retrieve.py" --model "$MODEL" --model-revision "$REV" --device "$DEVICE" search --reranker-model "$RERANKER" --reranker-revision "$RERANK_REV" "$@"
    fi
    ;;
  context)
    shift
    model_run "$HERE/job_context.py" --model "$MODEL" --model-revision "$REV" --device "$DEVICE" --reranker-model "$RERANKER" --reranker-revision "$RERANK_REV" "$@"
    ;;
  benchmark)
    shift
    model_run "$HERE/benchmark.py" --model "$MODEL" --model-revision "$REV" --device "$DEVICE" "$@"
    ;;
  discovery-index) shift; model_run "$HERE/discovery.py" --model "$DISC_MODEL" --model-revision "$DISC_REV" --device "$DEVICE" index "$@" ;;
  discover) shift; model_run "$HERE/discovery.py" --model "$DISC_MODEL" --model-revision "$DISC_REV" --device "$DEVICE" search "$@" ;;
  mcp)
    shift
    if [[ -n "${CAREER_EMBEDDING_URL:-}" && ( -n "${CAREER_RERANKER_URL:-}" || "${CAREER_DISABLE_RERANK:-0}" == 1 ) ]]; then
      exec uv run --no-project --python 3.12 --with-requirements "$HERE/requirements-mcp.txt" python "$HERE/mcp_server.py"
    else
      exec uv run --no-project --python 3.12 --with-requirements "$HERE/requirements-mcp.txt" --with-requirements "$HERE/requirements-model.txt" python "$HERE/mcp_server.py"
    fi
    ;;
  intake-index)
    shift
    if [[ -n "${CAREER_EMBEDDING_URL:-}" ]]; then
      uv run --no-project --python 3.12 --with-requirements "$HERE/requirements-media.txt" python "$HERE/intake_index.py" --model "$DISC_MODEL" --model-revision "$DISC_REV" --device "$DEVICE" index "$@"
    else
      uv run --no-project --python 3.12 --with-requirements "$HERE/requirements-media.txt" --with-requirements "$HERE/requirements-model.txt" python "$HERE/intake_index.py" --model "$DISC_MODEL" --model-revision "$DISC_REV" --device "$DEVICE" index "$@"
    fi
    ;;
  intake-search) shift; model_run "$HERE/intake_index.py" --model "$DISC_MODEL" --model-revision "$DISC_REV" --device "$DEVICE" search "$@" ;;
  apply-profile) shift; base_run "$HERE/profile_proposal.py" "$@" ;;
  status) shift; base_run "$HERE/status.py" ;;
  test) shift; base_run "$HERE/test_retrieval.py" ;;
  help|-h|--help)
    cat <<'EOF'
Career knowledge engine (one PostgreSQL/pgvector architecture).
  ./cv career onboard /path/to/career-folder   Import source files for AI review; no manual YAML.
  ./cv career setup       Initialize local database, import, download models, index.
  ./cv career import      Stage a new source revision and discovery corpus.
  ./cv career index       Update embeddings for the current source revision.
  ./cv career search --query "..." --limit 5
  ./cv career context --jd job.md --requirements requirements.json --output meta/job-context.md
  ./cv career discovery-index   Index curated source evidence separately from claims.
  ./cv career discover --query "..."
  ./cv career intake-index   Index staged text and supported media.
  ./cv career intake-search --query "..."
  ./cv career mcp          Run career MCP over stdio; profile writes are proposals only.
  ./cv career apply-profile PROPOSAL_ID --owner-approved
  ./cv career status
  ./cv career benchmark --fixture private-benchmark.json [--reranker-revision PIN]
  ./cv career test
Set CAREER_DATABASE_URL to use the same schema and code against an explicitly authorized server.
The current YAML remains authoritative during the staged migration. Search candidates are not factual matches.
EOF
    ;;
  *) echo "Unknown career subcommand" >&2; exit 2 ;;
esac
