# Career Intelligence Engine (staged migration)

One PostgreSQL/pgvector architecture for local Docker or a user-controlled server.
The same Python engine, schema and retrieval policy operate in either location. No
second database backend or external embedding API is required.

## Boundaries

The current 3.x YAML remains the write authority until transactional database
editing, export parity, backup/restore, all existing consumer migration and
independent acceptance are complete. The PostgreSQL revision retains the exact
original YAML bytes and parsed JSONB, normalized claims/evidence/roles, many-to-many
relations, and a versioned source asset catalog. Text sources are copied exactly;
binary assets retain file references and SHA-256, not extracted content. Import is
transactional and idempotent. Do not remove the original sources.

Only the existing eligible, verified/self-reported claims can enter the recruiter
candidate pool. Evidence discovery, historical applications, source repositories,
planned work, and excluded claims are never promoted by similarity. Keep approved
Golden Packs, artifact hashes, contact redaction, and claim scope policies intact.

## Setup

Requirements: uv, Python 3.12, and either Docker Compose for a local database or an
explicit authorized `CAREER_DATABASE_URL`. The default Compose database publishes
only on localhost, with a generated ignored password file and persistent volume.
Inference may run locally for standalone installations or through a configured
remote provider. Remote-only controllers require an authorized inference tunnel and
do not install or load model weights. The private runtime configuration and host
details are intentionally excluded from the public repository.

```bash
./cv career setup
./cv career status
./cv career import
./cv career index
./cv career discovery-index
./cv career search --query "Industrial automation commissioning" --limit 5
./cv career discover --query "PCB design evidence" --limit 5
./cv career test
```

`./cv career status` checks the current database revision and pgvector index, then
verifies configured remote provider reachability and model identity without loading
model weights. It exits nonzero when a required remote provider is unavailable.
Remote requests retry brief connection refusal/reset failures up to three times with
short backoff. A longer outage is reported to the caller. Remote-only mode never
switches to a local or different model. Search requests also retain strict model and
response identity checks.

Search uses exact pgvector cosine ranking, multilingual BM25, reciprocal rank fusion,
then a pinned cross-encoder and rank fusion. The new retrieval path searches all
eligible role families before existing direct/adjacent governance; candidate rankings
are not verified matches. Discovery is a separate access policy in the same database,
not a separate database. It indexes curated evidence Markdown and reviewed project
discovery records, not all private history or all binary content. Refresh import and
indexes whenever source files change; a changed master revision fails closed.

## Requirement-level context

Have the drafting agent extract a reviewed JSON array of atomic requirements from
the original JD. Do not put unsupported skill assumptions into requirements. Then:

```bash
./cv career context --jd job.md --requirements requirements.json \
  --role systems --output meta/job-context.md
```

The exporter returns the existing governed Markdown context plus a requirement-level
semantic candidate matrix, source revision and model identities. The agent must
independently determine direct, adjacent, gap or unknown from actual claim statements
and boundaries, and use only permitted claim IDs. Similarity and cross-encoder scores
are not competency percentages. Keep the existing application-manifest audit and
approved Golden Pack workflow. The legacy `./cv context` is unchanged by default;
do not silently switch production or bypass validation.

## Evaluation and maintenance

One possible configuration uses Qwen3 Embedding 8B Q8 for claim retrieval,
EmbeddingGemma 2 BF16 for multimodal discovery and Qwen3 Reranker 0.6B
for reranking through loopback tunnels. Earlier Harrier, Qwen 4B and
hybrid reports are retained as historical comparisons. None is a universal optimum.
Alternative pinned compatible models require model-specific prompt/pooling checks,
resource and latency measurement, and independently reviewed relevance labels.

```bash
python3 integrations/career-db/build_historical_benchmark.py \
  --output meta/career-db/benchmark-historical-fixture.json
./cv career benchmark --fixture meta/career-db/benchmark-historical-fixture.json \
  --reranker-revision e61197ed45024b0ed8a2d74b80b4d909f1255473 \
  --output meta/career-db/benchmark-historical.json
```

