# Project Audit — PWP JobHunt -> JobPilot

## 1. Existing Architecture

PWP JobHunt is a lightweight, single-process Python CLI application (`python -m jobhunt`) structured around a linear 5-stage pipeline:

```
fetch (ATS APIs) -> prefilter (regex/location/age) -> dedupe (seen.json) -> screen (LLM batch) -> draft (LLM per-job) -> digest (HTML + SMTP)
```

### Module Breakdown
- [`jobhunt/cli.py`](../jobhunt/cli.py): Argument parsing (`profile`, `run`, `applied`, `stats`), `.env` loading, YAML config loading, pipeline orchestration.
- [`jobhunt/fetch.py`](../jobhunt/fetch.py): `Job` dataclass, HTML stripping (`strip_html`), ATS JSON parsers (`parse_greenhouse`, `parse_lever`, `parse_ashby`), HTTP fetching (`fetch_board`, `fetch_all`).
- [`jobhunt/mock.py`](../jobhunt/mock.py): Native-shape mock ATS payloads (`GREENHOUSE`, `LEVER`, `ASHBY`) with dynamic relative timestamps and `fetch_all_mock()`.
- [`jobhunt/prefilter.py`](../jobhunt/prefilter.py): Deterministic regex title inclusion/exclusion, location + remote matching, and `max_age_days` freshness gate.
- [`jobhunt/store.py`](../jobhunt/store.py): `Store` class backed by `seen.json` for seen-job filtering (`unseen`), recording (`record`), applied tracking (`mark_applied`), and CSV export (`export_csv`).
- [`jobhunt/providers.py`](../jobhunt/providers.py): Provider-agnostic `Provider` base class with 5 implementations (`AnthropicProvider`, `GeminiProvider`, `GroqProvider`, `OpenAICompatProvider`, `OllamaProvider`), stage-based resolution (`resolve("screen"|"draft")`), and `preflight()` credential checks.
- [`jobhunt/llm.py`](../jobhunt/llm.py): `parse_json()` resilient JSON extractor, `build_profile()`, `screen()` (batched scoring), `draft()` (per-job application kit), and `keyword_screen()` (offline dev stub).
- [`jobhunt/digest.py`](../jobhunt/digest.py): Inline-CSS dark-themed HTML email builder (`build`, `write`).
- [`jobhunt/mailer.py`](../jobhunt/mailer.py): `smtplib.SMTP` STARTTLS email sender (`send`).
- [`.github/workflows/daily.yml`](../.github/workflows/daily.yml): Weekday cron (06:00 IST / 00:30 UTC), `actions/cache` for `seen.json`, artifact upload for `out/`.
- [`tests/`](../tests/): 63 deterministic unit tests (`test_llm.py`, `test_parsers.py`) all passing in ~0.31s.

## 2. Existing Features
1. **Unauthenticated Public ATS Integration**: Supports Greenhouse, Lever, and Ashby public JSON APIs without scraping or auth.
2. **Deterministic Pre-filtering**: Reduces raw job volume before LLM calls using compiled-on-the-fly regexes, location substrings, remote hints, and age cutoffs.
3. **Multi-Provider LLM Abstraction**: Supports Anthropic, Gemini, Groq, OpenAI-compatible endpoints, and local Ollama, with independent provider/model selection per stage (`screen` vs `draft`).
4. **Resilient JSON Parsing**: Strips markdown fences and preamble/postamble text around JSON payloads.
5. **Two-Stage Cost Control**: Cheap batched `screen` pass followed by per-job `draft` pass capped at `max_per_digest` above `score_threshold`.
6. **Persistent Tracker & Digest**: HTML digest (`out/digest.html`), SMTP email delivery, `seen.json` history, and `out/tracker.csv` export.
7. **Offline Dry-Run Mode**: `--mock --scorer keyword` runs the pipeline end-to-end without network or API keys.

## 3. Current Bottlenecks & Performance Limitations

