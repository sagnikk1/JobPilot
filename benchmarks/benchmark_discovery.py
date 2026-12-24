"""Benchmark: ATS Job Discovery (Baseline sequential vs Optimised concurrent+retry+cache)."""
from __future__ import annotations

import contextlib
import io
import time
from typing import Any
from unittest.mock import patch

from benchmarks._baseline import fetch as base_fetch
from benchmarks.common import (
    environment_info,
    summarize_timings,
    throughput_improvement_pct,
    time_improvement_pct,
    write_csv,
    write_json,
)
from benchmarks.datasets.generate_datasets import generate_ats_payloads
from jobhunt import fetch as opt_fetch


class _MockResponse:
    def __init__(self, status_code: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = ""

    def json(self) -> Any:
        return self._payload


def _make_mock_get(payload_by_slug: dict[str, Any], simulated_latency_s: float = 0.02):
    def _mock_get(url: str, headers=None, timeout=None):
        time.sleep(simulated_latency_s)
        for slug, body in payload_by_slug.items():
            if f"/{slug}/" in url or url.endswith(f"/{slug}?mode=json") or url.endswith(f"/{slug}?includeCompensation=true"):
                return _MockResponse(200, body)
        return _MockResponse(404, {})

    return _mock_get


def run_benchmark(sizes: tuple[int, ...] = (25, 50, 100, 250), iterations: int = 5) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    n_boards = 10

    for target_jobs in sizes:
        jobs_per_board = max(1, target_jobs // n_boards)
        boards = generate_ats_payloads(n_boards=n_boards, jobs_per_board=jobs_per_board)
        companies = [b[0] for b in boards]
        payload_map = {b[0]["slug"]: b[1] for b in boards}
        mock_get = _make_mock_get(payload_map, simulated_latency_s=0.015)

        base_times: list[float] = []
        base_fetched = 0
        opt_times: list[float] = []
        opt_fetched = 0
        opt_unique = 0
        opt_failed = 0
        opt_retries = 0
        provider_latencies: dict[str, list[float]] = {}

        for _ in range(iterations):
            with patch("requests.Session.get", side_effect=mock_get), contextlib.redirect_stdout(io.StringIO()):
                t0 = time.perf_counter()
                b_jobs = base_fetch.fetch_all(companies, sleep=0.05)
                base_times.append(time.perf_counter() - t0)
                base_fetched = len(b_jobs)

            opt_fetch.clear_board_cache()
            with patch("requests.Session.get", side_effect=mock_get), contextlib.redirect_stdout(io.StringIO()):
                _, metrics = opt_fetch.fetch_all_with_metrics(
                    companies, max_workers=5, cache_ttl_s=0.0, deduplicate=True
                )
                opt_times.append(metrics.total_duration_s)
                opt_fetched = metrics.total_fetched
                opt_unique = metrics.unique_retained
                opt_failed = metrics.failed_requests
                opt_retries = metrics.retry_count
                for ats, durs in metrics.provider_durations.items():
                    provider_latencies.setdefault(ats, []).extend(durs)

        b_sum = summarize_timings(base_times)
        o_sum = summarize_timings(opt_times)
        b_tput = round(base_fetched / (b_sum["mean_ms"] / 1000.0), 2)
        o_tput = round(opt_fetched / (o_sum["mean_ms"] / 1000.0), 2)

        rows.append({
            "input_jobs": opt_fetched,
            "boards": n_boards,
            "iterations": iterations,
            "mode": "mocked_http_15ms",
            "baseline_mean_ms": b_sum["mean_ms"],
            "baseline_p50_ms": b_sum["p50_ms"],
            "baseline_p95_ms": b_sum["p95_ms"],
            "baseline_jobs_per_sec": b_tput,
            "optimised_mean_ms": o_sum["mean_ms"],
            "optimised_p50_ms": o_sum["p50_ms"],
            "optimised_p95_ms": o_sum["p95_ms"],
            "optimised_jobs_per_sec": o_tput,
            "unique_retained": opt_unique,
            "failed_requests": opt_failed,
            "retry_count": opt_retries,
            "latency_improvement_pct": time_improvement_pct(b_sum["mean_ms"], o_sum["mean_ms"]),
            "throughput_improvement_pct": throughput_improvement_pct(b_tput, o_tput),
            "avg_provider_ms": {k: round((sum(v) / len(v)) * 1000.0, 2) for k, v in provider_latencies.items()},
        })

    result = {
        "benchmark": "discovery",
        "mode": "mocked_http",
        "environment": environment_info(),
        "results": rows,
    }
    write_json("discovery.json", result)
    csv_rows = [{k: (str(v) if isinstance(v, dict) else v) for k, v in r.items()} for r in rows]
    write_csv("discovery.csv", csv_rows)
    return result


if __name__ == "__main__":
    import json
    print(json.dumps(run_benchmark(), indent=2))
