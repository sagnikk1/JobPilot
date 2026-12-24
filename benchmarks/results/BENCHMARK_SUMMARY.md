# JobPilot Benchmark Summary (Automated Run)

- **Timestamp (UTC)**: 2026-12-22T07:08:24+00:00
- **OS**: Windows-11-10.0.26300-SP0
- **CPU**: AMD64 Family 25 Model 124 Stepping 0, AuthenticAMD (12 cores)
- **Python**: 3.13.14
- **Dependencies**: requests 2.34.2, PyYAML 6.0.3

> **Note**: All benchmarks below use deterministic mocked HTTP/LLM providers for repeatability.

## 1. ATS Job Discovery (Mocked 15ms HTTP latency, 10 boards)
| Jobs | Baseline Mean (ms) | Optimised Mean (ms) | Baseline (jobs/s) | Optimised (jobs/s) | Latency Improvement (%) | Throughput Improvement (%) |
|---:|---:|---:|---:|---:|---:|---:|
| 20 | 658.5491 | 33.121 | 30.37 | 603.85 | 94.97% | 1888.31% |
| 50 | 659.3975 | 33.0955 | 75.83 | 1510.78 | 94.98% | 1892.32% |
| 100 | 658.8963 | 33.5771 | 151.77 | 2978.22 | 94.9% | 1862.32% |
| 250 | 659.8351 | 35.2779 | 378.88 | 7086.59 | 94.65% | 1770.4% |

## 2. Deduplication (25% injected duplicates + 10% historical overlap)
| Jobs | Baseline Dups Found | Optimised Dups Found | Detection Rate | Optimised Mean (ms) | Throughput (rec/s) |
|---:|---:|---:|---:|---:|---:|
| 25 | 3 | 17 | 68.0% | 0.1533 | 163078.9 |
| 50 | 7 | 45 | 90.0% | 0.3116 | 160462.1 |
| 100 | 14 | 100 | 100.0% | 0.7192 | 139043.4 |
| 250 | 34 | 250 | 100.0% | 2.1699 | 115212.7 |

## 3. AI Matching (Mocked 5ms/batch LLM + Cache)
| Jobs | Baseline Mean (ms) | Cold Mean (ms) | Warm Cache Mean (ms) | Batch P50 (ms) | Batch P95 (ms) | Warm Cache Speedup (%) |
|---:|---:|---:|---:|---:|---:|---:|
| 25 | 22.2802 | 22.2215 | 0.1252 | 5.3123 | 5.588 | 99.44% |
| 50 | 38.934 | 38.8601 | 0.2107 | 5.3906 | 5.5224 | 99.46% |
| 100 | 72.5701 | 72.061 | 0.3727 | 5.3948 | 5.586 | 99.49% |
| 250 | 176.9305 | 178.4427 | 0.6138 | 5.4001 | 5.7562 | 99.65% |

## 4. Full Pipeline (Mocked End-to-End)
| Jobs | Retained | Evaluated | In Digest | Baseline Mean (ms) | Optimised Mean (ms) | Latency Improvement (%) |
|---:|---:|---:|---:|---:|---:|---:|
| 20 | 20 | 20 | 5 | 677.0838 | 50.7353 | 92.51% |
| 50 | 30 | 30 | 5 | 682.1845 | 56.3838 | 91.73% |
| 100 | 30 | 30 | 5 | 682.0499 | 57.569 | 91.56% |
| 250 | 30 | 30 | 5 | 729.1856 | 59.0031 | 91.91% |
