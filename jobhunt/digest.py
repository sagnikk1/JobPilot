"""Build the daily HTML digest. Inline CSS only — Gmail strips <style> blocks."""
from __future__ import annotations

import html
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .fetch import Job
from .log import get_logger, log_event

logger = get_logger("jobhunt.digest")

BG = "#0f1115"
CARD = "#171a21"
LINE = "#262b36"
TEXT = "#e6e8ec"
MUTED = "#8b93a3"
ACCENT = "#7c9cff"


@dataclass
class DigestResult:
    subject: str
    html_doc: str
    job_count: int
    duration_s: float


def _badge(score: float | None) -> str:
    s = score or 0.0
    color = "#3fb950" if s >= 8.5 else "#d29922" if s >= 7 else "#8b949e"
    return (f'<span style="background:{color};color:#0f1115;font-weight:700;'
            f'padding:3px 9px;border-radius:999px;font-size:13px;">{s:.1f}</span>')


def _rec_badge(rec: str | None) -> str:
    if not rec:
        return ""
    labels = {
        "strong_match": ("Strong Match", "#3fb950"),
        "good_match": ("Good Match", "#7c9cff"),
        "stretch": ("Stretch", "#d29922"),
        "skip": ("Low Fit", "#8b949e"),
    }
    label, color = labels.get(rec, (rec.replace("_", " ").title(), "#8b949e"))
    return (f'<span style="border:1px solid {color};color:{color};font-weight:600;'
            f'padding:2px 8px;border-radius:999px;font-size:11px;margin-left:8px;">'
            f'{html.escape(label)}</span>')


def _pills(items: list[str], color: str) -> str:
    if not items:
        return ""
    spans = "".join(
        f'<span style="display:inline-block;background:#0d1017;border:1px solid {color};'
        f'color:{color};font-size:11px;padding:2px 8px;border-radius:999px;'
        f'margin:4px 6px 0 0;">{html.escape(s)}</span>'
        for s in items[:8]
    )
    return f'<div style="margin-top:6px;">{spans}</div>'


def _bullets(items: list[str]) -> str:
    if not items:
        return ""
    lis = "".join(
        f'<li style="margin:0 0 6px 0;color:{TEXT};font-size:14px;line-height:1.5;">'
        f'{html.escape(str(i))}</li>' for i in items)
    return f'<ul style="margin:8px 0 0 0;padding-left:18px;">{lis}</ul>'


def _section(label: str, body: str) -> str:
    if not body:
        return ""
    return (f'<div style="margin-top:14px;">'
            f'<div style="color:{MUTED};font-size:11px;letter-spacing:.09em;'
            f'text-transform:uppercase;font-weight:700;">{label}</div>{body}</div>')


def _summary_snippet(desc: str, limit: int = 240) -> str:
    clean = " ".join((desc or "").split())
    if len(clean) <= limit:
        return clean
    return clean[:limit].rsplit(" ", 1)[0] + "..."


