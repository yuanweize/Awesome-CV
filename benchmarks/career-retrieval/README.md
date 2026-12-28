# Career retrieval benchmark — 2026-12-07

A small, reproducible engineering fixture for the retrieval layer, not a claim about
hiring outcomes or universal model quality.

## Dataset and method

- Four original fictional candidate profiles: QA, platform engineering, marketing
  analytics and accounting. Each has 12 claim-sized documents; 48 documents total.
- 20 positive requirements and 4 deliberately unsupported requirements. The positive
  requirements include English, Czech and Chinese paraphrases.
- Requirement themes were derived from the public employer pages listed in
  [fixture.json](fixture.json), checked on 2026-12-07; the fictional documents are not
  actual employee records or applicant profiles.
- Labels and fixture SHA-256 were fixed before this run:
  `8189cf9c2a50450a8b4e91a8709353bb07e72bbe31d7c0c0f997b3ae43230595`.
  Labels are authored, not independently adjudicated. The fixture is small and easy
  relative to realistic mixed evidence; model pretraining overlap is unknown.
- Each query searches only its assigned profile. No cross-person evidence leakage.
  All methods receive the same documents. Dense uses exact cosine; BM25 uses the
  multilingual tokenizer; Hybrid uses equal-weight RRF; the cross-encoder reranks
  the candidate pool; Rank fusion combines Hybrid and reranker order.
- Recall@5, MRR@5 and nDCG@5 are macro-averaged over positive queries. Gap queries
  are reported separately: their absence of an authorized match makes recall
  undefined. They are not omitted from the safety discussion.

## Results

| Method | Recall@5 | MRR@5 | nDCG@5 |
|---|---:|---:|---:|
| BM25 | 45.83% | 38.00% | 35.63% |
| Harrier 0.6B dense | 95.00% | 91.25% | 87.91% |
| EmbeddingGemma 2 BF16 dense | 95.83% | 95.00% | 90.67% |
| Qwen3 4B Q8 dense | 97.50% | 100.00% | 97.05% |
| Qwen3 4B hybrid | 90.00% | 83.75% | 80.48% |
| Qwen3 4B + cross-encoder | 97.50% | 97.50% | 93.53% |
| Qwen3 4B final rank fusion | 97.50% | 94.17% | 91.23% |
| Gemma 2 + cross-encoder | 97.50% | 97.50% | 93.53% |
| Gemma 2 final rank fusion | 93.33% | 91.67% | 86.19% |

![Benchmark chart](../../docs/assets/career-retrieval-benchmark.svg)

**Negative result:** simple hybrid and reranking did not consistently outperform
dense retrieval. Every ranking method returned a deliberately tempting hard-negative
claim in its top five for all four unsupported requirements. Returning a candidate
is not a factual assertion. No automatic gap-classification accuracy is claimed.

The public fixture tests ranking, not PostgreSQL latency, actual CV quality or
downstream applicant selection. Timing in the JSON includes query encoding/ranking
and, where used, reranking; it excludes model startup and corpus encoding. Local
Harrier was tested on a 16 GB Apple Silicon system; Ollama and reranker calls used
a separate 16 GB Apple Silicon system via SSH tunnel. The environments are recorded
in model identities; latency is not an apples-to-apples hardware comparison.

## Reproduce

Install the model runtime and select the exact model digests recorded in result
JSON. Use `CAREER_EMBEDDING_URL` for an explicitly trusted Ollama endpoint and
`CAREER_RERANKER_URL` for the private worker. With the local Python backend, use
the pinned model snapshot and requirements-model.txt instead.

```bash
export CAREER_EMBEDDING_URL=http://127.0.0.1:11434
uv run --no-project --python 3.12 \
  --with-requirements integrations/career-db/requirements.txt \
  python integrations/career-db/public_benchmark.py \
  --fixture benchmarks/career-retrieval/fixture.json \
  --model qwen3-embedding:4b-q8_0 \
  --model-revision 357d756ba8e5a3f26040d5e61c78f889c9f81f75b1d8b087855daa4432a5d9d3 \
  --output /tmp/career-retrieval.json
python3 benchmarks/career-retrieval/render_chart.py
```

Per-query ranking results, model metadata and all gap cases are included as
JSON files in this directory. The private development corpus and application
history are not included. Do not select or tune a production ranking strategy
on this same fixture and then describe the result as an independent test.
Next: freeze independently reviewed, harder requirements and profiles from
additional domains, include actual document/media retrieval and end-to-end
claim adjudication, test abstention and contradictions, and evaluate stronger
models under the same protocol.

## Remote inference and expanded visual retrieval

The subsequent run used the same frozen public text fixture. Harrier was moved
to the remote MPS host and reproduced its previous ranking results exactly;
median query time increased from 0.0388 s to 0.1072 s (including the remote
call). The controller retains no model weights.

| Dense text model | Recall@5 | MRR@5 | nDCG@5 | Median query |
|---|---:|---:|---:|---:|
| Harrier 0.6B, remote | 95.00% | 91.25% | 87.91% | 107 ms |
| EmbeddingGemma 2 Full BF16 | 95.83% | 95.00% | 90.67% | 43 ms |
| Qwen3-VL-Embedding-2B BF16 | 97.50% | 100.00% | 96.08% | 133 ms |
| Qwen3-Embedding-4B Q8 | 97.50% | 100.00% | 97.05% | 160 ms |
| Qwen3-Embedding-8B Q8 | 100.00% | 100.00% | 97.97% | 253 ms |

These timings are measurements from separate runs, not controlled throughput
or concurrency comparisons. The additional models use pinned official
checkpoints or official Ollama manifests. No private applicant content is
included.

A separate visual fixture renders eight fictional engineering, financial and
education evidence pages and retrieves them directly from images. A second,
harder fixture contains 12 nearly identical document pairs that differ in
qualification level, ownership or verification status. All labels were fixed
before running the respective comparison. The script sends rendered images
without text metadata to each model and records image hashes.

| Visual model | Initial Recall@1 (8 queries) | Hard Recall@1 (12 queries) | Hard median query |
|---|---:|---:|---:|
| EmbeddingGemma 2 Full BF16 | 100% | 100% | 45 ms |
| Qwen3-VL-Embedding-2B BF16 | 100% | 100% | 125 ms |

Both small visual fixtures reached a ceiling, so these results do not prove
equal quality on authentic scanned documents. Qwen VL did not outperform the
current multimodal model in these tests. Gemma additionally supports native
audio in the validated API; Qwen VL's native video capability is not yet
validated in the project worker. Neither embedding result verifies the facts
printed on an image.

Reproduce with `visual_benchmark.py` and the public visual fixture JSONs.
All model-specific reports include the fixture hash, identities and rankings.
Do not infer universal superiority from these small author-labeled tests.

### Full ranking pipeline, 8B versus 4B

| Public fixture method | Recall@5 | nDCG@5 | Median query |
|---|---:|---:|---:|
| Qwen3 4B Q8 + reranker + fusion | 97.50% | 91.23% | 542 ms |
| Qwen3 8B Q8 + reranker + fusion | 95.83% | 90.14% | 632 ms |

The larger model wins dense retrieval here but loses slightly after rank fusion. This is a real counterexample to assuming that larger models or more stages always improve ranking. Separate private historical development tests motivated the owner-specific 8B configuration; those private reports are not included. Both public visual tests reached a ceiling, and the 2B VL candidate was not retained on the evaluated host.
