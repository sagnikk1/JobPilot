"""Fetch jobs from public ATS APIs. No auth, no scraping, no ToS risk."""
from __future__ import annotations

import html
import logging
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

import requests

from .log import get_logger, log_event

logger = get_logger("jobhunt.fetch")

UA = {"User-Agent": "jobpilot/1.0 (personal job search agent)"}
TIMEOUT: tuple[float, float] = (5.0, 15.0)
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_PAGES = 20

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n{3,}")
_INLINE_WS = re.compile(r"\s+")


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<\s*(br|/p|/div|/li|/h[1-6])\s*/?>", "\n", text, flags=re.I)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = _WS.sub(" ", text)
    text = _NL.sub("\n\n", text)
    return text.strip()


def _norm_inline(raw: str | None) -> str:
    if not raw:
        return ""
    return _INLINE_WS.sub(" ", str(raw)).strip()


@dataclass
class Job:
    job_id: str          # stable global id for dedupe: "<ats>:<slug>:<id>"
    ats: str
    company: str
    title: str
    location: str
    url: str
    description: str
    posted_at: str | None = None
    salary: str | None = None
    # filled in later by the pipeline
    score: float | None = None
    reason: str | None = None
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    recommendation: str | None = None
    draft: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FetchMetrics:
    total_fetched: int = 0
    parsed_ok: int = 0
    duplicates_detected: int = 0
    unique_retained: int = 0
    total_duration_s: float = 0.0
    provider_durations: dict[str, list[float]] = field(default_factory=dict)
    failed_requests: int = 0
    retry_count: int = 0
    cache_hits: int = 0

    def avg_provider_latency(self) -> dict[str, float]:
        return {
            ats: (sum(times) / len(times) if times else 0.0)
            for ats, times in self.provider_durations.items()
        }


# --------------------------------------------------------------------------
# Adapters. Each takes the raw JSON body and returns list[Job].
# Keeping parse separate from HTTP is what makes offline testing possible.
# --------------------------------------------------------------------------

def parse_greenhouse(slug: str, company: str, body: Any) -> list[Job]:
    out = []
    for j in (body or {}).get("jobs", []):
        loc = (j.get("location") or {}).get("name") or ""
        out.append(Job(
            job_id=f"greenhouse:{slug}:{j.get('id')}",
            ats="greenhouse",
            company=_norm_inline(company),
            title=_norm_inline(j.get("title")),
            location=_norm_inline(loc),
            url=(j.get("absolute_url") or "").strip(),
            description=strip_html(j.get("content")),
            posted_at=j.get("updated_at") or j.get("first_published"),
        ))
    return out


def parse_lever(slug: str, company: str, body: Any) -> list[Job]:
    out = []
    for j in (body or []):
        cats = j.get("categories") or {}
        # Lever splits the JD across descriptionPlain + a `lists` array.
        chunks = [j.get("descriptionPlain") or strip_html(j.get("description"))]
        for lst in (j.get("lists") or []):
            chunks.append(str(lst.get("text") or ""))
            chunks.append(strip_html(lst.get("content")))
        chunks.append(j.get("additionalPlain") or strip_html(j.get("additional")))
        ts = j.get("createdAt")
        posted = None
        if isinstance(ts, (int, float)):
            posted = time.strftime("%Y-%m-%d", time.gmtime(ts / 1000))
        out.append(Job(
            job_id=f"lever:{slug}:{j.get('id')}",
            ats="lever",
            company=_norm_inline(company),
            title=_norm_inline(j.get("text")),
            location=_norm_inline(cats.get("location")),
            url=(j.get("hostedUrl") or j.get("applyUrl") or "").strip(),
            description="\n\n".join(c for c in chunks if c).strip(),
            posted_at=posted,
            salary=cats.get("commitment"),
        ))
    return out


def parse_ashby(slug: str, company: str, body: Any) -> list[Job]:
    out = []
    for j in (body or {}).get("jobs", []):
        if j.get("isListed") is False:
            continue
        comp = j.get("compensation") or {}
        salary = None
        summary = comp.get("compensationTierSummary") or comp.get("summaryComponents")
        if isinstance(summary, str):
            salary = summary
        out.append(Job(
            job_id=f"ashby:{slug}:{j.get('id')}",
            ats="ashby",
            company=_norm_inline(company),
            title=_norm_inline(j.get("title")),
            location=_norm_inline(j.get("location")),
            url=(j.get("jobUrl") or j.get("applyUrl") or "").strip(),
            description=(j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")) or "").strip(),
            posted_at=j.get("publishedAt"),
            salary=salary,
        ))
    return out


ENDPOINTS = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", parse_greenhouse),
    "lever":      ("https://api.lever.co/v0/postings/{slug}?mode=json", parse_lever),
    "ashby":      ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", parse_ashby),
}

