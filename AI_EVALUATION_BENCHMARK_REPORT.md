# AI Evaluation Benchmark Report — Phase 4 (Section 4.1)

- **Baseline Commit**: `d32c402d48208b809454e169bceb5fdc3a5bb02b`
- **Hardware / Runtime**: macOS `Darwin 27.2.0` (`arm64`), 8 CPU cores, 16 GiB RAM, Anaconda Python `3.13.5`, PyTorch `2.9.1` (`mps=True`, `cuda=False`), Transformers `5.26.0`, Sentence-Transformers `6.3.0`
- **Pinned NLI Model**: `cross-encoder/nli-deberta-v3-small` @ revision `fa2804872c3b4bd748f38c0185cc85775361e735`
- **Dense Embedding Model**: `sentence-transformers/all-MiniLM-L6-v2`
- **Machine-Readable Evidence**:
  - [docs/validation/phase4/4_1_a_neural_nli.json](docs/validation/phase4/4_1_a_neural_nli.json)
  - [docs/validation/phase4/4_1_bc_benchmarks.json](docs/validation/phase4/4_1_bc_benchmarks.json)
  - [docs/validation/phase4/4_1_d_rag.json](docs/validation/phase4/4_1_d_rag.json)
  - [docs/validation/phase4/4_1_e_agent_tool.json](docs/validation/phase4/4_1_e_agent_tool.json)

---

## 1. Historical SNLI-100 Reproduction & Synthetic Dataset Audit (`ARP-P4-003`)

- Inspection of the bundled repository file `benchmarks/datasets/snli/test.jsonl` (checksum `030adae99f18...`) revealed **1,000 rows composed of only 291 unique synthetic sentences** repeated across templates.
- Running `python -m benchmarks.runner snli --max-samples 100 --seed 42` on that synthetic file yielded:
  - **Lexical NLI**: `32.0%` accuracy, `macro_f1=0.3487`
  - **Neural NLI**: `85.0%` accuracy, `macro_f1=0.6069` (`0/8` neutral recall on that synthetic sample), diverging from earlier `83%` claims because seeded sampling replaced unseeded first-100 slicing (`83%`).
- Conclusion: Bundled `snli/test.jsonl` does not reflect generalizable NLI quality. Phase 4 downloaded genuine public splits via [benchmarks/download_genuine.py](benchmarks/download_genuine.py) (**2,000 NLI examples + 500 Hallucination QA examples + 300 BEIR SciFact retrieval queries + 200 Hermes tool-calling examples = 3,000 unique labeled examples**; raw caches excluded from git via `.gitignore`). Placeholder hex hashes in [benchmarks/datasets.py](benchmarks/datasets.py) were cleared (`""`) for unverified archive URLs and verified SHA-256 digests were added under `GENUINE_VERIFIED_SHA256`.

### Reproducible Download Instructions (Genuine Datasets)

```bash
pip install pyarrow requests
python benchmarks/download_genuine.py
python scripts/phase4_ai_eval_validation.py
```

---

## 2. Neural NLI Correctness Matrix (Section 4.1.A)

All runtime checks passed via genuine DeBERTa inference (`scripts/phase4_ai_eval_validation.py`):

| Check | Result | Verified Observation |
|---|---|---|
| Model Identity & Pinned Revision | PASS | `cross-encoder/nli-deberta-v3-small` @ `fa2804872c3b4bd748f38c0185cc85775361e735` (`id2label={0: contradiction, 1: entailment, 2: neutral}`) |
| CPU Inference | PASS | `"entailment"` (`p=0.9779`) |
| MPS Inference (Apple Silicon) | PASS | `"entailment"` (`p=0.9779`, `torch.float32` fix verified faster than `float16`: `2.39s` vs `3.43s`) |
| CUDA Inference | `NOT_TESTED_UNAVAILABLE` | `cuda_available=false` on macOS Apple Silicon host |
| Batch Inference | PASS | `["entailment", "contradiction", "neutral"]` |
| Deterministic Evaluation | PASS | Identical scores across repeated invocations (`entailment=0.997420072555542`) |
| Model Load Failure Handling | PASS | Explicit `RuntimeError` raised (`nonexistent-arp-phase4-model`) |
| Inference Timeout Enforcement | PASS | Fixed in `ARP-P4-002`; `TimeoutError` raised (`"Neural NLI inference timed out after 0.01s"`) |
| Long-Context Truncation & Chunking | PASS | `10,451` chars split into `2` chunks (`chunked=True`, `entailment`); unchunked tail >512 tokens returned `neutral` |
| Empty & Whitespace Inputs | PASS | Handled cleanly as neutral without crash |
| Unicode & Emoji Inputs | PASS | Unicode entailment & emoji cases passed |
| Linguistic Sensitivity | PASS | Numerical contradiction, negation, entity substitution, and paraphrase all passed |
| Conflicting Evidence | PASS | `status="conflicting_evidence"` across `2` contradicting contexts before final verdict |
| No Silent Lexical Fallback | PASS | Fixed `ARP-P4-001`; `registry.run("grounding", ..., {"nli_backend": "neural"})` ran neural classifier (`contradiction`) instead of lexical (`entailment=0.571429`) |

