from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv

from src.fetch_jobs import (
    fetch_and_select_jobs,
    filter_and_rank_jobs,
    load_companies_config,
    load_seen_jobs,
    save_seen_jobs,
)
from src.models import JobPosting, ProcessedJobResult
from src.notify import send_notifications
from src.render_docx import render_and_export_for_job
from src.tailor import load_candidate_profile, tailor_and_verify_resume

logger = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))


def _escape_md_cell(text: str) -> str:
    return " ".join(text.replace("|", "\\|").splitlines()).strip()


def write_digest_markdown(
    results: List[ProcessedJobResult],
    output_dir: Path,
    run_date: str,
    provider: str,
) -> Path:
    """Write output/YYYY-MM-DD/digest.md with the required structured Markdown table."""
    output_dir.mkdir(parents=True, exist_ok=True)
    digest_path = output_dir / "digest.md"

    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    lines = [
        f"# Daily Tailored Jobs Digest — {run_date}",
        "",
        f"- **Generated:** {now_ist}",
        f"- **LLM Provider:** `{provider}`",
        f"- **Resumes Generated:** {len(results)}",
        "",
    ]

    if not results:
        lines.append("_No new matching 0–3 YOE software engineering jobs were found in this window._")
    else:
        lines.extend(
            [
                "| Role | Company | Location | Direct Apply Link | Tailored Fit Note | Omitted Gaps | Resume Filename | Verification |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for item in results:
            gaps_str = ", ".join(item.tailored.omitted_gaps) if item.tailored.omitted_gaps else "None"
            files_cell = f"`{item.docx_filename}`"
            if item.pdf_filename:
                files_cell += f" / `{item.pdf_filename}`"

            audit_tag = "Audit: PASS" if item.audit_passed else f"Audit: WARN ({len(item.audit_violations)})"
            if item.audit_passed and item.audit_retries > 0:
                audit_tag += f" ({item.audit_retries} retry)"
            ver_parts = [audit_tag]
            if item.pdf_pages is not None:
                ver_parts.append(f"PDF: {item.pdf_pages}p")
            if item.job.semantic_method:
                ver_parts.append(f"Sem: {item.job.semantic_score:.2f} ({item.job.semantic_method})")
            ver_cell = " · ".join(ver_parts)

            row = (
                f"| {_escape_md_cell(item.job.title)} "
                f"| {_escape_md_cell(item.job.company)} "
                f"| {_escape_md_cell(item.job.location)} "
                f"| [Apply]({item.job.url}) "
                f"| {_escape_md_cell(item.tailored.fit_note)} "
                f"| {_escape_md_cell(gaps_str)} "
                f"| {files_cell} "
                f"| {_escape_md_cell(ver_cell)} |"
            )
            lines.append(row)

    lines.append("")
    digest_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info("Wrote daily digest to %s", digest_path)
    return digest_path


def _build_offline_sample_jobs() -> List[JobPosting]:
    """Sample realistic postings across Greenhouse, Lever, and Ashby for offline verification."""
    now = datetime.now(timezone.utc)
    return [
        JobPosting(
            job_id="ashby:supabase:demo-ai-tooling-001",
            ats="ashby",
            company="Supabase",
            slug="supabase",
            title="Software Engineer - AI Tooling",
            location="Remote (Global)",
            url="https://jobs.ashbyhq.com/supabase/demo-ai-tooling-001",
            published_at=now - timedelta(hours=6),
            description=(
                "We are looking for a Software Engineer (1-3 years of experience) to build AI Agents, "
                "Model Context Protocol (MCP) developer tools, TypeScript/Node.js SDKs, Python services, "
                "and PostgreSQL + pgvector workflows deployed on Docker and AWS. Experience with Rust is a plus."
            ),
        ),
        JobPosting(
            job_id="greenhouse:stripe:demo-fullstack-blr-002",
            ats="greenhouse",
            company="Stripe",
            slug="stripe",
            title="Full-Stack Software Engineer",
            location="Bengaluru, India",
            url="https://boards.greenhouse.io/stripe/jobs/demo-fullstack-blr-002",
            published_at=now - timedelta(hours=12),
            description=(
                "Join our Bengaluru engineering team (0-3 years experience). You will build high-reliability "
                "React, Next.js, TypeScript interfaces and Node.js / Python backend microservices backed by "
                "PostgreSQL, Docker, Kubernetes, and CI/CD pipelines. Exposure to Ruby or Go is nice to have."
            ),
        ),
        JobPosting(
            job_id="lever:gohighlevel:demo-backend-pune-003",
            ats="lever",
            company="GoHighLevel",
            slug="gohighlevel",
            title="Backend Software Engineer",
            location="Remote - India (Pune / Bengaluru)",
            url="https://jobs.lever.co/gohighlevel/demo-backend-pune-003",
            published_at=now - timedelta(hours=18),
            description=(
                "Seeking a Backend Engineer with 1-3 years of experience in Node.js, TypeScript, PostgreSQL, "
                "Redis, AWS, Docker, and Kubernetes. Kafka experience is a bonus."
            ),
        ),
        # Should be filtered out (Staff + 7+ YOE)
        JobPosting(
            job_id="greenhouse:databricks:demo-staff-excluded-004",
            ats="greenhouse",
            company="Databricks",
            slug="databricks",
            title="Staff Software Engineer - Distributed Systems",
            location="Bengaluru, India",
            url="https://boards.greenhouse.io/databricks/jobs/demo-staff-excluded-004",
            published_at=now - timedelta(hours=4),
            description="Requires 8+ years of experience building distributed Spark engines in Scala and C++.",
        ),
        # Should be filtered out (older than 48h)
        JobPosting(
            job_id="lever:hevodata:demo-stale-005",
            ats="lever",
            company="Hevo Data",
            slug="hevodata",
            title="Software Engineer",
            location="Bengaluru, India",
            url="https://jobs.lever.co/hevodata/demo-stale-005",
            published_at=now - timedelta(hours=96),
            description="Build Python and Node.js connectors on AWS.",
        ),
    ]


def run_pipeline(
    root_dir: Path,
    max_jobs: Optional[int] = None,
    max_age_hours: Optional[int] = None,
    provider: Optional[str] = None,
    run_date: Optional[str] = None,
    use_fixtures: bool = False,
    update_state: bool = True,
) -> List[ProcessedJobResult]:
    """Execute full daily job-tailor-bot pipeline: fetch -> 1-by-1 tailor -> render -> digest -> notify."""
    config_path = root_dir / "config" / "companies.yaml"
    bank_path = root_dir / "data" / "experience_bank.md"
    if not bank_path.exists():
        example_bank = root_dir / "data" / "experience_bank.example.md"
        if example_bank.exists():
            logger.warning(
                "data/experience_bank.md not found; falling back to %s.",
                example_bank.name,
            )
            bank_path = example_bank
    state_path = root_dir / "state" / "seen_jobs.json"

    effective_date = run_date or datetime.now(IST).strftime("%Y-%m-%d")
    output_dir = root_dir / "output" / effective_date
    effective_provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()

    profile = load_candidate_profile(bank_path)
    logger.info("Loaded verified experience bank for %s (%d projects).", profile.name, len(profile.projects))

    allow_semantic_api = effective_provider != "mock"
    if use_fixtures:
        _, core_stack, filters = load_companies_config(config_path)
        state = load_seen_jobs(state_path)
        effective_max_jobs = int(max_jobs if max_jobs is not None else os.getenv("MAX_JOBS", filters.get("max_jobs", 5)))
        effective_max_age = int(
            max_age_hours if max_age_hours is not None else os.getenv("MAX_AGE_HOURS", filters.get("max_age_hours", 48))
        )
        selected_jobs = filter_and_rank_jobs(
            jobs=_build_offline_sample_jobs(),
            seen_ids=state.get("seen_ids", {}),
            core_stack=core_stack,
            max_age_hours=effective_max_age,
            max_jobs=effective_max_jobs,
            profile_text=profile.raw_bank_markdown,
            allow_semantic_api=allow_semantic_api,
        )
    else:
        selected_jobs = fetch_and_select_jobs(
            config_path=config_path,
            state_path=state_path,
            max_jobs=max_jobs,
            max_age_hours=max_age_hours,
            profile_text=profile.raw_bank_markdown,
            allow_semantic_api=allow_semantic_api,
        )

    results: List[ProcessedJobResult] = []
    succeeded_jobs: List[JobPosting] = []

    # 1-by-1 isolated tailoring -> deterministic zero-fabrication audit -> DOCX + verified 1-page PDF
    for idx, job in enumerate(selected_jobs, 1):
        logger.info(
            "[%d/%d] Processing %s — %s (%s) [score=%.2f, sem=%.2f]",
            idx,
            len(selected_jobs),
            job.company,
            job.title,
            job.location,
            job.score,
            job.semantic_score,
        )
        try:
            tailored, audit_report = tailor_and_verify_resume(
                profile=profile,
                job=job,
                provider=effective_provider,
            )
            docx_path, fill_ratio, spacing_scale, pdf_path, pdf_pages = render_and_export_for_job(
                profile=profile,
                job=job,
                tailored=tailored,
                output_dir=output_dir,
            )
            results.append(
                ProcessedJobResult(
                    job=job,
                    tailored=tailored,
                    docx_filename=docx_path.name,
                    docx_path=str(docx_path),
                    pdf_filename=pdf_path.name if pdf_path else None,
                    pdf_path=str(pdf_path) if pdf_path else None,
                    pdf_pages=pdf_pages,
                    estimated_fill_ratio=fill_ratio,
                    spacing_scale=spacing_scale,
                    audit_passed=audit_report.passed,
                    audit_retries=audit_report.retries_used,
                    audit_violations=audit_report.violations,
                )
            )
            succeeded_jobs.append(job)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Failed processing job %s (%s — %s): %s", job.job_id, job.company, job.title, exc)

    write_digest_markdown(
        results=results,
        output_dir=output_dir,
        run_date=effective_date,
        provider=effective_provider,
    )

    if update_state and succeeded_jobs:
        save_seen_jobs(state_path, succeeded_jobs)
        logger.info("Updated %s with %d newly processed job ID(s).", state_path, len(succeeded_jobs))

    send_notifications(results, effective_date)
    return results


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="job-tailor-bot: Daily ATS job discovery and 1-by-1 resume tailoring.")
    parser.add_argument("--max-jobs", type=int, default=None, help="Override MAX_JOBS (default: 5).")
    parser.add_argument("--max-age-hours", type=int, default=None, help="Override MAX_AGE_HOURS (default: 48).")
    parser.add_argument(
        "--provider",
        choices=["gemini", "anthropic", "mock"],
        default=None,
        help="Override LLM_PROVIDER ('gemini', 'anthropic', or 'mock').",
    )
    parser.add_argument("--date", type=str, default=None, help="Override output date folder (YYYY-MM-DD).")
    parser.add_argument(
        "--use-fixtures",
        action="store_true",
        help="Use built-in realistic ATS fixture jobs instead of hitting live ATS endpoints.",
    )
    parser.add_argument(
        "--no-state-update",
        action="store_true",
        help="Do not persist processed jobs to state/seen_jobs.json.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    load_dotenv()
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = parse_args(argv)
    root_dir = Path(__file__).resolve().parent.parent

    run_pipeline(
        root_dir=root_dir,
        max_jobs=args.max_jobs,
        max_age_hours=args.max_age_hours,
        provider=args.provider,
        run_date=args.date,
        use_fixtures=args.use_fixtures,
        update_state=not args.no_state_update,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
