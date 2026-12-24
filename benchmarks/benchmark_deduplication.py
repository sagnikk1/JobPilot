"""Benchmark: Job Deduplication (Baseline Store.unseen vs Optimised multi-key dedupe)."""
from __future__ import annotations

import time
from typing import Any

from benchmarks._baseline import store as base_store
from benchmarks.common import (
    environment_info,
    summarize_timings,
    time_improvement_pct,
    write_csv,
    write_json,
)
from benchmarks.datasets.generate_datasets import generate_jobs
from jobhunt.dedupe import deduplicate_jobs


def run_benchmark(sizes: tuple[int, ...] = (25, 50, 100, 250), iterations: int = 20) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []

    for n in sizes:
        jobs = generate_jobs(n, duplicate_rate=0.25)
        # Seed historical seen store with 10% of jobs to test cross-run + within-batch dedupe.
        hist_seed = {j.job_id: {"url": j.url, "company": j.company, "title": j.title, "location": j.location}
                     for j in jobs[: max(1, n // 10)]}

        b_store = base_store.Store(path="__nonexistent_bench_seen__.json")
        b_store.data = dict(hist_seed)

        base_times: list[float] = []
        opt_times: list[float] = []
        base_retained = 0
        opt_retained = 0
        opt_dups = 0
        dup_reasons: dict[str, int] = {}

        for _ in range(iterations):
            t0 = time.perf_counter()
            b_out = b_store.unseen(jobs)
            base_times.append(time.perf_counter() - t0)
            base_retained = len(b_out)

            res = deduplicate_jobs(jobs, seen_data=hist_seed)
            opt_times.append(res.duration_s)
            opt_retained = len(res.unique_jobs)
            opt_dups = res.duplicates_detected
            dup_reasons = res.by_reason

        b_sum = summarize_timings(base_times)
        o_sum = summarize_timings(opt_times)
        base_dups = n - base_retained
        o_tput = round(n / (o_sum["mean_ms"] / 1000.0), 1) if o_sum["mean_ms"] > 0 else 0.0

        rows.append({
            "input_jobs": n,
            "iterations": iterations,
            "baseline_mean_ms": b_sum["mean_ms"],
            "baseline_p95_ms": b_sum["p95_ms"],
            "baseline_duplicates_detected": base_dups,
            "baseline_unique_retained": base_retained,
            "optimised_mean_ms": o_sum["mean_ms"],
            "optimised_p50_ms": o_sum["p50_ms"],
            "optimised_p95_ms": o_sum["p95_ms"],
            "optimised_records_per_sec": o_tput,
            "optimised_duplicates_detected": opt_dups,
            "optimised_unique_retained": opt_retained,
            "duplicate_detection_rate_pct": round((opt_dups / n) * 100.0, 2),
            "by_reason": dup_reasons,
            "time_delta_pct": time_improvement_pct(b_sum["mean_ms"], o_sum["mean_ms"]),
        })

    result = {
        "benchmark": "deduplication",
        "mode": "deterministic_in_memory",
        "environment": environment_info(),
        "results": rows,
    }
    write_json("deduplication.json", result)
    csv_rows = [{k: (str(v) if isinstance(v, dict) else v) for k, v in r.items()} for r in rows]
    write_csv("deduplication.csv", csv_rows)
    return result


if __name__ == "__main__":
    import json
    print(json.dumps(run_benchmark(), indent=2))
