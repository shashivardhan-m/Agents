# AI Quality Improvement Report (Phase 5 — Section 5.1)

**Verified Baseline Commit**: `dfe61b4bba0a87c1865782da5caefebaac77f683`
**Machine-Readable Evidence**: [`docs/validation/phase5/5_1_ai_quality.json`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/docs/validation/phase5/5_1_ai_quality.json)
**Reproduction Script**: [`scripts/phase5_ai_eval_validation.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/scripts/phase5_ai_eval_validation.py)
**Model**: `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` (`revision=fe7b4f78bf0eb39d87bf96f2e24e065fa1856c8e`, CPU inference)

---

## 1. Root-Cause Findings from Baseline Failure Analysis

1. **Zero-Space Sentence Concatenation in Source Passages**: HaluEval HotpotQA contexts frequently join sentences without whitespace after terminal punctuation (e.g., `19th century.First`, `alcohol.Ethanol`). The previous `_SENTENCE_RE` required whitespace after `.`, collapsing multi-sentence passages into oversized chunks where supporting facts sat beyond the 512-token NLI window. Fixed in [`apps/api/app/evaluation/text.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/apps/api/app/evaluation/text.py#L23).
2. **Elliptical Short QA Answers Lack Grammatical Propositions**: Short answers (`"1889"`, `"Yes"`, `"Arthur's Magazine"`) lack subject-predicate structure, causing NLI pairs `(context, "1889")` to default to `neutral` (47.4% accuracy, 0.120 recall on faithful answers). Implemented rule-based QA-to-declarative conversion in [`apps/api/app/evaluation/qa_grounding.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/apps/api/app/evaluation/qa_grounding.py) covering boolean yes/no, A-or-B choice selection, prepositional wh-slots, wh-copula inversion, subject wh-verb predicates, explicit abstention detection, and 2-sentence multi-hop evidence windows without mutating entity/numeric meaning.
3. **False Decomposition of Synthesized QA Claims**: Comma/conjunction decomposition broke entity names (e.g., album titles like `"Fast Cars, Danger, Fire and Knives"`) when fed through sentence decomposition. Rewritten single QA propositions now stay intact in [`apps/api/app/evaluation/grounding.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/apps/api/app/evaluation/grounding.py).
4. **Batch Chunking in `NeuralNLIEngine.infer_batch`**: Previously ignored `config.batch_size`, running full premise-hypothesis lists in a single forward pass. Fixed in [`apps/api/app/evaluation/neural_nli.py`](file:///Users/shashivardhanreddymallepally/Downloads/Agents-main/apps/api/app/evaluation/neural_nli.py).
5. **FEVER Evidence Normalization**: Raw FEVER annotations contain Penn Treebank tokens (`-LRB-`, `-RRB-`, spaces before punctuation) and store the Wikipedia page subject separately in `item[0]`. `normalize_fever_evidence()` preserves article title prefixes (`[Title]`) and decodes PTB tokens.

---

## 2. Split Discipline & Leakage Prevention

- **Phase 4 Baseline Set** (`seed=42`, `250` HaluEval rows / `500` pairs): excluded strictly by index before any Phase 5 sampling.
- **Phase 5 Dev Split** (`300` pairs, disjoint): used exclusively for failure inspection and design (`hybrid_grounding` dev: `79.67%` acc / `0.7965` macro F1 vs neural baseline `46.00%`).
- **Phase 5 Calibration Split** (`300` pairs, disjoint): used to verify threshold/anchor calibration (`hybrid_grounding` cal: `83.67%` acc / `0.8367` macro F1 vs neural baseline `49.67%`).
- **Phase 5 Untouched Held-Out Evaluation Split** (`seed=2026`, `500` HaluEval QA rows -> `1,000` labeled examples: `500` faithful right answers, `500` hallucinated answers): asserted disjoint from both Phase 4 (`disjoint_from_phase4_seed42=true`) and Dev/Calibration (`disjoint_from_dev_cal_300=true`). No threshold tuning occurred on held-out labels.

---

## 3. Held-Out HaluEval QA Benchmark Results (`n = 1,000`)

| Evaluator Approach | Accuracy | Macro F1 | Faithful Precision | Faithful Recall | Halluc. Precision | Halluc. Recall | FPR | FNR | ECE (10-bin) | Mean Latency (ms) | p95 Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1. `lexical_baseline` | 60.6% | 0.5745 | 0.7325 | 0.3340 | 0.5687 | 0.8780 | 0.1220 | 0.6660 | 0.4088 | 0.181 | 0.418 |
| 2. `neural_grounding_baseline` | 52.5% | 0.4318 | 0.6316 | 0.1200 | 0.5138 | 0.9300 | 0.0700 | 0.8800 | 0.4800 | 51.046 | 141.390 |
| 3. `neural_grounding_qa_aware` | 63.0% | 0.6240 | 0.6738 | 0.5040 | 0.6038 | 0.7560 | 0.2440 | 0.4960 | 0.3817 | 220.464 | 495.646 |
| 4. `hybrid_grounding` (QA-aware + Anchors) | **82.8%** | **0.8279** | **0.8166** | **0.8460** | **0.8402** | **0.8100** | **0.1900** | **0.1540** | **0.1837** | 287.413 | 547.069 |
| 5. `llm_as_a_judge` | `BLOCKED_DEFERRED` | — | — | — | — | — | — | — | — | — | — |

- **Engineering Targets Assessment**:
  - Held-out HaluEval accuracy target (`>= 75%`): **MET (`82.8%`, +30.3pp over neural baseline)**.
  - Held-out HaluEval macro F1 target (`>= 0.70`): **MET (`0.8279`, +0.3961 over neural baseline)**.
  - Coverage / Abstention on non-abstaining QA split: `coverage = 1.0`, `abstention_rate = 0.0`.
  - Calibration error (10-bin ECE) dropped from `0.4800` (neural baseline) to `0.1837` (`hybrid_grounding`).
  - `llm_as_a_judge`: explicitly `BLOCKED_DEFERRED` — no authorized external LLM provider API credentials are configured in the environment.

**Confusion Matrices (`n = 1,000`, positive = faithful/supported, negative = hallucinated)**:
- `lexical_baseline`: TP=167, FN=333, TN=439, FP=61
- `neural_grounding_baseline`: TP=60, FN=440, TN=465, FP=35
- `neural_grounding_qa_aware`: TP=252, FN=248, TN=378, FP=122
- `hybrid_qa_grounding`: TP=423, FN=77, TN=405, FP=95

---

## 4. FEVER Fact Verification & Non-Regression NLI Benchmarks

| Dataset & Split | Condition | Examples (`n`) | Accuracy | Macro F1 | Delta vs Phase 4 Baseline |
|---|---|---:|---:|---:|---:|
| FEVER (`labelled_dev`, `seed=42`) | Raw evidence string | 500 | 64.8% | 0.6400 | Baseline |
| FEVER (`labelled_dev`, `seed=42`) | Title-preserved + PTB-normalized (`hybrid` NLI) | 500 | **77.8%** | **0.7698** | **+13.0pp** / **+0.1298 F1** |
| SNLI (`test`, `seed=42`) | `neural` NLI | 1,000 | **91.4%** | **0.9136** | +0.0pp (preserved) |
| MultiNLI (`validation_matched`, `seed=42`) | `neural` NLI | 500 | **88.6%** | **0.8849** | +0.0pp (preserved) |

---

## 5. Grounding Mode Separation & Edge-Case Diagnostics

All six targeted diagnostic probes passed runtime execution:
- `numeric_year` (`"When did the Eiffel Tower open?" -> "1889"`): `passed=true`, `conversion="initial_wh_copula"`
- `numeric_wrong` (`"1999"` vs `"1889"`): `passed=false` (correctly rejected)
- `quantity` (`"330 meters"`): `passed=true`
- `boolean_yes` (`"Was Marie Curie born in Warsaw?" -> "Yes"`): `passed=true`, `conversion="boolean_yes"`
- `abstention` (`"I don't know based on the provided context."`): `passed=false`, explicit `abstention=true`
- `mode_separation`: `gold_support` vs `external_verification` vs `context_faithfulness` vs `unverifiable_check` recorded distinctly in `evidence["grounding_mode"]`.
