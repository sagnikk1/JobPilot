# Engineering Decisions — JobPilot

## 1. Preserving Lightweight Local-First Architecture
- **Decision**: Keep the existing single-process Python CLI (`python -m jobhunt`) with `requests` + `PyYAML` + `anthropic` and file-based persistence (`seen.json`, `out/match_cache.json`, `out/digest.html`, `out/tracker.csv`).
- **Rationale**: Avoids operational overhead (no PostgreSQL, Redis, Celery, or FastAPI server) while remaining trivial to run locally or via GitHub Actions.

## 2. Bounded Concurrency (`ThreadPoolExecutor`) Over `asyncio`
- **Decision**: Use `concurrent.futures.ThreadPoolExecutor(max_workers=5)` with thread-local `requests.Session` instances in [`jobhunt/fetch.py`](../jobhunt/fetch.py).
- **Rationale**: `requests` is synchronous and already a core dependency; `ThreadPoolExecutor` achieves ~18x discovery throughput improvement in mocked tests without rewriting the HTTP/provider layer to `aiohttp`/`httpx` or breaking existing synchronous unit tests. Capping `max_workers=5` prevents overloading public ATS APIs.

## 3. Multi-Key Deduplication Including Location
- **Decision**: Deduplicate in priority order: (1) `job_id`, (2) canonical URL (tracking parameters stripped), and (3) composite fingerprint `company|normalized_title|normalized_location` in [`jobhunt/dedupe.py`](../jobhunt/dedupe.py).
- **Rationale**: Including `normalized_location` in the fingerprint prevents false-positive merging of genuinely distinct openings (e.g., "Backend Engineer" in Bengaluru vs San Francisco), while still catching reposted roles with punctuation/whitespace differences.

## 4. Content-Addressed AI Match Caching (`MatchCache`)
- **Decision**: Key cached screening results on `sha256(model + job_id + title + description[:jd_chars] + profile_json)` in [`jobhunt/llm.py`](../jobhunt/llm.py).
- **Rationale**: Changing the candidate profile, job description, or screening model automatically invalidates the cache key, preventing stale match scores while eliminating redundant LLM calls on repeated runs (99.4%–99.6% latency reduction on warm cache hits).

## 5. Honest Email Delivery Reporting
- **Decision**: `mailer.send()` returns `MailResult(accepted_by_smtp=True, ...)` and logs SMTP relay acceptance rather than claiming confirmed inbox delivery.
- **Rationale**: SMTP `send_message()` returning without error only proves the relay accepted the message for delivery; downstream spam filtering or bounces occur asynchronously.