# Thread-safe in-memory response cache: (ats, slug) -> (timestamp, list[Job])
_BOARD_CACHE: dict[tuple[str, str], tuple[float, list[Job]]] = {}
_CACHE_LOCK = threading.Lock()


def clear_board_cache() -> None:
    with _CACHE_LOCK:
        _BOARD_CACHE.clear()


def _retry_delay(attempt: int, retry_after: str | None = None, base_backoff: float = 0.5) -> float:
    if retry_after:
        try:
            return max(0.0, min(30.0, float(retry_after)))
        except ValueError:
            pass
    return min(16.0, base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25))


def _request_with_retry(
    sess: Any,
    url: str,
    timeout: float | tuple[float, float] = TIMEOUT,
    max_retries: int = 2,
    base_backoff: float = 0.5,
) -> tuple[Any | None, int, bool]:
    """Perform GET with bounded retries on 429/5xx/network errors.

    Returns (response_or_none, retries_used, failed_flag).
    """
    retries = 0
    for attempt in range(max_retries + 1):
        try:
            r = sess.get(url, headers=UA, timeout=timeout)
            if r.status_code == 200:
                return r, retries, False
            if r.status_code in RETRYABLE_STATUS and attempt < max_retries:
                retries += 1
                delay = _retry_delay(attempt, r.headers.get("Retry-After"), base_backoff)
                time.sleep(delay)
                continue
            return r, retries, True
        except (requests.Timeout, requests.ConnectionError, requests.RequestException) as e:
            if attempt < max_retries:
                retries += 1
                time.sleep(_retry_delay(attempt, None, base_backoff))
                continue
            log_event(logger, logging.WARNING, "request failed after retries", url=url, error=type(e).__name__)
            return None, retries, True
    return None, retries, True


def _next_page_url(ats: str, base_url: str, body: Any, page: int) -> str | None:
    """Detect pagination cursors/links in ATS responses."""
    if isinstance(body, dict):
        if ats == "greenhouse":
            meta = body.get("meta") or {}
            next_p = meta.get("next_page") or body.get("next_page")
            if next_p:
                sep = "&" if "?" in base_url else "?"
                return f"{base_url}{sep}page={next_p}"
        elif ats == "ashby":
            if body.get("moreDataAvailable") and body.get("nextCursor"):
                sep = "&" if "?" in base_url else "?"
                return f"{base_url}{sep}cursor={body['nextCursor']}"
    return None


def fetch_board(
    ats: str,
    slug: str,
    company: str | None = None,
    session: requests.Session | None = None,
    *,
    timeout: float | tuple[float, float] = TIMEOUT,
    max_retries: int = 2,
    base_backoff: float = 0.5,
    cache_ttl_s: float = 0.0,
    metrics: dict[str, int] | None = None,
) -> list[Job]:
    """Hit one company's public board with retry/pagination. Returns [] on failure."""
    if ats not in ENDPOINTS:
        raise ValueError(f"unknown ATS: {ats}")

    cache_key = (ats, slug)
    if cache_ttl_s > 0:
        with _CACHE_LOCK:
            cached = _BOARD_CACHE.get(cache_key)
            if cached and (time.monotonic() - cached[0]) < cache_ttl_s:
                if metrics is not None:
                    metrics["cache_hits"] = metrics.get("cache_hits", 0) + 1
                return list(cached[1])

    url_tpl, parser = ENDPOINTS[ats]
    base_url = url_tpl.format(slug=slug)
    sess = session or requests
    all_jobs: list[Job] = []
    next_url: str | None = base_url
    page = 1

    while next_url and page <= MAX_PAGES:
        r, retries, failed = _request_with_retry(
            sess, next_url, timeout=timeout, max_retries=max_retries, base_backoff=base_backoff
        )
        if metrics is not None:
            metrics["retries"] = metrics.get("retries", 0) + retries
        if r is None or failed:
            if r is not None and r.status_code != 200:
                print(f"  ! {ats}/{slug} -> HTTP {r.status_code}")
            if metrics is not None:
                metrics["failed"] = metrics.get("failed", 0) + 1
            break
        try:
            body = r.json()
            parsed = parser(slug, company or slug, body)
        except Exception as e:
            print(f"  ! {ats}/{slug} -> {type(e).__name__}: {e}")
            if metrics is not None:
                metrics["failed"] = metrics.get("failed", 0) + 1
            break

        all_jobs.extend(parsed)
        next_url = _next_page_url(ats, base_url, body, page)
        page += 1

    if cache_ttl_s > 0 and all_jobs:
        with _CACHE_LOCK:
            _BOARD_CACHE[cache_key] = (time.monotonic(), list(all_jobs))

    return all_jobs


