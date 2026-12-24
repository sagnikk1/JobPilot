"""Tests for discovery retries/pagination/cache, AI validation/cache, digest, mailer, config, and CLI."""
from __future__ import annotations

import json
import smtplib
from unittest.mock import MagicMock, patch

import pytest
import requests

from jobhunt import cli, digest, fetch, llm, mailer
from jobhunt.config import ConfigError, validate_companies, validate_config
from jobhunt.fetch import Job
from jobhunt.providers import GeminiProvider, LLMError


class _Resp:
    def __init__(self, status_code: int, payload=None, headers=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._payload


def test_fetch_board_retries_on_429_and_caches():
    fetch.clear_board_cache()
    calls = {"n": 0}

    def fake_get(url, headers=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _Resp(429, headers={"Retry-After": "0"})
        return _Resp(200, {"jobs": [
            {"id": 10, "title": "  Backend   Engineer ", "location": {"name": "Bengaluru"},
             "absolute_url": "https://boards.greenhouse.io/acme/jobs/10", "content": "<p>Go</p>"}
        ]})

    sess = MagicMock()
    sess.get.side_effect = fake_get
    metrics = {}
    jobs = fetch.fetch_board("greenhouse", "acme", "Acme", session=sess, max_retries=2, base_backoff=0.0, cache_ttl_s=60.0, metrics=metrics)
    assert len(jobs) == 1
    assert jobs[0].title == "Backend Engineer"
    assert metrics["retries"] == 1

    # Second call within TTL hits cache without calling session.get
    jobs_cached = fetch.fetch_board("greenhouse", "acme", "Acme", session=sess, cache_ttl_s=60.0, metrics=metrics)
    assert len(jobs_cached) == 1
    assert calls["n"] == 2
    assert metrics["cache_hits"] == 1


def test_fetch_board_supports_ashby_pagination():
    fetch.clear_board_cache()
    pages = {
        0: _Resp(200, {
            "moreDataAvailable": True,
            "nextCursor": "cur2",
            "jobs": [{"id": "a1", "title": "SWE 1", "location": "Remote", "isListed": True, "jobUrl": "https://a/1", "descriptionPlain": "Go"}],
        }),
        1: _Resp(200, {
            "moreDataAvailable": False,
            "jobs": [{"id": "a2", "title": "SWE 2", "location": "Remote", "isListed": True, "jobUrl": "https://a/2", "descriptionPlain": "Python"}],
        }),
    }
    idx = {"i": 0}

    def fake_get(url, headers=None, timeout=None):
        r = pages[idx["i"]]
        idx["i"] += 1
        return r

    sess = MagicMock()
    sess.get.side_effect = fake_get
    jobs = fetch.fetch_board("ashby", "demo", "Demo", session=sess)
    assert [j.job_id for j in jobs] == ["ashby:demo:a1", "ashby:demo:a2"]


def test_validate_screen_item_handles_malformed_and_missing_fields():
    norm, valid = llm.validate_screen_item({
        "score": "not-a-number",
        "matched_skills": ["Go", None, "  Python "],
        "missing_skills": "invalid-type",
        "explanation": "Strong fit",
        "recommendation": "INVALID",
    })
    assert valid is False
    assert norm["score"] == 0.0
    assert norm["matched_skills"] == ["Go", "Python"]
    assert norm["missing_skills"] == []
    assert norm["recommendation"] == "skip"


def test_match_cache_avoids_duplicate_llm_calls(tmp_path):
    cache_path = tmp_path / "cache.json"
    cache = llm.MatchCache(cache_path)
    calls = {"n": 0}

    class StubProv:
        last_usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}

        def complete(self, model, system, user, max_tokens, json_mode=False):
            calls["n"] += 1
            return json.dumps([{
                "job_id": "gh:acme:1",
                "score": 8.5,
                "matched_skills": ["Go"],
                "missing_skills": [],
                "explanation": "Good match.",
                "recommendation": "strong_match",
            }])

    job = Job("gh:acme:1", "greenhouse", "Acme", "Backend Engineer", "Bengaluru", "https://a/1", "Go Kubernetes")
    profile = {"core_skills": ["Go"]}

    m1 = llm.ScreenMetrics()
    llm.screen([job], profile, provider=StubProv(), model="gemini-2.0-flash", cache=cache, metrics=m1)
    assert calls["n"] == 1
    assert m1.cache_hits == 0
    assert job.recommendation == "strong_match"

    # Reload cache from disk and run again -> 0 LLM calls
    cache2 = llm.MatchCache(cache_path)
    job2 = Job("gh:acme:1", "greenhouse", "Acme", "Backend Engineer", "Bengaluru", "https://a/1", "Go Kubernetes")
    m2 = llm.ScreenMetrics()
    llm.screen([job2], profile, provider=StubProv(), model="gemini-2.0-flash", cache=cache2, metrics=m2)
    assert calls["n"] == 1
    assert m2.cache_hits == 1
    assert job2.score == 8.5


def test_provider_retries_on_timeout_then_fails_cleanly(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    prov = GeminiProvider()
    with patch("requests.post", side_effect=requests.Timeout("timed out")), patch("time.sleep"):
        with pytest.raises(LLMError, match="Timeout"):
            prov.complete("gemini-2.0-flash", "", "hi", 100)


def test_digest_sorts_by_score_and_renders_skills():
    j_low = Job("id:1", "lever", "A", "Role Low", "BLR", "https://a", "desc", score=7.1, matched_skills=["Go"], recommendation="good_match")
    j_high = Job("id:2", "lever", "B", "Role High", "BLR", "https://b", "desc", score=9.2, matched_skills=["Go", "K8s"], missing_skills=["Rust"], recommendation="strong_match")
    res = digest.build_with_metrics([j_low, j_high], scanned=10, candidates=2, stats={"tracked": 2, "applied": 0})
    assert res.job_count == 2
    assert res.html_doc.index("Role High") < res.html_doc.index("Role Low")
    assert "Strong Match" in res.html_doc
    assert "Rust" in res.html_doc


def test_mailer_returns_smtp_acceptance_result(monkeypatch):
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASS", "app-pass")
    monkeypatch.setenv("MAIL_TO", "recv@example.com")

    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    mock_smtp.send_message.return_value = {}

    with patch("smtplib.SMTP", return_value=mock_smtp):
        res = mailer.send("Subject", "<p>Hi</p>")
    assert res.accepted_by_smtp is True
    assert res.recipient == "recv@example.com"
    mock_smtp.starttls.assert_called_once()
    mock_smtp.login.assert_called_once_with("sender@example.com", "app-pass")


def test_mailer_propagates_smtp_errors(monkeypatch):
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASS", "bad")
    with patch("smtplib.SMTP", side_effect=smtplib.SMTPAuthenticationError(535, b"Auth failed")):
        with pytest.raises(smtplib.SMTPAuthenticationError):
            mailer.send("Subject", "<p>Hi</p>")


def test_config_validation_catches_bad_regex_and_ats():
    with pytest.raises(ConfigError, match="invalid regex"):
        validate_config({"filters": {"include_titles": ["[unclosed"]}})
    with pytest.raises(ConfigError, match="score_threshold"):
        validate_config({"score_threshold": 15})
    with pytest.raises(ConfigError, match="invalid ats"):
        validate_companies([{"ats": "workday", "slug": "acme"}])
    assert validate_companies([{"ats": "greenhouse", "slug": "stripe"}])[0]["slug"] == "stripe"


def test_cli_full_mock_pipeline(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.yaml"
    digest_path = tmp_path / "digest.html"
    tracker_path = tmp_path / "tracker.csv"
    seen_path = tmp_path / "seen.json"
    cfg_path.write_text(
        f"seen_file: {seen_path.as_posix()}\n"
        f"digest_file: {digest_path.as_posix()}\n"
        f"tracker_csv: {tracker_path.as_posix()}\n"
        "filters:\n"
        "  include_titles: ['engineer']\n"
        "  locations: ['bangalore', 'bengaluru', 'india']\n"
        "  allow_remote: true\n"
        "score_threshold: 5.0\n",
        encoding="utf-8",
    )
    rc = cli.main(["--config", str(cfg_path), "run", "--mock", "--scorer", "keyword"])
    assert rc == 0
    assert digest_path.exists()
    assert tracker_path.exists()
    assert seen_path.exists()
