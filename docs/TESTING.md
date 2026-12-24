# Testing Guide — JobPilot

## Running the Test Suite

```bash
pytest -v
```

All 80 tests are deterministic, offline (using mocked HTTP and LLM stubs), and complete in < 0.25s.

## Test Coverage

| Test File | Scope | Count |
|---|---|---:|
| [`tests/test_parsers.py`](../tests/test_parsers.py) | HTML stripping, Greenhouse/Lever/Ashby JSON parsing, title/location/freshness prefiltering | 26 |
| [`tests/test_llm.py`](../tests/test_llm.py) | Resilient JSON parsing, batched screening, clamping, drafting fallbacks, keyword stub, provider resolution | 37 |
| [`tests/test_dedupe.py`](../tests/test_dedupe.py) | Exact ID, canonical URL tracking-param stripping, title punctuation, different-location & different-company isolation, missing IDs, multi-run `Store` | 7 |
| [`tests/test_enhancements.py`](../tests/test_enhancements.py) | HTTP 429 retry + `Retry-After`, board cache, Ashby pagination, `validate_screen_item`, `MatchCache`, provider timeout retries, digest sorting/skills, SMTP `MailResult`, config validation, full CLI `--mock` run | 10 |
| **Total** | | **80** |

## Latest Observed Run

- Command: `pytest -v`
- Result: **80 passed in 0.19s** (0 failed, 0 skipped).