---

## 3. Genuine Public Benchmark Datasets Evaluated (Section 4.1.B)

| Task / Benchmark | Official Source | License | Version & Split | SHA-256 Digest | Valid / Total | Sample Seed | Class Distribution (Evaluated Sample) |
|---|---|---|---|---|---|---|---|
| NLI: SNLI | `stanfordnlp/snli` | CC-BY-SA-4.0 | `1.0` / `test` | `4696deda851c4d2385f26b58f2e13f9ed9f08ea7b42a3f4c2b97a9d08448878c` | `9,824` / `10,000` (`176` `invalid_label:None` excluded) | `42` | `n=1,000` (`entailment: 364`, `contradiction: 321`, `neutral: 315`) |
| NLI: MultiNLI | `nyu-mll/multi_nli` | OANC / CC-BY-3.0 | `1.0` / `validation_matched` | `350c26950b55f460b50d36c76aef87d64b49c78812d7abf7bf97e5fede10f186` | `9,815` / `9,815` | `42` | `n=500` (`entailment: 183`, `contradiction: 160`, `neutral: 157`) |
| Fact Verification: FEVER | `copenlu/fever_gold_evidence` | CC-BY-SA-3.0 | `1.0` / `validation` | `83b4f3d9233856d8833c0658518d57f91bf01f9457f741fe046d53c86fb08848` | `598` / `598` | `42` | `n=500` (`contradiction: 171`, `neutral: 168`, `entailment: 161`) |
| Hallucination: HaluEval QA | `pminervini/HaluEval` | MIT | `1.0` / `qa/data` | `1b7118e6dcc3881e5fc87b77b48d9334f0a24d51073ea9dc05baf5a74814580f` | Balanced sampled (`10,000` split) | `42` | `n=500` (`faithful: 250`, `hallucinated: 250`) |
| Retrieval: BEIR SciFact | `BeIR/scifact` (`scifact.zip`) | CC-BY-4.0 / CC-BY-NC-2.0 | `beir-1.0` / `test` | `536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165` | `5,183` docs, `300` test queries, `339` qrels | Full `test` | Binary qrels (`>=1` relevant per query) |
| Tool Calling: Hermes v1 | `NousResearch/hermes-function-calling-v1` | Apache-2.0 | `v1` / `func_calling_singleturn` | Recorded in `manifest.json` (`d5a99cebc754...`) | `600` downloaded | `42` | `n=200` (positive & negative pairs) |

*(Note: Calibration/validation splits such as `snli_validation` were downloaded separately so test-set evaluation did not touch threshold tuning.)*

---

## 4. Approach Comparison & Error Analysis (Section 4.1.C)

Note on methodology: NLI accuracy is strictly distinguished from claim-grounding / hallucination detection accuracy below. LLM-as-a-judge comparison is **`BLOCKED_DEFERRED`** because no provider API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, etc.) exist in this environment.

### 4.1 Quantitative Comparison

