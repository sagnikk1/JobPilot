"""Two-stage LLM layer: cheap screen over everything, rich draft for the top few.

Cost lives here, so the two stages are deliberately lopsided:

  screen  batch ~8 jobs per call, JD truncated to ~1400 chars, cheapest model
  draft   one call per job, ~6000 chars of JD, best model, only for the top ~5

Both stages take an optional (provider, model) pair so tests can inject a stub
and so you can point screening at Groq while drafting stays on Claude.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fetch import Job
from .log import get_logger, log_event
from .providers import LLMError, Provider, resolve

logger = get_logger("jobhunt.llm")

_FENCE_OPEN = re.compile(r"^\s*```(?:json|JSON)?\s*", re.M)
_FENCE_CLOSE = re.compile(r"\s*```\s*$", re.M)

DRAFT_KEYS = ("fit_summary", "tailored_bullets", "gaps", "cover_note", "questions_to_ask")
VALID_RECOMMENDATIONS = frozenset({"strong_match", "good_match", "stretch", "skip"})

# Output ceilings per stage.
SCREEN_MAX_TOKENS = 4000
DRAFT_MAX_TOKENS = 8000
PROFILE_MAX_TOKENS = 4000

# Published reference pricing (USD per 1M tokens: input, output) for cost estimation.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "claude-haiku-4-5-20251001": (0.80, 4.00),
    "claude-sonnet-5": (3.00, 15.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float | None:
    """Estimate API cost in USD from documented per-1M token rates."""
    rates = MODEL_PRICING_PER_1M.get(model)
    if rates is None:
        return None
    in_rate, out_rate = rates
    return (prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0


def parse_json(raw: str) -> Any:
    """Parse a model reply that is *supposed* to be JSON."""
    if raw is None:
        raise ValueError("empty model reply")
    cleaned = _FENCE_CLOSE.sub("", _FENCE_OPEN.sub("", raw)).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    candidates = []
    for opener, closer in (("[", "]"), ("{", "}")):
        i, k = cleaned.find(opener), cleaned.rfind(closer)
        if i != -1 and k > i:
            candidates.append((i, cleaned[i:k + 1]))
    for _, blob in sorted(candidates):
        try:
            return json.loads(blob)
        except json.JSONDecodeError:
            continue
    raise ValueError(f"could not parse JSON from model reply: {cleaned[:300]!r}")


def _as_list(payload: Any) -> list[dict]:
    """Accept [ {...} ], { "jobs": [...] }, or a bare { ... }."""
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        for key in ("jobs", "results", "scores", "items"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [p for p in inner if isinstance(p, dict)]
        return [payload]
    raise ValueError(f"expected a JSON array of results, got {type(payload).__name__}")


def _default_recommendation(score: float) -> str:
    if score >= 8.5:
        return "strong_match"
    if score >= 7.0:
        return "good_match"
    if score >= 5.0:
        return "stretch"
    return "skip"


def _clean_str_list(val: Any) -> list[str]:
    if not isinstance(val, list):
        return []
    return [str(x).strip() for x in val if x is not None and str(x).strip()]


def validate_screen_item(item: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Validate and normalise one structured screening item.

    Returns (normalised_dict, is_strictly_valid).
    """
    valid = True
    raw_score = item.get("score")
    try:
        score = float(raw_score)
        if not math.isfinite(score):
            raise ValueError("non-finite score")
        score = max(0.0, min(10.0, score))
    except (TypeError, ValueError):
        score = 0.0
        valid = False

    matched = _clean_str_list(item.get("matched_skills"))
    missing = _clean_str_list(item.get("missing_skills"))
    explanation = str(item.get("explanation") or item.get("reason") or "").strip()
    rec = str(item.get("recommendation") or "").strip().lower()
    if rec not in VALID_RECOMMENDATIONS:
        rec = _default_recommendation(score)

    return {
        "score": score,
        "matched_skills": matched,
        "missing_skills": missing,
        "explanation": explanation,
        "recommendation": rec,
    }, valid


class MatchCache:
    """Safe content-addressed cache for AI screening results."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self._data: dict[str, dict[str, Any]] = {}
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._data = loaded
            except json.JSONDecodeError:
                self._data = {}

    @staticmethod
    def make_key(profile_blob: str, job: Job, jd_chars: int, model: str) -> str:
        raw = f"{model}|{job.job_id}|{job.title}|{job.description[:jd_chars]}|{profile_blob}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict[str, Any] | None:
        return self._data.get(key)

    def set(self, key: str, value: dict[str, Any]) -> None:
        self._data[key] = value

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8"
            )

    def __len__(self) -> int:
        return len(self._data)


@dataclass
class ScreenMetrics:
    total_jobs: int = 0
    cache_hits: int = 0
    llm_calls: int = 0
    failed_batches: int = 0
    invalid_items: int = 0
    latencies_s: list[float] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


# ---------------------------------------------------------------- profile ---

PROFILE_PROMPT = """Extract a structured job-search profile from this resume.