def fetch_all_with_metrics(
    companies: Iterable[dict],
    *,
    max_workers: int = 5,
    max_retries: int = 2,
    base_backoff: float = 0.5,
    cache_ttl_s: float = 300.0,
    timeout: float | tuple[float, float] = TIMEOUT,
    deduplicate: bool = True,
) -> tuple[list[Job], FetchMetrics]:
    """Fetch all configured boards concurrently with bounded workers and return (jobs, metrics)."""
    from .dedupe import deduplicate_jobs

    t0 = time.perf_counter()
    company_list = list(companies)
    metrics = FetchMetrics()
    raw_jobs: list[Job] = []
    lock = threading.Lock()
    local = threading.local()

    def _get_session() -> requests.Session:
        sess = getattr(local, "session", None)
        if sess is None:
            sess = requests.Session()
            local.session = sess
        return sess

    def _worker(c: dict) -> tuple[dict, list[Job], float, dict[str, int]]:
        ats = c["ats"]
        slug = c["slug"]
        board_metrics: dict[str, int] = {"retries": 0, "failed": 0, "cache_hits": 0}
        bt0 = time.perf_counter()
        got = fetch_board(
            ats,
            slug,
            c.get("name"),
            session=_get_session(),
            timeout=timeout,
            max_retries=max_retries,
            base_backoff=base_backoff,
            cache_ttl_s=cache_ttl_s,
            metrics=board_metrics,
        )
        elapsed = time.perf_counter() - bt0
        return c, got, elapsed, board_metrics

    workers = max(1, min(max_workers, len(company_list) or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_worker, c) for c in company_list]
        for fut in as_completed(futures):
            c, got, elapsed, b_metrics = fut.result()
            ats = c["ats"]
            with lock:
                metrics.provider_durations.setdefault(ats, []).append(elapsed)
                metrics.retry_count += b_metrics.get("retries", 0)
                metrics.failed_requests += b_metrics.get("failed", 0)
                metrics.cache_hits += b_metrics.get("cache_hits", 0)
                if got:
                    print(f"  {c.get('name') or c['slug']:<28} {len(got):>4} jobs  ({ats})")
                raw_jobs.extend(got)

    metrics.total_fetched = len(raw_jobs)
    metrics.parsed_ok = len(raw_jobs)

    if deduplicate:
        dedupe_res = deduplicate_jobs(raw_jobs)
        metrics.duplicates_detected = dedupe_res.duplicates_detected
        retained = dedupe_res.unique_jobs
    else:
        retained = raw_jobs

    metrics.unique_retained = len(retained)
    metrics.total_duration_s = time.perf_counter() - t0
    log_event(
        logger,
        logging.INFO,
        "fetch_all complete",
        boards=len(company_list),
        fetched=metrics.total_fetched,
        unique=metrics.unique_retained,
        duplicates=metrics.duplicates_detected,
        retries=metrics.retry_count,
        failed=metrics.failed_requests,
        duration_s=round(metrics.total_duration_s, 3),
    )
    return retained, metrics


def fetch_all(
    companies: Iterable[dict],
    sleep: float = 0.0,
    *,
    max_workers: int = 5,
    cache_ttl_s: float = 300.0,
) -> list[Job]:
    """Backward-compatible wrapper returning only the list of unique Jobs."""
    del sleep  # kept for signature compatibility; bounded concurrency replaces fixed sleeps
    jobs, _ = fetch_all_with_metrics(
        companies, max_workers=max_workers, cache_ttl_s=cache_ttl_s
    )
    return jobs