def _card(j: Job) -> str:
    d = j.draft or {}
    meta_parts = [j.company, j.location or "—", j.ats]
    if j.salary:
        meta_parts.append(j.salary)
    meta = " · ".join(x for x in meta_parts if x)

    para = lambda t: (f'<p style="margin:8px 0 0 0;color:{TEXT};font-size:14px;'
                      f'line-height:1.6;">{html.escape(t)}</p>') if t else ""

    cover = d.get("cover_note")
    cover_html = ""
    if cover:
        cover_html = _section("Cover note (edit before sending)",
            f'<div style="margin-top:8px;padding:12px;background:#0d1017;'
            f'border:1px solid {LINE};border-radius:8px;color:{TEXT};font-size:14px;'
            f'line-height:1.6;white-space:pre-wrap;">{html.escape(cover)}</div>')

    jd_summary = ""
    if not d.get("fit_summary") and j.description:
        jd_summary = _section("Role summary", para(_summary_snippet(j.description)))

    skills_html = ""
    if j.matched_skills:
        skills_html += _section("Matched skills", _pills(j.matched_skills, "#3fb950"))
    if j.missing_skills:
        skills_html += _section("Missing skills", _pills(j.missing_skills, "#d29922"))

    return f"""
<div style="background:{CARD};border:1px solid {LINE};border-radius:12px;padding:18px;margin-bottom:14px;">
  <div style="display:flex;justify-content:space-between;align-items:flex-start;">
    <div style="font-size:17px;font-weight:700;color:{TEXT};">{html.escape(j.title)}{_rec_badge(j.recommendation)}</div>
    <div style="padding-left:12px;">{_badge(j.score)}</div>
  </div>
  <div style="color:{MUTED};font-size:13px;margin-top:5px;">{html.escape(meta)}</div>
  {para(j.reason or "")}
  {skills_html}
  {jd_summary}
  {_section("Why it fits", para(d.get("fit_summary", "")))}
  {_section("Resume bullets for this role", _bullets(d.get("tailored_bullets", [])))}
  {_section("Honest gaps", _bullets(d.get("gaps", [])))}
  {cover_html}
  {_section("Ask them", _bullets(d.get("questions_to_ask", [])))}
  <div style="margin-top:16px;">
    <a href="{html.escape(j.url)}" style="display:inline-block;background:{ACCENT};
       color:#0f1115;font-weight:700;font-size:14px;text-decoration:none;
       padding:10px 18px;border-radius:8px;">Open &amp; apply →</a>
    <span style="color:{MUTED};font-size:11px;margin-left:10px;">{html.escape(j.job_id)}</span>
  </div>
</div>"""


def build_with_metrics(
    jobs: list[Job], scanned: int, candidates: int, stats: dict
) -> DigestResult:
    t0 = time.perf_counter()
    ordered = sorted(
        jobs,
        key=lambda j: (-(j.score if j.score is not None else -1.0), j.title.lower()),
    )
    today = datetime.now().strftime("%d %b %Y")
    subject = (f"{len(ordered)} job{'s' if len(ordered) != 1 else ''} worth your time — {today}"
               if ordered else f"No new matches today — {today}")

    if ordered:
        body = "".join(_card(j) for j in ordered)
    else:
        body = (f'<div style="background:{CARD};border:1px solid {LINE};border-radius:12px;'
                f'padding:24px;color:{MUTED};font-size:14px;">Scanned {scanned} postings, '
                f'nothing cleared the bar today. Boards are quiet on weekends.</div>')

    html_doc = f"""<!doctype html><html><body style="margin:0;padding:20px;background:{BG};
font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
<div style="max-width:640px;margin:0 auto;">
  <div style="color:{TEXT};font-size:22px;font-weight:800;">JobPilot Digest</div>
  <div style="color:{MUTED};font-size:13px;margin:6px 0 20px 0;">
    {today} · scanned {scanned} postings · {candidates} passed filters ·
    {len(ordered)} made the cut<br>
    tracker: {stats.get('tracked', 0)} seen · {stats.get('applied', 0)} applied
  </div>
  {body}
  <div style="color:{MUTED};font-size:11px;line-height:1.6;margin-top:18px;
       border-top:1px solid {LINE};padding-top:14px;">
    Drafts are starting points, not send-ready. AI match scores indicate relevance,
    not hiring probability. Read the JD, edit the note, then submit it yourself.
  </div>
</div></body></html>"""
    duration = time.perf_counter() - t0
    log_event(
        logger,
        logging.INFO,
        "digest built",
        jobs=len(ordered),
        duration_ms=round(duration * 1000, 3),
    )
    return DigestResult(subject=subject, html_doc=html_doc, job_count=len(ordered), duration_s=duration)


def build(jobs: list[Job], scanned: int, candidates: int, stats: dict) -> tuple[str, str]:
    res = build_with_metrics(jobs, scanned, candidates, stats)
    return res.subject, res.html_doc


def write(html_doc: str, path: str | Path = "out/digest.html") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html_doc, encoding="utf-8")
    return path