Return ONLY a JSON object, no prose, no markdown fences:
{
  "name": str,
  "current_title": str,
  "years_experience": number,
  "core_skills": [str],        // 10-20, most load-bearing first
  "domains": [str],            // e.g. "distributed systems", "CDN", "frontend"
  "notable_projects": [str],   // one line each, with impact if stated
  "education": str,
  "target_titles": [str],      // roles this person should realistically aim at
  "seniority": str             // intern | new-grad | junior | mid | senior | staff
}"""


def build_profile(resume_bytes: bytes | None = None, resume_text: str | None = None,
                  is_pdf: bool = False, provider: Provider | None = None,
                  model: str | None = None) -> dict:
    """Resume (PDF or text) -> profile.json. Uses the draft-stage model."""
    if provider is None or model is None:
        provider, model = resolve("draft")

    if is_pdf and resume_bytes:
        try:
            raw = provider.complete_document(
                model, PROFILE_PROMPT, resume_bytes, PROFILE_MAX_TOKENS)
        except LLMError as e:
            raise LLMError(
                f"{e}\nTip: export your resume to .txt and re-run, or set "
                f"DRAFT_PROVIDER=anthropic|gemini for PDF support."
            ) from e
    else:
        raw = provider.complete(
            model, "", f"{PROFILE_PROMPT}\n\n--- RESUME ---\n{resume_text or ''}",
            PROFILE_MAX_TOKENS, json_mode=True)

    profile = parse_json(raw)
    if not isinstance(profile, dict):
        raise ValueError("profile extraction did not return a JSON object")
    return profile


# ----------------------------------------------------------------- screen ---

SCREEN_SYSTEM = """You screen job postings for one candidate. You are strict and evidence-based.

Evaluate each job across:
- Required skills & technology compatibility
- Preferred skills & candidate project relevance
- Job role relevance & experience/seniority compatibility
- Explicit missing skills

Rules:
1. Never fabricate candidate experience or qualifications not in the profile.
2. Score 0-10 on fit (this is a relevance score, NOT a probability of getting hired):
   9-10  strong_match: candidate clears core bar and role aligns closely
   7-8   good_match: solid fit, worth applying
   5-6   stretch: plausible but real gaps
   0-4   skip: wrong seniority, wrong stack, or hard requirement missing
3. Penalise seniority mismatch hard in both directions.
4. Do not inflate scores to be encouraging. Most postings are a 4.

Return ONLY a JSON array, one object per job, no prose:
[{
  "job_id": str,
  "score": number,
  "matched_skills": [str],
  "missing_skills": [str],
  "explanation": str,
  "recommendation": "strong_match" | "good_match" | "stretch" | "skip"
}]
Echo `job_id` back exactly as given. `explanation` is one concise sentence (max 25 words)."""


def _apply_screen_result(job: Job, parsed: dict[str, Any]) -> None:
    job.score = parsed["score"]
    job.matched_skills = list(parsed["matched_skills"])
    job.missing_skills = list(parsed["missing_skills"])
    job.reason = parsed["explanation"]
    job.recommendation = parsed["recommendation"]


def screen(
    jobs: list[Job],
    profile: dict,
    batch_size: int = 8,
    jd_chars: int = 1400,
    provider: Provider | None = None,
    model: str | None = None,
    *,
    cache: MatchCache | None = None,
    metrics: ScreenMetrics | None = None,
) -> list[Job]:
    """Stage 1: score every surviving job. Mutates and returns `jobs`."""
    if provider is None or model is None:
        provider, model = resolve("screen")
    batch_size = max(1, int(batch_size))
    profile_blob = json.dumps(profile, ensure_ascii=False, sort_keys=True)
    m = metrics if metrics is not None else ScreenMetrics()
    m.total_jobs = len(jobs)

    # Serve cached evaluations first so we never make redundant LLM calls.
    pending: list[Job] = []
    key_by_id: dict[str, str] = {}
    for j in jobs:
        if cache is not None:
            ckey = MatchCache.make_key(profile_blob, j, jd_chars, model)
            key_by_id[j.job_id] = ckey
            hit = cache.get(ckey)
            if hit is not None:
                _apply_screen_result(j, hit)
                m.cache_hits += 1
                continue
        pending.append(j)

    for start in range(0, len(pending), batch_size):
        batch = pending[start:start + batch_size]
        payload = [{
            "job_id": j.job_id,
            "company": j.company,
            "title": j.title,
            "location": j.location,
            "description": j.description[:jd_chars],
        } for j in batch]

        n = start // batch_size + 1
        t0 = time.perf_counter()
        try:
            m.llm_calls += 1
            raw = provider.complete(
                model, SCREEN_SYSTEM,
                f"CANDIDATE PROFILE:\n{profile_blob}\n\n"
                f"JOBS:\n{json.dumps(payload, ensure_ascii=False)}",
                SCREEN_MAX_TOKENS, json_mode=True,
            )
            m.latencies_s.append(time.perf_counter() - t0)
            usage = getattr(provider, "last_usage", None)
            if isinstance(usage, dict):
                m.prompt_tokens += int(usage.get("prompt_tokens", 0) or 0)
                m.completion_tokens += int(usage.get("completion_tokens", 0) or 0)
                m.total_tokens += int(usage.get("total_tokens", 0) or 0)

            results: dict[str, dict[str, Any]] = {}
            for r in _as_list(parse_json(raw)):
                jid = r.get("job_id")
                if jid:
                    results[str(jid)] = r
        except (LLMError, ValueError, KeyError, TypeError) as e:
            m.latencies_s.append(time.perf_counter() - t0)
            m.failed_batches += 1
            log_event(logger, logging.WARNING, "screen batch failed", batch=n, error=type(e).__name__)
            print(f"  ! screen batch {n} failed ({type(e).__name__}: {e}) — skipping")
            continue

        for j in batch:
            r = results.get(j.job_id)
            if not r:
                continue
            normalised, is_valid = validate_screen_item(r)
            if not is_valid:
                m.invalid_items += 1
            _apply_screen_result(j, normalised)
            if cache is not None:
                cache.set(key_by_id[j.job_id], normalised)

        print(f"  screened {min(start + batch_size, len(pending))}/{len(pending)}")

    if cache is not None:
        cache.save()

    return jobs


# ------------------------------------------------------------------ draft ---

DRAFT_SYSTEM = """You prepare an application kit for one job.

