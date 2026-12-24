"""Shared timing, statistics, environment capture, and reporting utilities for benchmarks."""
from __future__ import annotations

import csv
import json
import os
import platform
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def environment_info() -> dict[str, Any]:
    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "os": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_cores": os.cpu_count(),
        "python_version": sys.version.split()[0],
        "dependencies": {
            "requests": requests.__version__,
            "PyYAML": yaml.__version__,
        },
    }


def percentile(values: list[float], p: float) -> float:
    """Linear-interpolated percentile for small or large sample lists."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(ordered) - 1)
    if f == c:
        return ordered[f]
    return ordered[f] + (ordered[c] - ordered[f]) * (k - f)


def summarize_timings(samples_s: list[float]) -> dict[str, float]:
    if not samples_s:
        return {"mean_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0, "stdev_ms": 0.0}
    ms = [s * 1000.0 for s in samples_s]
    return {
        "mean_ms": round(statistics.mean(ms), 4),
        "p50_ms": round(percentile(ms, 50), 4),
        "p95_ms": round(percentile(ms, 95), 4),
        "min_ms": round(min(ms), 4),
        "max_ms": round(max(ms), 4),
        "stdev_ms": round(statistics.stdev(ms), 4) if len(ms) > 1 else 0.0,
    }


def time_improvement_pct(baseline: float, optimised: float) -> float | None:
    if baseline <= 0:
        return None
    return round(((baseline - optimised) / baseline) * 100.0, 2)


def throughput_improvement_pct(baseline_tput: float, optimised_tput: float) -> float | None:
    if baseline_tput <= 0:
        return None
    return round(((optimised_tput - baseline_tput) / baseline_tput) * 100.0, 2)


def write_json(name: str, payload: dict[str, Any]) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / name
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def write_csv(name: str, rows: list[dict[str, Any]]) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / name
    if not rows:
        out.write_text("", encoding="utf-8")
        return out
    fieldnames = list(rows[0].keys())
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)
    return out
