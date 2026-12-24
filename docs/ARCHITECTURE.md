# JobPilot Architecture

JobPilot is a lightweight, local-first Python CLI pipeline (`python -m jobhunt`) that discovers job postings from public ATS APIs, filters and deduplicates them deterministically, evaluates resume-to-job fit via a two-stage LLM pipeline, and delivers a structured HTML digest over SMTP.

## High-Level Pipeline

```
companies.yaml ──▶ [1] fetch.py (bounded ThreadPoolExecutor + retry + cache + pagination)
                        │
                        ▼
config.yaml    ──▶ [2] prefilter.py (precompiled regexes, location, remote, age)
                        │
                        ▼
seen.json      ──▶ [3] dedupe.py + store.py (job_id + canonical URL + company|title|location)
                        │
                        ▼
profile.json   ──▶ [4] llm.py + providers.py (MatchCache -> batched screen -> per-job draft)
                        │
                        ▼
out/digest.html──▶ [5] digest.py + mailer.py (score-sorted HTML + SMTP STARTTLS)
```

## Module Responsibilities

| Module | Responsibility |
|---|---|
| [`jobhunt/cli.py`](../jobhunt/cli.py) | CLI entrypoint (`profile`, `run`, `applied`, `stats`), `.env` loading, config validation, pipeline orchestration. |
| [`jobhunt/config.py`](../jobhunt/config.py) | Validates `config.yaml` (regexes, thresholds, bounds) and `companies.yaml` (ATS names, slugs). |
| [`jobhunt/log.py`](../jobhunt/log.py) | Structured logging (`--log-json` or plain stderr) without external dependencies. |
| [`jobhunt/fetch.py`](../jobhunt/fetch.py) | Greenhouse, Lever, and Ashby JSON parsers; `Job` & `FetchMetrics` dataclasses; bounded concurrent fetching; retry with exponential backoff + `Retry-After`; pagination; TTL response cache. |
| [`jobhunt/prefilter.py`](../jobhunt/prefilter.py) | Precompiled regex title include/exclude, location/remote matching, and `max_age_days` freshness filter. |
| [`jobhunt/dedupe.py`](../jobhunt/dedupe.py) | Multi-key deduplication (`job_id`, canonical URL without tracking params, normalised `company|title|location` fingerprint) and `DedupeResult` metrics. |
| [`jobhunt/store.py`](../jobhunt/store.py) | Persistent `seen.json` history, application status tracking, and `out/tracker.csv` export. |
| [`jobhunt/providers.py`](../jobhunt/providers.py) | Unified `Provider` interface for Anthropic, Gemini, Groq, OpenAI-compatible, and Ollama, with retry handling and token usage tracking. |
| [`jobhunt/llm.py`](../jobhunt/llm.py) | Structured screening (`score`, `matched_skills`, `missing_skills`, `explanation`, `recommendation`), schema validation, `MatchCache`, cost estimation, and per-job drafting. |
| [`jobhunt/digest.py`](../jobhunt/digest.py) | Score-sorted inline-CSS HTML digest builder with skill pills and recommendation badges. |
| [`jobhunt/mailer.py`](../jobhunt/mailer.py) | SMTP STARTTLS sender returning `MailResult` (distinguishing SMTP relay acceptance from inbox delivery). |
| [`jobhunt/mock.py`](../jobhunt/mock.py) | Native-shape offline ATS fixtures for `--mock`. |
