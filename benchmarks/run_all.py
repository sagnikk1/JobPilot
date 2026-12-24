"""Run all JobPilot benchmarks and generate JSON, CSV, and Markdown summary reports."""
from __future__ import annotations

from benchmarks import (
    benchmark_deduplication,
    benchmark_digest,
    benchmark_discovery,
    benchmark_full_pipeline,
    benchmark_matching,
)
from benchmarks.common import RESULTS_DIR, environment_info, write_json


def main() -> None:
    env = environment_info()
    disc = benchmark_discovery.run_benchmark()
    dedupe = benchmark_deduplication.run_benchmark()
    match = benchmark_matching.run_benchmark()
    dig = benchmark_digest.run_benchmark()
    full = benchmark_full_pipeline.run_benchmark()

    combined = {
        "environment": env,
        "discovery": disc["results"],
        "deduplication": dedupe["results"],
        "matching": match["results"],
        "matching_quality": match["quality_evaluation"],
        "digest": dig["results"],
        "full_pipeline": full["results"],
    }
    write_json("all_benchmarks.json", combined)

    md_lines = [
        "# JobPilot Benchmark Summary (Automated Run)",
        "",
        f"- **Timestamp (UTC)**: {env['timestamp_utc']}",
        f"- **OS**: {env['os']}",
        f"- **CPU**: {env['processor']} ({env['cpu_cores']} cores)",
        f"- **Python**: {env['python_version']}",
        f"- **Dependencies**: requests {env['dependencies']['requests']}, PyYAML {env['dependencies']['PyYAML']}",
        "",
        "> **Note**: All benchmarks below use deterministic mocked HTTP/LLM providers for repeatability.",
        "",
        "## 1. ATS Job Discovery (Mocked 15ms HTTP latency, 10 boards)",
        "| Jobs | Baseline Mean (ms) | Optimised Mean (ms) | Baseline (jobs/s) | Optimised (jobs/s) | Latency Improvement (%) | Throughput Improvement (%) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in disc["results"]:
        md_lines.append(
            f"| {r['input_jobs']} | {r['baseline_mean_ms']} | {r['optimised_mean_ms']} | "
            f"{r['baseline_jobs_per_sec']} | {r['optimised_jobs_per_sec']} | "
            f"{r['latency_improvement_pct']}% | {r['throughput_improvement_pct']}% |"
        )

    md_lines += [
        "",
        "## 2. Deduplication (25% injected duplicates + 10% historical overlap)",
        "| Jobs | Baseline Dups Found | Optimised Dups Found | Detection Rate | Optimised Mean (ms) | Throughput (rec/s) |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for r in dedupe["results"]:
        md_lines.append(
            f"| {r['input_jobs']} | {r['baseline_duplicates_detected']} | {r['optimised_duplicates_detected']} | "
            f"{r['duplicate_detection_rate_pct']}% | {r['optimised_mean_ms']} | {r['optimised_records_per_sec']} |"
        )

    md_lines += [
        "",
        "## 3. AI Matching (Mocked 5ms/batch LLM + Cache)",
        "| Jobs | Baseline Mean (ms) | Cold Mean (ms) | Warm Cache Mean (ms) | Batch P50 (ms) | Batch P95 (ms) | Warm Cache Speedup (%) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in match["results"]:
        md_lines.append(
            f"| {r['input_jobs']} | {r['baseline_mean_ms']} | {r['optimised_cold_mean_ms']} | "
            f"{r['optimised_warm_cache_mean_ms']} | {r['batch_p50_ms']} | {r['batch_p95_ms']} | "
            f"{r['warm_cache_improvement_pct']}% |"
        )

    md_lines += [
        "",
        "## 4. Full Pipeline (Mocked End-to-End)",
        "| Jobs | Retained | Evaluated | In Digest | Baseline Mean (ms) | Optimised Mean (ms) | Latency Improvement (%) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in full["results"]:
        md_lines.append(
            f"| {r['input_jobs']} | {r['jobs_retained_after_filter']} | {r['jobs_evaluated_by_ai']} | "
            f"{r['jobs_in_digest']} | {r['baseline_mean_ms']} | {r['optimised_mean_ms']} | "
            f"{r['latency_improvement_pct']}% |"
        )

    out_md = RESULTS_DIR / "BENCHMARK_SUMMARY.md"
    out_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"Wrote benchmark results to {RESULTS_DIR}")


if __name__ == "__main__":
    main()
