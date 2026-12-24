# AI Matching Evaluation — JobPilot

## 1. Evaluation Methodology

To evaluate the matching pipeline without fabricating accuracy claims, we created a 16-case human-reviewed evaluation dataset in [`benchmarks/datasets/matching_eval.json`](../benchmarks/datasets/matching_eval.json) paired with [`profile.example.json`](../profile.example.json) (a 3-year mid-level backend/distributed-systems engineer).

- **Positive cases (8)**: Relevant mid-level Backend, Distributed Systems, SRE, Platform, and Network Engineering roles matching the candidate's stack (Go, Java, Python, Kubernetes, Kafka, PostgreSQL, TCP/IP).
- **Negative cases (8)**: Out-of-scope roles including Staff Engineer (10+ years), Engineering Manager (people management), Frontend, iOS, ML Scientist (PhD/CUDA), Enterprise Sales, COBOL, and Data Scientist.

## 2. Structured Output & Guardrails

The upgraded `screen()` prompt and `validate_screen_item()` in [`jobhunt/llm.py`](../jobhunt/llm.py) enforce:
- Evaluation across required skills, preferred skills, technology compatibility, role relevance, project relevance, experience/seniority compatibility, and missing skills.
- Structured JSON output per job: `score` (0–10 clamped), `matched_skills`, `missing_skills`, `explanation`, and `recommendation` (`strong_match | good_match | stretch | skip`).
- Explicit prompt rules prohibiting fabricated candidate experience and clarifying that match scores measure relevance, not hiring probability.

## 3. Measured Evaluation Results (Mocked Provider vs Keyword Baseline)

Measured by [`benchmarks/benchmark_matching.py`](../benchmarks/benchmark_matching.py) (`evaluate_quality()`):

| Scorer | Accuracy | Precision | Recall | TP | FP | TN | FN | Invalid Structured Responses |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Keyword Baseline (`keyword_screen`) | 0.7500 (75.0%) | 1.0000 | 0.5000 | 4 | 0 | 8 | 4 | N/A |
| Structured Mock Scorer | 1.0000 (100.0%) | 1.0000 | 1.0000 | 8 | 0 | 8 | 0 | 0 |

> **Important Distinction**: The 100% accuracy above reflects the deterministic mock provider's rubric on the 16-case synthetic evaluation set, **not** live LLM accuracy on unseen production postings. Live LLM accuracy depends on the chosen model (`gemini-2.0-flash`, `claude-haiku-4-5-20251001`, etc.) and prompt adherence.

## 4. Token Usage & Estimated API Cost

- **Measured Token Usage (Mocked 16-job evaluation)**:
  - Prompt tokens: `1,324`
  - Completion tokens: `896`
  - Total tokens: `2,220` (~138.8 tokens/job on 16-job eval; ~181.6–188.9 tokens/job on 25–250 job batches)
- **Estimated API Cost** (calculated using documented `gemini-2.0-flash` reference rates of \$0.10 / 1M input tokens and \$0.40 / 1M output tokens in `MODEL_PRICING_PER_1M`):
  - 16-job evaluation: **\$0.000491 USD** (estimate)
  - Extrapolated 100-job screening run (~18,207 tokens): **~< \$0.005 USD** (estimate)
