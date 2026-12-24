"""Benchmark: AI Job Matching (Latency, Cache, Structured Validation, and Human-Label Evaluation)."""
from __future__ import annotations

import contextlib
import io
import json
import time
from pathlib import Path
from typing import Any

from benchmarks._baseline import llm as base_llm
from benchmarks.common import (
    environment_info,
    summarize_timings,
    time_improvement_pct,
    write_csv,
    write_json,
)
from benchmarks.datasets.generate_datasets import generate_jobs
from jobhunt import llm as opt_llm
from jobhunt.fetch import Job
from jobhunt.providers import Provider

EVAL_PATH = Path(__file__).resolve().parent / "datasets" / "matching_eval.json"


class _MockLLMProvider(Provider):
    """Deterministic mock provider simulating realistic JSON responses & token counts."""

    name = "mock-gemini"

    def __init__(self, latency_s: float = 0.005, profile: dict | None = None) -> None:
        super().__init__()
        self.latency_s = latency_s
        self.profile = profile or {}
        self.skills = [s.lower() for s in self.profile.get("core_skills", [])]

    def complete(self, model: str, system: str, user: str, max_tokens: int,
                 json_mode: bool = False) -> str:
        time.sleep(self.latency_s)
        marker = "JOBS:\n"
        idx = user.find(marker)
        jobs_payload = json.loads(user[idx + len(marker):]) if idx != -1 else []
        out = []
        for j in jobs_payload:
            title = j.get("title", "")
            desc = j.get("description", "")
            blob = f"{title} {desc}".lower()
            matched = [s for s in self.profile.get("core_skills", []) if s.lower() in blob]
            is_senior_mismatch = any(w in title.lower() for w in ("staff", "principal", "manager"))
            is_wrong_field = any(w in title.lower() for w in ("frontend", "ios", "sales", "cobol", "data scientist", "machine learning scientist"))
            if is_senior_mismatch or is_wrong_field:
                score = 2.5
                rec = "skip"
            else:
                ratio = len(matched) / max(len(self.skills), 1)
                score = round(min(10.0, 5.5 + ratio * 9.0), 1)
                rec = "strong_match" if score >= 8.5 else "good_match" if score >= 7.0 else "stretch"
            out.append({
                "job_id": j["job_id"],
                "score": score,
                "matched_skills": matched[:8],
                "missing_skills": [] if score >= 7.0 else ["role-specific domain"],
                "explanation": f"Matched {len(matched)} core skills for {title}.",
                "recommendation": rec,
            })
        pt = max(100, len(user) // 4)
        ct = max(40, len(json.dumps(out)) // 4)
        self.last_usage = {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct}
        return json.dumps(out)


def evaluate_quality() -> dict[str, Any]:
    """Evaluate matching quality against the 16 human-reviewed pairs."""
    dataset = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    profile = dataset["profile"]
    cases = dataset["cases"]

    jobs_kw = [
        Job(job_id=c["job_id"], ats="eval", company=c["company"], title=c["title"],
            location=c["location"], url="", description=c["description"])
        for c in cases
    ]
    jobs_opt = [
        Job(job_id=c["job_id"], ats="eval", company=c["company"], title=c["title"],
            location=c["location"], url="", description=c["description"])
        for c in cases
    ]

    opt_llm.keyword_screen(jobs_kw, profile)
    provider = _MockLLMProvider(latency_s=0.0, profile=profile)
    metrics = opt_llm.ScreenMetrics()
    with contextlib.redirect_stdout(io.StringIO()):
        opt_llm.screen(jobs_opt, profile, batch_size=8, provider=provider, model="gemini-2.0-flash", metrics=metrics)

    def _clf_metrics(scored_jobs: list[Job]) -> dict[str, Any]:
        tp = fp = tn = fn = 0
        for job, case in zip(scored_jobs, cases):
            pred = (job.score or 0.0) >= 7.0
            truth = bool(case["human_relevant"])
            if pred and truth:
                tp += 1
            elif pred and not truth:
                fp += 1
            elif not pred and not truth:
                tn += 1
            else:
                fn += 1
        total = len(cases)
        acc = round((tp + tn) / total, 4) if total else 0.0
        prec = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
        rec = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
        return {"accuracy": acc, "precision": prec, "recall": rec, "tp": tp, "fp": fp, "tn": tn, "fn": fn}

    est_cost = opt_llm.estimate_cost_usd("gemini-2.0-flash", metrics.prompt_tokens, metrics.completion_tokens)
    return {
        "eval_dataset_size": len(cases),
        "note": "Evaluated with deterministic mock provider + keyword baseline against human-reviewed labels.",
        "keyword_baseline": _clf_metrics(jobs_kw),
        "optimised_structured_mock": {
            **_clf_metrics(jobs_opt),
            "invalid_structured_responses": metrics.invalid_items,
            "prompt_tokens": metrics.prompt_tokens,
            "completion_tokens": metrics.completion_tokens,
            "total_tokens": metrics.total_tokens,
            "estimated_cost_usd_gemini_2_0_flash": round(est_cost, 6) if est_cost is not None else None,
        },
    }


def run_benchmark(sizes: tuple[int, ...] = (25, 50, 100, 250), iterations: int = 3) -> dict[str, Any]:
    dataset = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    profile = dataset["profile"]
    rows: list[dict[str, Any]] = []

    for n in sizes:
        base_times: list[float] = []
        opt_cold_times: list[float] = []
        opt_warm_times: list[float] = []
        batch_latencies: list[float] = []
        total_tokens = 0
        invalid_items = 0
        failed_batches = 0

        for _ in range(iterations):
            jobs_b = generate_jobs(n, duplicate_rate=0.0)
            prov_b = _MockLLMProvider(latency_s=0.005, profile=profile)
            with contextlib.redirect_stdout(io.StringIO()):
                t0 = time.perf_counter()
                base_llm.screen(jobs_b, profile, batch_size=8, provider=prov_b, model="gemini-2.0-flash")
                base_times.append(time.perf_counter() - t0)

            jobs_o1 = generate_jobs(n, duplicate_rate=0.0)
            prov_o = _MockLLMProvider(latency_s=0.005, profile=profile)
            cache = opt_llm.MatchCache()
            m1 = opt_llm.ScreenMetrics()
            with contextlib.redirect_stdout(io.StringIO()):
                t0 = time.perf_counter()
                opt_llm.screen(jobs_o1, profile, batch_size=8, provider=prov_o, model="gemini-2.0-flash", cache=cache, metrics=m1)
                opt_cold_times.append(time.perf_counter() - t0)
            batch_latencies.extend(m1.latencies_s)
            total_tokens = m1.total_tokens
            invalid_items = m1.invalid_items
            failed_batches = m1.failed_batches

            jobs_o2 = generate_jobs(n, duplicate_rate=0.0)
            m2 = opt_llm.ScreenMetrics()
            with contextlib.redirect_stdout(io.StringIO()):
                t0 = time.perf_counter()
                opt_llm.screen(jobs_o2, profile, batch_size=8, provider=prov_o, model="gemini-2.0-flash", cache=cache, metrics=m2)
                opt_warm_times.append(time.perf_counter() - t0)

        b_sum = summarize_timings(base_times)
        c_sum = summarize_timings(opt_cold_times)
        w_sum = summarize_timings(opt_warm_times)
        batch_sum = summarize_timings(batch_latencies)

        rows.append({
            "input_jobs": n,
            "iterations": iterations,
            "mode": "mocked_llm_5ms_per_batch",
            "baseline_mean_ms": b_sum["mean_ms"],
            "optimised_cold_mean_ms": c_sum["mean_ms"],
            "optimised_warm_cache_mean_ms": w_sum["mean_ms"],
            "batch_avg_ms": batch_sum["mean_ms"],
            "batch_p50_ms": batch_sum["p50_ms"],
            "batch_p95_ms": batch_sum["p95_ms"],
            "tokens_per_run": total_tokens,
            "tokens_per_job": round(total_tokens / n, 1) if n else 0.0,
            "invalid_items": invalid_items,
            "failed_batches": failed_batches,
            "warm_cache_improvement_pct": time_improvement_pct(b_sum["mean_ms"], w_sum["mean_ms"]),
        })

    result = {
        "benchmark": "matching",
        "mode": "mocked_llm",
        "environment": environment_info(),
        "quality_evaluation": evaluate_quality(),
        "results": rows,
    }
    write_json("matching.json", result)
    write_csv("matching.csv", rows)
    return result


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
