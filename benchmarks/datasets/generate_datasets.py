"""Deterministic synthetic ATS dataset generator for benchmarking at 25/50/100/250 jobs."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from jobhunt.fetch import Job


def _iso_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


_TITLES = [
    "Software Engineer II, Distributed Systems",
    "Backend Engineer (Go)",
    "Site Reliability Engineer",
    "Software Development Engineer, Core Infra",
    "Platform Engineer",
    "Staff Software Engineer, Storage",
    "Frontend Engineer, Design Systems",
    "Data Scientist, Growth",
    "Engineering Manager, Platform",
    "Enterprise Account Executive",
]

_LOCATIONS = [
    "Bengaluru, India",
    "Bangalore, India",
    "Remote - India",
    "San Francisco, CA",
    "London, UK",
]

_COMPANIES = [
    ("greenhouse", "stripe", "Stripe"),
    ("greenhouse", "databricks", "Databricks"),
    ("greenhouse", "cloudflare", "Cloudflare"),
    ("greenhouse", "figma", "Figma"),
    ("lever", "voleon", "Voleon"),
    ("lever", "quantstack", "QuantStack"),
    ("ashby", "openai", "OpenAI"),
    ("ashby", "ramp", "Ramp"),
    ("ashby", "linear", "Linear"),
    ("ashby", "vanta", "Vanta"),
]


def generate_jobs(n: int, duplicate_rate: float = 0.2) -> list[Job]:
    """Generate `n` deterministic Job records with controlled duplicate rate."""
    jobs: list[Job] = []
    unique_target = max(1, int(round(n * (1.0 - duplicate_rate))))

    for i in range(unique_target):
        ats, slug, company = _COMPANIES[i % len(_COMPANIES)]
        title = _TITLES[i % len(_TITLES)]
        loc = _LOCATIONS[i % len(_LOCATIONS)]
        jid = f"{ats}:{slug}:{100000 + i}"
        url = f"https://jobs.example.com/{slug}/{100000 + i}"
        desc = (
            f"{company} is hiring a {title} in {loc}. "
            f"Tech stack: Go, Python, Java, Kubernetes, Kafka, PostgreSQL, Redis, Docker, Terraform, gRPC, HTTP, DNS."
        )
        jobs.append(Job(
            job_id=jid,
            ats=ats,
            company=company,
            title=title,
            location=loc,
            url=url,
            description=desc,
            posted_at=_iso_ago(i % 20 + 1),
        ))

    # Inject realistic duplicates (exact ID, URL with tracking params, punctuation-variant title)
    idx = 0
    while len(jobs) < n:
        src = jobs[idx % unique_target]
        mode = idx % 3
        if mode == 0:
            # Exact ID duplicate
            dup = Job(**{**src.to_dict(), "draft": {}})
        elif mode == 1:
            # Different job_id, same URL + utm_source tracking param
            dup = Job(
                job_id=f"{src.ats}:repost:{900000 + idx}",
                ats=src.ats,
                company=src.company,
                title=src.title,
                location=src.location,
                url=f"{src.url}?utm_source=linkedin&ref=board",
                description=src.description,
                posted_at=src.posted_at,
            )
        else:
            # Different job_id and URL, same company + normalised title + location
            dup = Job(
                job_id=f"lever:mirror:{900000 + idx}",
                ats="lever",
                company=src.company,
                title=f"  {src.title}!!  ",
                location=src.location,
                url=f"https://mirror.example.com/apply/{900000 + idx}",
                description=src.description,
                posted_at=src.posted_at,
            )
        jobs.append(dup)
        idx += 1

    return jobs[:n]


def generate_ats_payloads(n_boards: int = 12, jobs_per_board: int = 10) -> list[tuple[dict[str, str], Any]]:
    """Generate native Greenhouse/Lever/Ashby JSON payloads for discovery benchmarks."""
    boards: list[tuple[dict[str, str], Any]] = []
    for b in range(n_boards):
        ats, slug_base, comp_base = _COMPANIES[b % len(_COMPANIES)]
        slug = f"{slug_base}-{b}"
        name = f"{comp_base} {b}"
        meta = {"ats": ats, "slug": slug, "name": name}
        if ats == "greenhouse":
            payload = {"jobs": [
                {
                    "id": b * 1000 + j,
                    "title": _TITLES[j % len(_TITLES)],
                    "location": {"name": _LOCATIONS[j % len(_LOCATIONS)]},
                    "absolute_url": f"https://boards.greenhouse.io/{slug}/jobs/{b * 1000 + j}",
                    "updated_at": _iso_ago(j % 15 + 1),
                    "content": "<p>Go, Python, Kubernetes, Kafka, PostgreSQL.</p>",
                }
                for j in range(jobs_per_board)
            ]}
        elif ats == "lever":
            ts = int((datetime.now(timezone.utc) - timedelta(days=2)).timestamp() * 1000)
            payload = [
                {
                    "id": f"lev-{b}-{j}",
                    "text": _TITLES[j % len(_TITLES)],
                    "hostedUrl": f"https://jobs.lever.co/{slug}/lev-{b}-{j}",
                    "categories": {"location": _LOCATIONS[j % len(_LOCATIONS)], "commitment": "Full-time"},
                    "createdAt": ts,
                    "descriptionPlain": "Go, Python, Kubernetes, Kafka, PostgreSQL.",
                    "lists": [],
                }
                for j in range(jobs_per_board)
            ]
        else:
            payload = {"jobs": [
                {
                    "id": f"ash-{b}-{j}",
                    "title": _TITLES[j % len(_TITLES)],
                    "location": _LOCATIONS[j % len(_LOCATIONS)],
                    "isListed": True,
                    "jobUrl": f"https://jobs.ashbyhq.com/{slug}/ash-{b}-{j}",
                    "publishedAt": _iso_ago(j % 15 + 1),
                    "descriptionPlain": "Go, Python, Kubernetes, Kafka, PostgreSQL.",
                }
                for j in range(jobs_per_board)
            ]}
        boards.append((meta, payload))
    return boards
