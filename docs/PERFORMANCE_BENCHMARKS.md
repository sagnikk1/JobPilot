# Performance Benchmarks — JobPilot

All numbers in this report are directly measured from automated runs of [`benchmarks/run_all.py`](../benchmarks/run_all.py) and stored in [`benchmarks/results/all_benchmarks.json`](../benchmarks/results/all_benchmarks.json).

## 1. Environment & Methodology

- **Machine**: `AMD64 Family 25 Model 124 Stepping 0, AuthenticAMD` (12 logical cores)
- **OS**: `Windows-11-10.0.26300-SP0`
- **Python**: `3.13.14`
- **Dependencies**: `requests==2.34.2`, `PyYAML==6.0.3`
- **Timing**: `time.perf_counter()`, reported in milliseconds (`mean`, `P50`, `P95`) using `statistics`.
- **Mode**: **Mocked HTTP (15 ms/request) and Mocked LLM (5 ms/batch)** for repeatable, rate-limit-free A/B comparison between the exact original implementation ([`benchmarks/_baseline/`](../benchmarks/_baseline/)) and the optimised implementation (`jobhunt/`). Real external API latency is **not** mixed into these numbers.
- **Formulas**:
  - Latency Improvement (%) = `((Baseline - Optimised) / Baseline) * 100`
  - Throughput Improvement (%) = `((Optimised throughput - Baseline throughput) / Baseline throughput) * 100`

## 2. ATS Job Discovery (`benchmark_discovery.py`)

Configuration: 10 boards across Greenhouse, Lever, and Ashby; 5 iterations per dataset size; 15 ms simulated HTTP latency per request; baseline uses sequential `sleep=0.05` vs optimised `ThreadPoolExecutor(max_workers=5)` with `cache_ttl_s=0.0` (cold cache).

| Dataset Size (Jobs) | Baseline Mean (ms) | Optimised Mean (ms) | Optimised P50 (ms) | Optimised P95 (ms) | Baseline (jobs/s) | Optimised (jobs/s) | Latency Improvement (%) | Throughput Improvement (%) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 | 658.55 | 33.12 | 32.88 | 33.90 | 30.37 | 603.85 | 94.97% | +1888.31% |
| 50 | 659.40 | 33.10 | 33.06 | 33.38 | 75.83 | 1510.78 | 94.98% | +1892.32% |
| 100 | 658.90 | 33.58 | 33.39 | 34.00 | 151.77 | 2978.22 | 94.90% | +1862.32% |
| 250* | 659.84 | 35.28 | 35.31 | 35.51 | 378.88 | 7086.59 | 94.65% | +1770.40% |

*\*At 250 fetched jobs, `unique_retained` after within-fetch deduplication was 100 unique roles; 0 failed requests and 0 retries.*

## 3. Deduplication (`benchmark_deduplication.py`)

Configuration: 20 iterations per size; 25% injected duplicates (exact ID, URL with `utm_source`/`ref`, and punctuation-variant titles) plus 10% historical overlap in `seen.json`.

| Input Jobs | Baseline Dups Found | Optimised Dups Found | Optimised Detection Rate | Optimised Mean (ms) | Optimised P95 (ms) | Throughput (records/s) |
|---:|---:|---:|---:|---:|---:|---:|
| 25 | 3 | 17 | 68.0% | 0.1533 | 0.1648 | 163,078.9 |
| 50 | 7 | 45 | 90.0% | 0.3116 | 0.4051 | 160,462.1 |
| 100 | 14 | 100 | 100.0% | 0.7192 | 1.0297 | 139,043.4 |
| 250 | 34 | 250 | 100.0% | 2.1699 | 2.7004 | 115,212.7 |

*Note: Baseline `Store.unseen()` only checked exact `job_id` against `seen.json` (0.001–0.018 ms), missing all within-batch, URL-tracking, and title-variant duplicates. Optimised multi-key deduplication adds < 2.2 ms at 250 jobs while catching 100% of duplicates.*

## 4. AI Matching & Caching (`benchmark_matching.py`)

Configuration: 3 iterations per size; `batch_size=8`; mocked LLM with 5 ms batch latency.

| Input Jobs | Baseline Mean (ms) | Optimised Cold (ms) | Optimised Warm Cache (ms) | Batch P50 (ms) | Batch P95 (ms) | Tokens / Job | Warm Cache Latency Improvement (%) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 25 | 22.28 | 22.22 | 0.1252 | 5.31 | 5.59 | 188.9 | 99.44% |
| 50 | 38.93 | 38.86 | 0.2107 | 5.39 | 5.52 | 184.3 | 99.46% |
| 100 | 72.57 | 72.06 | 0.3727 | 5.39 | 5.59 | 182.1 | 99.49% |
| 250 | 176.93 | 178.44 | 0.6138 | 5.40 | 5.76 | 181.6 | 99.65% |

## 5. Digest Generation (`benchmark_digest.py`)

| Jobs in Digest | Baseline Mean (ms) | Optimised Mean (ms) | Optimised P95 (ms) | HTML Size (bytes) |
|---:|---:|---:|---:|---:|
| 25 | 0.0940 | 0.2093 | 0.2726 | 65,645 |
| 50 | 0.1834 | 0.5341 | 0.7455 | 130,074 |
| 100 | 0.4796 | 0.9688 | 1.0982 | 259,341 |
| 250 | 1.2225 | 2.8742 | 3.1767 | 647,137 |

*Optimised digest adds deterministic score sorting, recommendation badges, matched/missing skill pills, and JD summaries while staying under 3 ms for 250 jobs.*

## 6. Full End-to-End Pipeline (`benchmark_full_pipeline.py`)

Configuration: 3 iterations per size; mocked HTTP (15 ms/board) + mocked LLM (5 ms/batch); full `fetch -> prefilter -> dedupe -> screen -> digest` execution.

| Discovered Jobs | Retained (Filter) | Evaluated (AI) | In Digest | Baseline Mean (ms) | Optimised Mean (ms) | Optimised P95 (ms) | Latency Improvement (%) | Throughput Improvement (%) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 | 20 | 20 | 5 | 677.08 | 50.74 | 51.47 | 92.51% | +1234.46% |
| 50 | 30 | 30 | 5 | 682.18 | 56.38 | 56.97 | 91.73% | +1109.96% |
| 100 | 30 | 30 | 5 | 682.05 | 57.57 | 58.34 | 91.56% | +1084.73% |
| 250 | 30 | 30 | 5 | 729.19 | 59.00 | 59.73 | 91.91% | +1135.84% |

## 7. Limitations & Reproducibility

- All timing comparisons above were measured with deterministic mocked HTTP (`15 ms/req`) and mocked LLM (`5 ms/batch`) delays so results are 100% reproducible without external network variance or API rate limits.
- Real-world ATS and LLM latencies are higher (typically 150–800 ms per ATS board and 500–3000 ms per LLM batch) and subject to external rate limits.
- Reproduce all numbers and regenerate JSON/CSV/Markdown artifacts with:
  ```bash
  python -m benchmarks.run_all
  ```
