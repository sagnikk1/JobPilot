"""Benchmark: Full End-to-End Pipeline (Mocked ATS + Mocked LLM, Baseline vs Optimised)."""
from __future__ import annotations

import contextlib
import io
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import patch

import yaml

from benchmarks._baseline import digest as base_digest
from benchmarks._baseline import fetch as base_fetch
from benchmarks._baseline import llm as base_llm
from benchmarks._baseline import prefilter as base_prefilter
from benchmarks._baseline import store as base_store
from benchmarks.benchmark_discovery import _make_mock_get
from benchmarks.benchmark_matching import EVAL_PATH, _MockLLMProvider
from benchmarks.common import (
    environment_info,
    summarize_timings,
    throughput_improvement_pct,
    time_improvement_pct,
    write_csv,
    write_json,
)
from benchmarks.datasets.generate_datasets import generate_ats_payloads
from jobhunt import digest as opt_digest
from jobhunt import fetch as opt_fetch
from jobhunt import llm as opt_llm
from jobhunt import prefilter as opt_prefilter
from jobhunt import store as opt_store

ROOT = Path(__file__).resolve().parent.parent


def run_benchmark(sizes: tuple[int, ...] = (25, 50, 100, 250), iterations: int = 3) -> dict[str, Any]:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    filters = cfg.get("filters", {})
    profile = json.loads(EVAL_PATH.read_text(encoding="utf-8"))["profile"]
    rows: list[dict[str, Any]] = []
    n_boards = 10

    for target_jobs in sizes:
        jobs_per_board = max(1, target_jobs // n_boards)
        boards = generate_ats_payloads(n_boards=n_boards, jobs_per_board=jobs_per_board)
        companies = [b[0] for b in boards]
        payload_map = {b[0]["slug"]: b[1] for b in boards}
        mock_get = _make_mock_get(payload_map, simulated_latency_s=0.015)

        base_times: list[float] = []
        opt_times: list[float] = []
        discovered = retained = evaluated = in_digest = 0

        for _ in range(iterations):
            # Baseline pipeline
            prov_b = _MockLLMProvider(latency_s=0.005, profile=profile)
            b_st = base_store.Store(path="__nonexistent_base__.json")
            with patch("requests.Session.get", side_effect=mock_get), contextlib.redirect_stdout(io.StringIO()):
                t0 = time.perf_counter()
                b_jobs = base_fetch.fetch_all(companies, sleep=0.05)
                b_filt = base_prefilter.prefilter(b_jobs, filters)
                b_new = b_st.unseen(b_filt)
                base_llm.screen(b_new, profile, batch_size=8, provider=prov_b, model="gemini-2.0-flash")
                b_short = sorted([j for j in b_new if (j.score or 0) >= 7.0], key=lambda j: j.score or 0, reverse=True)[:5]
                base_digest.build(b_short, len(b_jobs), len(b_new), b_st.stats())
                base_times.append(time.perf_counter() - t0)

            # Optimised pipeline
            opt_fetch.clear_board_cache()
            prov_o = _MockLLMProvider(latency_s=0.005, profile=profile)
            o_st = opt_store.Store(path="__nonexistent_opt__.json")
            with patch("requests.Session.get", side_effect=mock_get), contextlib.redirect_stdout(io.StringIO()):
                t0 = time.perf_counter()
                o_jobs, f_met = opt_fetch.fetch_all_with_metrics(companies, max_workers=5, cache_ttl_s=0.0)
                o_filt = opt_prefilter.prefilter(o_jobs, filters)
                o_new = o_st.unseen(o_filt)
                opt_llm.screen(o_new, profile, batch_size=8, provider=prov_o, model="gemini-2.0-flash")
                o_short = sorted([j for j in o_new if (j.score or 0) >= 7.0], key=lambda j: j.score or 0, reverse=True)[:5]
                opt_digest.build_with_metrics(o_short, len(o_jobs), len(o_new), o_st.stats())
                opt_times.append(time.perf_counter() - t0)

            discovered = f_met.total_fetched
            retained = len(o_filt)
            evaluated = len(o_new)
            in_digest = len(o_short)

        b_sum = summarize_timings(base_times)
        o_sum = summarize_timings(opt_times)
        b_tput = round(discovered / (b_sum["mean_ms"] / 1000.0), 2)
        o_tput = round(discovered / (o_sum["mean_ms"] / 1000.0), 2)

        rows.append({
            "input_jobs": discovered,
            "iterations": iterations,
            "mode": "mocked_http_15ms_and_mocked_llm_5ms",
            "jobs_retained_after_filter": retained,
            "jobs_evaluated_by_ai": evaluated,
            "jobs_in_digest": in_digest,
            "baseline_mean_ms": b_sum["mean_ms"],
            "optimised_mean_ms": o_sum["mean_ms"],
            "optimised_p50_ms": o_sum["p50_ms"],
            "optimised_p95_ms": o_sum["p95_ms"],
            "baseline_jobs_per_sec": b_tput,
            "optimised_jobs_per_sec": o_tput,
            "latency_improvement_pct": time_improvement_pct(b_sum["mean_ms"], o_sum["mean_ms"]),
            "throughput_improvement_pct": throughput_improvement_pct(b_tput, o_tput),
        })

    result = {
        "benchmark": "full_pipeline",
        "mode": "mocked_end_to_end",
        "environment": environment_info(),
        "results": rows,
    }
    write_json("full_pipeline.json", result)
    write_csv("full_pipeline.csv", rows)
    return result


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