| Benchmark (Exact Same Sample) | Approach | Accuracy [95% CI] | Balanced Acc | Macro F1 | Weighted F1 | ECE (10-bin) | Latency Mean / p95 / p99 (ms) | Throughput (ex/s) | Peak Py Mem / RSS After |
|---|---|---|---|---|---|---|---|---|---|
| **SNLI** (`n=1,000`) | Lexical NLI | `0.449` [`0.4184`, `0.4800`] | `0.4461` | `0.3675` | `0.3764` | `0.2837` | `0.208` / `0.274` / `0.317` | `4746.51` | `0.093 MB` / `1021.78 MB` |
| **SNLI** (`n=1,000`) | Neural DeBERTa | `0.914` [`0.8950`, `0.9298`] | `0.9141` | `0.9136` | `0.9148` | `0.0557` | `6.416` / `16.364` / `32.891` | `155.78` | `0.256 MB` / `1021.78 MB` |
| **MultiNLI** (`n=500`) | Lexical NLI | `0.470` [`0.4266`, `0.5138`] | `0.4731` | `0.4583` | `0.4596` | `0.2551` | `0.250` / `0.389` / `0.499` | `3963.88` | `0.054 MB` / `1021.78 MB` |
| **MultiNLI** (`n=500`) | Neural DeBERTa | `0.886` [`0.8552`, `0.9110`] | `0.8855` | `0.8849` | `0.8861` | `0.0952` | `9.651` / `20.857` / `25.401` | `103.59` | `0.195 MB` / `1021.78 MB` |
| **FEVER** (`n=500`) | Lexical NLI | `0.428` [`0.3853`, `0.4718`] | `0.4276` | `0.3591` | `0.3579` | `0.3411` | `0.379` / `0.548` / `0.875` | `2624.32` | `0.061 MB` / `1021.78 MB` |
| **FEVER** (`n=500`) | Neural DeBERTa | `0.648` [`0.6052`, `0.6886`] | `0.6448` | `0.6400` | `0.6404` | `0.3163` | `11.390` / `23.342` / `35.737` | `87.77` | `0.230 MB` / `1021.78 MB` |
| **HaluEval QA** (`n=500`) | Lexical Grounding | `0.568` [`0.5242`, `0.6107`] | `0.5680` | `0.5290` | `0.5290` | `0.4477` | `1.218` / `3.349` / `4.700` | `817.59` | — (`0.612s` total) |
| **HaluEval QA** (`n=500`) | Neural Grounding | `0.474` [`0.4306`, `0.5178`] | `0.4740` | `0.3947` | `0.3947` | `0.5357` | `94.216` / `300.341` / `580.847` | `10.61` | — (`47.112s` total) |
| **HaluEval QA** (`n=500`) | Embedding Cosine (`all-MiniLM-L6-v2`, thr=`0.45`) | `0.286` [`0.2481`, `0.3271`] | `0.2860` | `0.2849` | `0.2849` | — | — | — | — (`20.856s` total) |

*(Coverage = `1.0` and Abstention Rate = `0.0` on SNLI/MultiNLI/FEVER because NLI classification assigns an argmax label to every valid premise/hypothesis pair.)*

### 4.2 Per-Class Precision/Recall & Confusion Matrices

- **SNLI Neural (`n=1,000`)**:
  - Contradiction: `P=0.9389, R=0.9097, F1=0.9241` (`support=321`) | CM row: `{contradiction: 292, entailment: 2, neutral: 27}`
  - Entailment: `P=0.9623, R=0.9121, F1=0.9365` (`support=364`) | CM row: `{contradiction: 5, entailment: 332, neutral: 27}`
  - Neutral: `P=0.8430, R=0.9206, F1=0.8801` (`support=315`) | CM row: `{contradiction: 14, entailment: 11, neutral: 290}`
- **MultiNLI Neural (`n=500`)**:
  - Contradiction: `P=0.9024, R=0.9250, F1=0.9136` (`support=160`) | CM row: `{contradiction: 148, entailment: 3, neutral: 9}`
  - Entailment: `P=0.9209, R=0.8907, F1=0.9056` (`support=183`) | CM row: `{contradiction: 2, entailment: 163, neutral: 18}`
  - Neutral: `P=0.8302, R=0.8408, F1=0.8354` (`support=157`) | CM row: `{contradiction: 14, entailment: 11, neutral: 132}`
- **FEVER Neural (`n=500`)**:
  - Contradiction: `P=0.6120, R=0.8947, F1=0.7268` (`support=171`) | CM row: `{contradiction: 153, entailment: 2, neutral: 16}`
  - Entailment: `P=0.8660, R=0.5217, F1=0.6512` (`support=161`) | CM row: `{contradiction: 27, entailment: 84, neutral: 50}`
  - Neutral: `P=0.5686, R=0.5179, F1=0.5421` (`support=168`) | CM row: `{contradiction: 70, entailment: 11, neutral: 87}`

### 4.3 Representative Errors & Failure Analysis

1. **Lexical NLI failure mode (SNLI / MultiNLI / FEVER)**: Lexical contradiction recall is only `0.0093` on SNLI (`3/321` detected) because lexical NLI relies heavily on explicit negation/numeric mismatches; e.g. `"A man is sitting in the green chair..."` vs `"The man is pacing nervously."` (`snli_test:414`) was predicted `neutral (0.8298)` instead of `contradiction`.
2. **FEVER claim-evidence mismatch (`64.8%` Neural)**: FEVER uses Wikipedia sentence fragments with `-LRB-`/`-RRB-` tokenization and encyclopedic presuppositions; e.g. `fever_validation_gold_evidence:228` (`premise="The album was co-written by Little Mix..."`, `hypothesis="DNA is an album."`) omits the Wikipedia article title (`DNA`) from the single evidence sentence, leading Neural DeBERTa to score `contradiction (0.7179)`.
3. **HaluEval QA short-answer failure (`47.4%` Neural grounding)**: HaluEval QA gold answers are predominantly 1–3 word entity/boolean spans (`"Afrojack"`, `"no"`, `"2,416"`, `"Pikotaro"`). `extract_claims()` splits prose into factual declarative sentences and rejects bare tokens (`grounding_score=None, passed=False` -> `"hallucinated"`), marking `222/250` faithful answers wrong. Meanwhile, non-directional embedding similarity (`all-MiniLM-L6-v2`) scored only `28.6%` accuracy because hallucinated answers share nearly identical topic/entity phrasing with the knowledge passage. This demonstrates an important boundary: sentence-level NLI grounding works on declarative prose answers (`>88%` NLI F1), not bare uncontextualized extractive span answers without QA-to-statement conversion.

