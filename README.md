# JobPilot — AI-Powered Job Discovery and Resume Matching System

*(Evolved from PWP JobHunt into a lightweight, benchmarked Python AI pipeline.)*

JobPilot polls public ATS APIs (Greenhouse, Lever, Ashby) concurrently, filters and deduplicates postings deterministically, evaluates resume-to-job compatibility via a two-stage LLM pipeline, and delivers a score-sorted HTML digest over SMTP.

**It never submits an application.** It finds, filters, ranks, explains skill gaps, and drafts — a human reviews the digest and applies.

```
ATS APIs (concurrent) ─▶ prefilter (regex/loc/age) ─▶ dedupe (ID/URL/fingerprint) ─▶ LLM screen (cached) ─▶ LLM draft ─▶ HTML digest + SMTP
```

## Quick Start (30 seconds, no API key)

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS/Linux
pip install -r requirements.txt

python -m jobhunt run --mock --scorer keyword
```

Open `out/digest.html` in your browser to inspect the generated digest.

## Normal Workflow

1. **Configure API keys & SMTP** in `.env` (see `.env.example`).
2. **Configure target companies** in `companies.yaml` (`greenhouse`, `lever`, `ashby` slugs).
3. **Generate your profile** from a `.pdf`, `.txt`, or `.md` resume:
   ```bash
   python -m jobhunt profile --resume resume.pdf
   ```
4. **Run job discovery & matching**:
   ```bash
   python -m jobhunt run              # build digest locally
   python -m jobhunt run --send       # build + send via SMTP
   python -m jobhunt run --limit 10   # cap jobs sent to LLM
   python -m jobhunt run --no-draft   # screen only
   python -m jobhunt run --log-json   # structured JSON logs on stderr
   ```
5. **Track applications**:
   ```bash
   python -m jobhunt applied "greenhouse:stripe:5501001"
   python -m jobhunt stats
   ```

## Benchmarking & Evaluation

Run the full automated benchmark suite (mocked HTTP/LLM for repeatability):

```bash
python -m benchmarks.run_all
```

Outputs JSON, CSV, and Markdown reports in `benchmarks/results/`.

## Tests

```bash
pytest -v
```

## Documentation

- [Project Audit](docs/PROJECT_AUDIT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Performance Benchmarks](docs/PERFORMANCE_BENCHMARKS.md)
- [AI Matching Evaluation](docs/AI_MATCHING_EVALUATION.md)
- [Engineering Decisions](docs/ENGINEERING_DECISIONS.md)
- [Testing Guide](docs/TESTING.md)
