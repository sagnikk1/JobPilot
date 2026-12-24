"""Multi-key job deduplication: exact ID, canonical URL, and composite fingerprint."""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .fetch import Job
from .log import get_logger, log_event

logger = get_logger("jobhunt.dedupe")

_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "gh_src", "lever-source", "ashby_jid", "ref", "source",
})
_NON_ALNUM = re.compile(r"[^a-z0-9\s]+")
_WS = re.compile(r"\s+")


def normalize_text(value: str | None) -> str:
    """Lowercase, strip punctuation noise, and collapse whitespace."""
    if not value:
        return ""
    cleaned = _NON_ALNUM.sub(" ", value.lower())
    return _WS.sub(" ", cleaned).strip()


def canonicalize_url(url: str | None) -> str:
    """Normalise an application URL by stripping tracking params and trailing slashes."""
    if not url:
        return ""
    raw = url.strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw.lower().rstrip("/")
    if not parsed.netloc:
        return raw.lower().rstrip("/")

    filtered_qs = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse((
        "https",
        parsed.netloc.lower(),
        clean_path,
        "",
        urlencode(sorted(filtered_qs)),
        "",
    ))


def job_fingerprint(job: Job) -> str | None:
    """Build a collision-safe fingerprint: (company, normalized_title, normalized_location).

    Returns None when company or title is missing so unrelated incomplete
    records are never merged accidentally.
    """
    comp = normalize_text(job.company)
    title = normalize_text(job.title)
    loc = normalize_text(job.location)
    if not comp or not title:
        return None
    return f"{comp}|{title}|{loc}"


@dataclass
class DedupeResult:
    unique_jobs: list[Job] = field(default_factory=list)
    total_input: int = 0
    duplicates_detected: int = 0
    by_reason: dict[str, int] = field(default_factory=lambda: {
        "job_id": 0,
        "canonical_url": 0,
        "fingerprint": 0,
    })
    duration_s: float = 0.0


def deduplicate_jobs(
    jobs: Iterable[Job],
    seen_data: dict[str, dict] | None = None,
) -> DedupeResult:
    """Deduplicate jobs within the current batch and against historical `seen_data`.

    Strategy (in priority order):
      1. Exact `job_id` (when non-empty).
      2. Canonical application `url` (when non-empty).
      3. Composite fingerprint `(company, normalized_title, normalized_location)`.
         Including location prevents merging genuinely different roles in
         different offices (e.g., Bangalore vs San Francisco).
    """
    t0 = time.perf_counter()
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    seen_fps: set[str] = set()

    if seen_data:
        for jid, row in seen_data.items():
            if jid:
                seen_ids.add(str(jid))
            c_url = row.get("canonical_url") or canonicalize_url(row.get("url"))
            if c_url:
                seen_urls.add(c_url)
            fp = row.get("fingerprint")
            if not fp and row.get("company") and row.get("title"):
                c = normalize_text(row.get("company"))
                t = normalize_text(row.get("title"))
                l = normalize_text(row.get("location"))
                if c and t:
                    fp = f"{c}|{t}|{l}"
            if fp:
                seen_fps.add(fp)

    res = DedupeResult()
    for job in jobs:
        res.total_input += 1
        jid = (job.job_id or "").strip()
        c_url = canonicalize_url(job.url)
        fp = job_fingerprint(job)

        reason: str | None = None
        if jid and jid in seen_ids:
            reason = "job_id"
        elif c_url and c_url in seen_urls:
            reason = "canonical_url"
        elif fp and fp in seen_fps:
            reason = "fingerprint"

        if reason is not None:
            res.duplicates_detected += 1
            res.by_reason[reason] += 1
            continue

        if jid:
            seen_ids.add(jid)
        if c_url:
            seen_urls.add(c_url)
        if fp:
            seen_fps.add(fp)
        res.unique_jobs.append(job)

    res.duration_s = time.perf_counter() - t0
    log_event(
        logger,
        logging.INFO,
        "deduplication complete",
        input=res.total_input,
        unique=len(res.unique_jobs),
        duplicates=res.duplicates_detected,
        duration_ms=round(res.duration_s * 1000, 3),
    )
    return res
