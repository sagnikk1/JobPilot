"""Tests for multi-key job deduplication and Store persistence."""
from __future__ import annotations

from jobhunt.dedupe import canonicalize_url, deduplicate_jobs
from jobhunt.fetch import Job
from jobhunt.store import Store


def _job(
    job_id: str = "greenhouse:acme:1",
    company: str = "Acme",
    title: str = "Backend Engineer",
    location: str = "Bengaluru, India",
    url: str = "https://boards.greenhouse.io/acme/jobs/1",
) -> Job:
    return Job(
        job_id=job_id,
        ats="greenhouse",
        company=company,
        title=title,
        location=location,
        url=url,
        description="Go, Python, Kubernetes.",
    )


def test_exact_job_id_duplicate_is_removed():
    j1 = _job("greenhouse:acme:1")
    j2 = _job("greenhouse:acme:1")
    res = deduplicate_jobs([j1, j2])
    assert len(res.unique_jobs) == 1
    assert res.duplicates_detected == 1
    assert res.by_reason["job_id"] == 1


def test_canonical_url_strips_tracking_params():
    u1 = canonicalize_url("https://boards.greenhouse.io/acme/jobs/1?utm_source=linkedin&ref=top")
    u2 = canonicalize_url("http://boards.greenhouse.io/acme/jobs/1/")
    assert u1 == u2

    j1 = _job("gh:acme:1", url="https://boards.greenhouse.io/acme/jobs/1?utm_source=x")
    j2 = _job("gh:acme:2", url="https://boards.greenhouse.io/acme/jobs/1/")
    res = deduplicate_jobs([j1, j2])
    assert len(res.unique_jobs) == 1
    assert res.by_reason["canonical_url"] == 1


def test_similar_titles_with_punctuation_and_spacing_deduplicate():
    j1 = _job("gh:acme:1", title="Software Engineer II, Backend", url="https://example.com/1")
    j2 = _job("lever:acme:9", title="  Software Engineer II - Backend!! ", url="https://example.com/2")
    res = deduplicate_jobs([j1, j2])
    assert len(res.unique_jobs) == 1
    assert res.by_reason["fingerprint"] == 1


def test_different_locations_are_not_merged():
    j1 = _job("gh:acme:1", location="Bengaluru, India", url="https://example.com/1")
    j2 = _job("gh:acme:2", location="San Francisco, CA", url="https://example.com/2")
    res = deduplicate_jobs([j1, j2])
    assert len(res.unique_jobs) == 2
    assert res.duplicates_detected == 0


def test_different_companies_are_not_merged():
    j1 = _job("gh:acme:1", company="Acme", url="https://example.com/1")
    j2 = _job("gh:beta:2", company="Beta", url="https://example.com/2")
    res = deduplicate_jobs([j1, j2])
    assert len(res.unique_jobs) == 2
    assert res.duplicates_detected == 0


def test_missing_identifiers_do_not_crash_or_merge_unrelated_jobs():
    j1 = _job(job_id="", company="", title="Backend Engineer", url="")
    j2 = _job(job_id="", company="", title="Frontend Engineer", url="")
    res = deduplicate_jobs([j1, j2])
    assert len(res.unique_jobs) == 2
    assert res.duplicates_detected == 0


def test_repeated_discovery_runs_against_store(tmp_path):
    seen_path = tmp_path / "seen.json"
    store = Store(seen_path)

    run1 = [
        _job("gh:acme:1", url="https://example.com/1"),
        _job("gh:acme:2", title="SRE", url="https://example.com/2"),
    ]
    unseen1 = store.unseen(run1)
    assert len(unseen1) == 2
    store.record(unseen1, emailed=False)

    # Second run: one exact repeat, one URL-tracking repeat, one genuinely new job
    store2 = Store(seen_path)
    run2 = [
        _job("gh:acme:1", url="https://example.com/1"),
        _job("gh:acme:999", title="SRE", url="https://example.com/2?utm_source=gh"),
        _job("gh:acme:3", title="Platform Engineer", url="https://example.com/3"),
    ]
    res2 = store2.unseen_with_metrics(run2)
    assert len(res2.unique_jobs) == 1
    assert res2.unique_jobs[0].job_id == "gh:acme:3"
    assert res2.duplicates_detected == 2