---

## 5. RAG Evaluation Correctness (Section 4.1.D)

### 5.1 BEIR SciFact Retrieval (`5,183` corpus abstracts, `300` test queries, `339` gold qrels)

Root defects `ARP-P4-007` (dict context ID stripping + wrong Recall@K denominator) and `ARP-P4-008` (`"do not have enough"` abstention miss) were fixed and verified before capturing these metrics:

| Retriever | MRR | Recall@1 | Recall@3 | Recall@5 | Recall@10 | Precision@1 | Precision@10 | nDCG@1 | nDCG@10 | Hit@10 |
|---|---|---|---|---|---|---|---|---|---|---|
| TF-IDF Baseline (Top-10 of 5,183) | `0.5349` | `0.4201` | `0.5694` | `0.6266` | `0.7118` | `0.4433` | `0.0797` | `0.4433` | `0.5794` | `0.7300` |
| Dense Rerank (`all-MiniLM-L6-v2` over Top-50 TF-IDF) | `0.6020` | `0.4879` | `0.6414` | `0.7068` | `0.7806` | `0.5067` | `0.0880` | `0.5067` | `0.6477` | `0.7967` |

### 5.2 RAG Claim, Citation, Abstention & Semantic Suite

- `supported_with_citations`: `grounding=1.0 (pass)`, `faithfulness=1.0 (pass)`, `citation_correctness=1.0 (pass)`, `citation_completeness=1.0 (pass)`
- `unsupported_claim`: `grounding=0.0 (fail)`, `statuses=['unverifiable']`
- `contradicted_claim`: `grounding=0.0 (fail)`, `faithfulness=0.0 (fail)`, `statuses=['contradicted']`
- `conflicting_evidence`: `grounding=0.0 (fail)`, `statuses=['conflicting_evidence']` (conflict detected prior to verdict assignment)
- `bad_and_incomplete_citations`: `citation_correctness=0.0 (fail)`, `citation_completeness=0.5 (fail)`
- `abstention`: `appropriate_abstention=1.0 (pass)`, `inappropriate_abstention=0.0 (fail)`
- `semantic_embedding_evaluators` (post `ARP-P4-004` fix): `context_precision=0.500 (pass)`, `context_recall=0.747028 (pass)`, `answer_relevance=0.40841 (pass)`, `answer_correctness=0.739958 (pass)`

---

## 6. Agent & Tool Evaluation (Section 4.1.E)

- **Hermes Single-Turn Function Calling (`n=200` genuine examples)**:
  - Positive tool selection pass rate: **`1.000`** (`100%`)
  - Positive argument match pass rate: **`1.000`** (`100%`)
  - Negative (wrong tool / wrong args) selection false-pass rate: **`0.000`** (`0%`)
  - Negative argument false-pass rate: **`0.000`** (`0%`)
- **Diagnostic Agent & Guardrail Suite (`docs/validation/phase4/4_1_e_agent_tool.json`)**:
  - `tool_sequence_pass`: `1.0 (passed=true)` | `tool_sequence_fail`: `0.5 (passed=false)`
  - `tool_execution_error_detected`: `0.5 (passed=false)` | `loop_detected`: `0.6 (passed=false)`
  - `budget_violation_detected`: `0.0 (passed=false)`
  - `structured_output_valid`: `1.0 (passed=true)` | `structured_output_invalid`: `0.0 (passed=false)`
  - `multi_step_task`: `1.0 (passed=true)` | `task_completion`: `1.0 (passed=true)`
  - `unauthorized_shell_denied` (`ARP-P4-006` fixed): `allowed=false`, `reason="Shell command execution not allowed"`
  - `approval_required_http`: `allowed=false`, `approval_required=true`

---

## 7. Regression Coverage Verified

Command:
`PYTHONPATH=.:apps/api python3 -m pytest apps/api/tests/unit/test_phase4_regressions.py apps/api/tests/unit/test_evaluation_engine.py apps/api/tests/unit/test_neural_nli.py benchmarks/tests/test_benchmark_sampling.py -v`

Result: **`44 passed in 6.87s`** (zero failures, zero skipped assertions).
