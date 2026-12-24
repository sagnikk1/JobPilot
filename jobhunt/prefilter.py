"""Deterministic filter that runs BEFORE any LLM call.

This is the whole cost story: ~2000 raw jobs -> ~40 candidates for ~0 rupees,
so the LLM only ever reads jobs that already passed title + location + freshness.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

from .fetch import Job
from .log import get_logger, log_event

logger = get_logger("jobhunt.prefilter")

REMOTE_HINTS = ("remote", "anywhere", "work from home", "wfh", "distributed")


def _compile_patterns(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in patterns]


def _any_match(compiled: list[re.Pattern[str]], text: str) -> bool:
    return any(p.search(text) for p in compiled)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    v = value.replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.fromisoformat(v) if fmt is None else datetime.strptime(v, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def prefilter(jobs: list[Job], cfg: dict) -> list[Job]:
    inc = _compile_patterns(cfg.get("include_titles") or [r"."])
    exc = _compile_patterns(cfg.get("exclude_titles") or [])
    locs = [l.lower() for l in (cfg.get("locations") or [])]
    allow_remote = bool(cfg.get("allow_remote", True))
    max_age = cfg.get("max_age_days")
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age) if max_age else None

    kept, stats = [], {"title": 0, "location": 0, "age": 0}
    for j in jobs:
        if not _any_match(inc, j.title) or (exc and _any_match(exc, j.title)):
            stats["title"] += 1
            continue

        if locs:
            hay = f"{j.location} {j.title}".lower()
            is_remote = allow_remote and any(h in hay for h in REMOTE_HINTS)
            if not is_remote and not any(l in hay for l in locs):
                stats["location"] += 1
                continue

        if cutoff:
            posted = _parse_date(j.posted_at)
            if posted and posted < cutoff:
                stats["age"] += 1
                continue

        kept.append(j)

    log_event(
        logger,
        logging.INFO,
        "prefilter complete",
        input=len(jobs),
        kept=len(kept),
        dropped_title=stats["title"],
        dropped_location=stats["location"],
        dropped_stale=stats["age"],
    )
    print(f"  prefilter: {len(jobs)} -> {len(kept)} "
          f"(dropped title={stats['title']} location={stats['location']} stale={stats['age']})")
    return kept