Historical mappings are retrospective labels, not independent gold truth. Preserve
held-out job families and user-reviewed labels, test missing skills and negation,
and measure recall, MRR, nDCG and false-positive factual assertions separately.
Run legacy unit tests, privacy checks and strict master/manifest/Golden checks.
Before canonical cutover implement database write transactions, export/restore,
incremental change tracking, independent benchmark gates and MCP/Dify adapters.
No actual private data or model weights belong in the public Git repository.

## Folder-first onboarding and MCP (2026-12-07 update)

For a new user, place old CVs, transcripts, certificates, project reports,
screenshots, public portfolio exports and other career-relevant documents in a
dedicated folder. Do not point the importer at the entire home directory. The
agent performs schema serialization; the user need not edit YAML manually.

```bash
./cv career onboard /path/to/career-folder
./cv career intake-index
./cv career mcp
```

If a remote inference provider is already configured, onboarding also runs the intake index. Otherwise indexing can be run after configuring inference.

The importer creates a private intake collection, stores source bytes once by
SHA-256, records extraction status, and extracts common text/PDF/DOCX/XLSX
formats. Images and audio can be indexed through a validated native multimodal
provider. Video uses sampled frames and segmented audio through ffmpeg, not a
claim that the runtime performs native full-video embedding. Scanned PDFs are rendered to page images for semantic retrieval; OCR and exact
text extraction remain separate review items. Unsupported formats, oversized media,
parser errors and incomplete extraction are reported. The synthetic acceptance test
covered text, PDF page, image, audio and sampled video frames/audio. PDF page-image
indexing currently caps a single source at 100 pages, and video/audio preprocessing
is bounded to the first 300 seconds; longer sources require explicit segmentation. No file is silently promoted to career fact.

Configure the MCP host to launch the project's `cv career mcp` over stdio:

```json
{
  "mcpServers": {
    "career-knowledge": {
      "command": "/absolute/path/to/Awesome-CV/cv",
      "args": ["career", "mcp"]
    }
  }
}
```

A new-user agent calls `career_status`, `list_intake`, `read_intake` (or
`search_intake`), then `profile_template` and `propose_profile` to stage the
structured profile. It asks for missing mandatory facts and presents a concise
review. Structural validation is not fact verification. After the owner
explicitly approves the exact proposal, the operator runs
`./cv career apply-profile PROPOSAL_ID --owner-approved`, followed by
`./cv career index`. A changed base revision is rejected; the old profile is
backed up and the import is verified. Full database-native write authority and
independent backup/restore acceptance are still migration work.

Applying a reviewed proposal locks its database row and imports the new
revision plus the `applied` state in one PostgreSQL transaction. A private,
fsynced recovery journal records only the proposal ID and base/target hashes
before the YAML is replaced. On restart or the next apply operation, recovery
checks the committed proposal state and either restores the prior YAML or
retains the committed version. Unknown or externally changed states fail closed
and keep the journal for manual review. PostgreSQL and the filesystem still do
not share a distributed transaction, so this is a recoverable two-resource
protocol rather than strict atomic commit. Database-native canonical writes,
export parity, migration, backup/restore and consumer cutover remain open.

For a real vacancy, the drafting agent calls `job_context` once with the complete
JD and atomic requirements, including gaps. It uses `get_claim` for genuinely
necessary evidence details, interprets scope and boundaries, and preserves the
existing Pack/manifest/PDF process. MCP returns candidates, not a generated CV
or verified competency score.

### Remote inference

Configure ignored `meta/career-db/runtime.json` or explicit environment
variables. For example, an Ollama service reached through an authorized loopback
SSH tunnel can provide a text model and a full multimodal model in separate
embedding spaces of the same PostgreSQL database:

```json
{
  "CAREER_EMBEDDING_URL": "http://127.0.0.1:11434",
  "CAREER_EMBEDDING_MODEL": "qwen3-embedding:8b-q8_0",
  "CAREER_EMBEDDING_REVISION": "9704fd987c12aa746934ea9f99dc85527c83c6e4b98b3a10b94689332ee866bb",
  "CAREER_DISCOVERY_EMBEDDING_MODEL": "embeddinggemma-2:740m-bf16",
  "CAREER_DISCOVERY_EMBEDDING_REVISION": "54d809644cd8a4e4547a6cdcf165e91b13d89e86d5c30fc4fe2f147f0b2f82f1",
  "CAREER_RERANKER_URL": "http://127.0.0.1:18471"
}
```