Hard rule: never invent experience. Every claim must trace to something in the
candidate profile. If the profile does not support a claim, it goes in `gaps`,
not in a bullet.

Return ONLY a JSON object, no prose:
{
  "fit_summary": str,          // 2 sentences: why this is worth their time
  "tailored_bullets": [str],   // 3-4 resume bullets rewritten for THIS job,
                               // using only real experience from the profile,
                               // each with a concrete artefact or number
  "gaps": [str],               // 1-3 honest gaps, each with how to address it
  "cover_note": str,           // 120-160 words. Plain. No "I am writing to
                               // express my interest", no "I am excited to",
                               // no flattery about the company's mission.
                               // Open with a concrete reason they fit this role.
  "questions_to_ask": [str]    // 2 sharp questions that show they read the JD
}"""


def draft(jobs: list[Job], profile: dict, jd_chars: int = 6000,
          provider: Provider | None = None, model: str | None = None) -> list[Job]:
    """Stage 2: full kit for the shortlist. One call per job, best model."""
    if provider is None or model is None:
        provider, model = resolve("draft")
    profile_blob = json.dumps(profile, ensure_ascii=False)

    for j in jobs:
        try:
            raw = provider.complete(
                model, DRAFT_SYSTEM,
                f"CANDIDATE PROFILE:\n{profile_blob}\n\n"
                f"JOB: {j.title} at {j.company} ({j.location or 'location not stated'})\n"
                f"URL: {j.url}\n\n{j.description[:jd_chars]}",
                DRAFT_MAX_TOKENS, json_mode=True,
            )
            kit = parse_json(raw)
            if not isinstance(kit, dict):
                raise ValueError("draft did not return a JSON object")
            j.draft = {
                "fit_summary": str(kit.get("fit_summary") or ""),
                "tailored_bullets": [str(b) for b in (kit.get("tailored_bullets") or [])],
                "gaps": [str(g) for g in (kit.get("gaps") or [])],
                "cover_note": str(kit.get("cover_note") or ""),
                "questions_to_ask": [str(q) for q in (kit.get("questions_to_ask") or [])],
            }
            print(f"  drafted {j.title} @ {j.company}")
        except (LLMError, ValueError, KeyError, TypeError) as e:
            print(f"  ! draft failed for {j.job_id} ({type(e).__name__}: {e})")
            j.draft = {k: ("" if k in ("fit_summary", "cover_note") else []) for k in DRAFT_KEYS}

    return jobs


# ------------------------------------------------- offline scorer (no API) ---

def keyword_screen(jobs: list[Job], profile: dict, **_) -> list[Job]:
    """DEV ONLY. Token-overlap stand-in so the pipeline runs with no API key."""
    skills = [s for s in profile.get("core_skills", []) if s]
    titles = [t.lower() for t in profile.get("target_titles", []) if t]
    for j in jobs:
        blob = f"{j.title} {j.description}".lower()
        hits = sorted(s for s in skills if s.lower() in blob)
        misses = sorted(s for s in skills if s.lower() not in blob)
        overlap = len(hits) / max(len(skills), 1)
        title_bonus = 2.5 if any(t in j.title.lower() for t in titles) else 0.0
        score = round(min(10.0, overlap * 12 + title_bonus), 1)
        j.score = score
        j.matched_skills = hits[:8]
        j.missing_skills = misses[:5]
        j.recommendation = _default_recommendation(score)
        j.reason = ("[keyword stub] matched: " + ", ".join(hits[:5])) if hits \
            else "[keyword stub] no skill overlap"
    return jobs
