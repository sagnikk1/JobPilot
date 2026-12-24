"""Benchmark: HTML Digest Generation (Baseline vs Optimised sorted + skill-pill digest)."""
from __future__ import annotations

import time
from typing import Any

from benchmarks._baseline import digest as base_digest
from benchmarks.common import (
    environment_info,
    summarize_timings,
    time_improvement_pct,
    write_csv,
    write_json,
)
from benchmarks.datasets.generate_datasets import generate_jobs
from jobhunt import digest as opt_digest


def run_benchmark(sizes: tuple[int, ...] = (25, 50, 100, 250), iterations: int = 20) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    stats = {"tracked": 500, "emailed": 450, "applied": 12}

    for n in sizes:
        jobs = generate_jobs(n, duplicate_rate=0.0)
        for idx, j in enumerate(jobs):
            j.score = round(5.0 + (idx % 50) / 10.0, 1)
            j.matched_skills = ["Go", "Python", "Kubernetes"]
            j.missing_skills = ["Rust"] if idx % 2 == 0 else []
            j.recommendation = "strong_match" if j.score >= 8.5 else "good_match"
            j.reason = "Strong backend distributed systems alignment."

        base_times: list[float] = []
        opt_times: list[float] = []
        html_bytes = 0

        for _ in range(iterations):
            t0 = time.perf_counter()
            _, b_html = base_digest.build(jobs, scanned=n * 4, candidates=n, stats=stats)
            base_times.append(time.perf_counter() - t0)

            res = opt_digest.build_with_metrics(jobs, scanned=n * 4, candidates=n, stats=stats)
            opt_times.append(res.duration_s)
            html_bytes = len(res.html_doc.encode("utf-8"))

        b_sum = summarize_timings(base_times)
        o_sum = summarize_timings(opt_times)
        rows.append({
            "input_jobs": n,
            "iterations": iterations,
            "baseline_mean_ms": b_sum["mean_ms"],
            "baseline_p95_ms": b_sum["p95_ms"],
            "optimised_mean_ms": o_sum["mean_ms"],
            "optimised_p50_ms": o_sum["p50_ms"],
            "optimised_p95_ms": o_sum["p95_ms"],
            "html_size_bytes": html_bytes,
            "time_delta_pct": time_improvement_pct(b_sum["mean_ms"], o_sum["mean_ms"]),
        })

    result = {
        "benchmark": "digest",
        "mode": "deterministic_in_memory",
        "environment": environment_info(),
        "results": rows,
    }
    write_json("digest.json", result)
    write_csv("digest.csv", rows)
    return result


if __name__ == "__main__":
    import json
    print(json.dumps(run_benchmark(), indent=2))