The example identity is informational and is not a deployable endpoint or credential.
Digests identify the tested model manifests, not interchangeable tags. Reindex
when a model, runtime or prompt protocol changes. The worker in
`integrations/career-db/rerank_worker.py` is a loopback-only cross-encoder
service; deploy it on an authorized inference host and use a private tunnel.
It lazily loads the pinned model and releases it after inactivity. This does
not imply public service exposure or multi-tenant isolation.

The [public benchmark](../benchmarks/career-retrieval/README.md) records
reproducible fictional-profile tests, including negative results. No universal
best ranking model has been established.

### Remote-only controller and HF worker

Set `CAREER_REMOTE_ONLY=1` in the ignored runtime.json or process environment
on a storage/MCP-only controller. The CLI rejects missing remote inference
endpoints, prevents local model downloads through `career models`, and the
Python model factories refuse local fallback. No model runtime packages are
needed by the ordinary remote-only controller. Existing optional local
deployment remains available for other users.

The loopback Python worker supports a pinned, allowlisted HF embedding adapter
alongside its cross-encoder endpoint: `GET /embed/health?model=...` and
`POST /embed` with `model`, `revision`, `input`, and `query`. Configure
CAREER_EMBEDDING_URL to that worker origin when using an HF model ID.
Use only reviewed model IDs with compatible pinned dependencies. The worker
validates request size, does not accept arbitrary image URLs/paths, and
switches HF models under a lock with idle eviction. The Qwen VL processor
requires the Sentence Transformers image extra. Install that dependency on
the inference host, not on the controller. Local model and remote-provider
fingerprints are intentionally distinct; reindex before changing the active
model. A controller never assumes that all models support all modalities.

### Incremental review and restore rehearsal

Use `propose_update(base_revision, claims, evidence, source_ids)` with the
current revision from `career_status` and complete replacement records for
changed IDs only. Omitted IDs are retained. The response includes before and
after values, source hashes and an immutable proposal ID. Inspect the complete
proposed YAML before approving. YAML serialization can reflow the document and
discard comments. A new review is required for older pending IDs that predate
source binding, excluded sources, changed bytes or a changed head generation.
The MCP server cannot approve or activate a proposal.

For an isolated exercise with a trusted local PostgreSQL custom-format dump
and matching YAML, use the base requirements and a local Docker socket.

```sh
python integrations/career-db/verify_recovery.py "$DUMP" "$MASTER"
```

With no arguments this runs only the fictional crash exercise. The optional
restore runs inside a disposable PostgreSQL container on loopback. A versioned
head selects immutable revisions. An advisory lock serializes proposals and
imports. A native apply commits the revision, history, head and proposal
together. Compatibility export is a separate, restartable step after commit.
The old file must match the preceding generation. A rollback advances the
generation to prevent stale proposal replay. The rehearsal checks raw bytes,
parsed data, normalized rows and links, concurrent writers, reuse of unmodified
embeddings and a stub for one changed input. The fixture guard prevents
enabling this mode through the live migration entry point.

Deployment still uses the YAML workflow. Manual editors, initialization,
independent Dify session storage and consumers reading compatibility files
must be reconciled before a production authority change. Never point a Dify
tenant at a private controller without a reviewed tenant boundary.

Holdout fixtures can include an exact profile revision and unsupported queries
with `negative: true` and an empty relevant list. Reports separate negative
candidate counts from positive ranking metrics, include empirical bootstrap
intervals for recall and record the fixture digest. A returned candidate is
insufficient evidence to answer a negative query.

## Assemble a local draft from existing PDFs

Install qpdf and Poppler (pdfinfo). Use an unused output directory under
the ignored workspace. For example, with three locally reviewed PDF files,

```bash
python3 tools/draft_matrix.py --prefix Example \
  --cv workspace/cv.pdf --cover-letter workspace/letter.pdf \
  --portfolio workspace/portfolio.pdf --output workspace/review/example
```

The output contains the three originals, all three pairs, a combined letter,
CV and portfolio in that order, and a draft manifest with page counts and
SHA-256 digests. The command checks PDF structure and page counts before
publishing the directory locally. It cannot verify claims or remove sensitive
content. It never writes an application event or approves a Pack. For an
actual application, follow the normal Pack selection and audit workflow.