| Area | Current Limitation | Impact |
|---|---|---|
| **Job Discovery (`fetch.py`)** | Sequential `for` loop with unconditional `time.sleep(0.25)` between boards; single `requests.Session` without retry/backoff or rate-limit (`429` / `Retry-After`) handling; no response caching; no pagination support (e.g., Ashby/Greenhouse/Lever edge cases). | Total discovery time scales linearly with company count + fixed sleep overhead. Transient 5xx/429 errors immediately drop the entire board. |
| **Pre-filtering (`prefilter.py`)** | `re.search(p, text, re.I)` is called uncompiled inside the inner loop for every job and every pattern. | Unnecessary regex compilation overhead on large job batches. |
| **Deduplication (`store.py`)** | Only checks exact `job_id` (`<ats>:<slug>:<id>`) against `seen.json`. Does not deduplicate within a single fetch batch, nor detect cross-board / reposted / URL-identical / normalised-title+company duplicates. | Duplicate postings from the same run or reposted jobs with new ATS IDs pass through to the LLM and digest. |
| **AI Matching (`llm.py` & `providers.py`)** | `screen()` returns only `score` and a 20-word `reason`; no structured breakdown of `matched_skills`, `missing_skills`, `recommendation`, or explicit rubric for project/experience compatibility. No retry/backoff on provider `429`/timeout errors. No response caching for identical `(profile_hash, job_hash)` pairs. No token usage or latency tracking. | Repeated runs or re-evaluations waste API calls; transient 429/timeout fails the whole batch; matching output lacks structured explainability. |
| **Digest & Mailer (`digest.py`, `mailer.py`)** | `digest.py` does not explicitly sort jobs if passed unsorted, does not display matched/missing skills or recommendation badges, and has no structured description summary. `mailer.py` uses `print()` only, lacks structured delivery metadata (SMTP response, duration, recipient count), and does not distinguish SMTP server acceptance from inbox delivery. | Harder to audit email runs; digest lacks structured skill-gap visibility. |
| **Observability & Benchmarking** | Uses `print()` statements throughout instead of Python `logging`; no timing instrumentation, no token/cost accounting, and no benchmarking suite. | Impossible to measure throughput, latency percentiles (P50/P95), or optimisation gains. |

## 4. Areas Requiring Improvement
1. **Discovery (`fetch.py`)**: Bounded concurrency (`ThreadPoolExecutor`), retry with exponential backoff + `Retry-After` respect, conditional/TTL in-memory/disk response caching, pagination support, consistent normalisation, and structured metrics.
2. **Deduplication (`dedupe.py` / `store.py`)**: Multi-key deduplication (exact `job_id`, normalised application URL, company + normalised title + location fingerprint) with clear collision avoidance so genuinely different jobs (different locations or companies) are never merged.
3. **AI Matching (`llm.py` / `providers.py`)**: Structured schema (`score`, `matched_skills`, `missing_skills`, `explanation`, `recommendation`) with validation, retry on transient errors/rate limits, safe result caching, token usage & cost estimation, and backward compatibility with existing `Job` fields.
4. **Email Digest (`digest.py` / `mailer.py`)**: Deterministic score sorting, concise JD summary, skill match/gap tags, structured delivery result object, and structured logging.
5. **Benchmarking & Evaluation**: Dedicated `benchmarks/` suite using `time.perf_counter`, `statistics`, multi-iteration runs, JSON/CSV/Markdown output, and a human-labelled evaluation dataset for AI matching quality.
6. **Testing & Engineering Quality**: Type hints, structured logging, config validation, and expanded deterministic unit/integration tests.

## 5. Features That Must Remain Unchanged
- Lightweight, local-first Python CLI (`python -m jobhunt {profile,run,applied,stats}`).
- Zero heavy infrastructure (no React, FastAPI, PostgreSQL, Redis, Celery).
- Existing 3 ATS integrations (Greenhouse, Lever, Ashby) and their native payload parsers.
- Existing 5-provider LLM abstraction (`anthropic`, `gemini`, `groq`, `openai-compatible`, `ollama`) and env-var precedence (`SCREEN_PROVIDER`, `DRAFT_PROVIDER`, `LLM_PROVIDER`).
- `--mock` and `--scorer keyword` offline dry-run workflow.
- Existing `config.yaml`, `companies.yaml`, `.env`, `seen.json`, `out/digest.html`, and `out/tracker.csv` compatibility.
- Existing 63 tests continuing to pass without removing or weakening assertions.
