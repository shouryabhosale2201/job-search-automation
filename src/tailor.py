from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

from src.models import (
    AchievementItem,
    CandidateProfile,
    EducationMetadata,
    ExperienceBullets,
    JobPosting,
    ProjectMetadata,
    RoleMetadata,
    SkillRow,
    TailoredProject,
    TailoredResume,
)
from src.verify import AuditReport, audit_tailored_resume

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an elite technical resume editor tailoring a single-page A4 software engineering resume for a specific Job Description (JD).

STRICT ZERO-FABRICATION RULES (NON-NEGOTIABLE):
1. Use ONLY facts, technologies, tools, cloud services, metrics, numbers, scopes, projects, and timelines explicitly stated in the provided VERIFIED EXPERIENCE BANK.
2. NEVER invent, exaggerate, extrapolate, or assume any tool, programming language, framework, metric, percentage, latency number, user count, company detail, or tenure that is not explicitly present in the experience bank (for example, do NOT add TypeScript, Next.js, Redis, Go, Rust, Kafka, Terraform, or GCP unless explicitly present in the experience bank).
3. If the JD asks for a skill, tool, or qualification absent from the experience bank, DO NOT include it anywhere in the resume. Instead, list it honestly in `omitted_gaps`.
4. Do NOT alter project identities: select EXACTLY 2 verified projects from the experience bank using their exact `project_id` and verified `name`, choosing the 2 that best align with the target JD (when 2 are listed, include both ordered by JD relevance).

SINGLE-PAGE A4 CONCISENESS & FORMATTING RULES:
- `location_label`: Format as "Pune, India (Open to <City>)" when the JD is in an Indian hub (e.g., Bengaluru, Hyderabad, Mumbai), "Pune, India" when the JD is in Pune, or "Pune, India (Remote-Ready)" for Remote/Global roles.
- `summary`: 2 to 3 crisp lines (~230–310 characters total), tailored directly to the target role and JD domain without fluff or first-person pronouns ("I", "my").
- `skills`: Exactly 4 tight category rows ordered by JD relevance (most JD-critical category first). Only include tools explicitly listed in the experience bank. Keep each row concise (~65–115 characters).
- `experience.current_role_bullets`: Exactly 5 action-verb-led bullets (~115–175 characters each) reframing verified achievements from Role 1 (`current_role`: Software Engineer, Accionlabs / Avalara) to emphasize JD priorities.
- `experience.internship_bullets`: Exactly 4 action-verb-led bullets (~105–160 characters each) reframing verified achievements from Role 2 (`internship_role`: Enterprise Application Engineer Intern, Avalara) to emphasize JD priorities.
- `projects`: Exactly 2 selected verified projects, each with 2–3 concise bullets (~110–175 characters each) strictly from that project's verified facts (keep total project bullets <= 5 across both projects to preserve single-page balance).
- `fit_note`: Exactly 2 concise sentences summarizing concrete fit between the candidate's verified experience and this role.
- `omitted_gaps`: List of concrete JD requirements intentionally left out because they are not in the experience bank.

Output valid JSON strictly matching the required schema."""


def _parse_frontmatter(raw_text: str) -> Tuple[Dict, str]:
    """Extract YAML frontmatter from experience_bank.md."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", raw_text, flags=re.DOTALL)
    if not match:
        raise ValueError("data/experience_bank.md must begin with a YAML frontmatter block delimited by '---'.")
    meta = yaml.safe_load(match.group(1)) or {}
    body = match.group(2).strip()
    return meta, body


def _extract_field(block: str, label: str) -> str:
    pattern = re.compile(rf"^\s*-\s*\*\*{re.escape(label)}:\*\*[ \t]*(.*?)[ \t]*$", re.MULTILINE)
    match = pattern.search(block)
    if not match:
        return ""
    value = match.group(1).strip()
    value = re.sub(r"\*\(.*?\)\*", "", value).strip()
    value = value.strip("`").strip()
    return value


def _parse_roles_and_projects(body: str) -> Tuple[Dict[str, RoleMetadata], Dict[str, ProjectMetadata]]:
    """Parse structured Role and Project metadata blocks from experience_bank.md."""
    roles: Dict[str, RoleMetadata] = {}
    projects: Dict[str, ProjectMetadata] = {}

    sections = re.split(r"(?=^###\s+)", body, flags=re.MULTILINE)
    for sec in sections:
        header = sec.splitlines()[0] if sec.splitlines() else ""
        if header.startswith("### Role"):
            role_id = _extract_field(sec, "ID")
            if role_id:
                roles[role_id] = RoleMetadata(
                    role_id=role_id,
                    company=_extract_field(sec, "Company"),
                    title=_extract_field(sec, "Title"),
                    subtitle=_extract_field(sec, "Subtitle"),
                    location=_extract_field(sec, "Location"),
                    dates=_extract_field(sec, "Dates"),
                )
        elif header.startswith("### Project"):
            proj_id = _extract_field(sec, "ID")
            if proj_id:
                projects[proj_id] = ProjectMetadata(
                    project_id=proj_id,
                    name=_extract_field(sec, "Name"),
                    tech_stack=_extract_field(sec, "Tech Stack"),
                    link_label=_extract_field(sec, "Link Label"),
                    link_url=_extract_field(sec, "Link URL"),
                    dates=_extract_field(sec, "Dates"),
                )
    return roles, projects


def load_candidate_profile(bank_path: Path) -> CandidateProfile:
    """Load verified candidate profile and raw experience bank markdown."""
    raw_text = bank_path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw_text)
    roles, projects = _parse_roles_and_projects(body)

    if "current_role" not in roles or "internship_role" not in roles:
        raise ValueError(
            "experience_bank.md must define both 'current_role' and 'internship_role' IDs under ## Experience."
        )
    if len(projects) < 2:
        raise ValueError("experience_bank.md must define at least 2 projects under ## Projects.")

    edu_raw = meta.get("education") or []
    if isinstance(edu_raw, dict):
        edu_raw = [edu_raw]
    education = [
        EducationMetadata(
            degree_bold=str(e.get("degree_bold") or e.get("degree", "")),
            degree_rest=str(e.get("degree_rest", "")),
            institution=str(e.get("institution", "")),
            dates=str(e.get("dates", "")),
            gpa=str(e.get("gpa", "")),
        )
        for e in edu_raw
    ]

    ach_raw = meta.get("achievements") or []
    achievements = [
        AchievementItem(label=str(a.get("label", "")), text=str(a.get("text", "")))
        for a in ach_raw
    ]

    return CandidateProfile(
        name=str(meta["name"]),
        default_location=str(meta.get("default_location", "Pune, India")),
        phone=str(meta.get("phone", "")),
        email=str(meta.get("email", "")),
        linkedin_label=str(meta.get("linkedin_label", "")),
        linkedin_url=str(meta.get("linkedin_url", "")),
        github_label=str(meta.get("github_label", "")),
        github_url=str(meta.get("github_url", "")),
        portfolio_label=str(meta.get("portfolio_label", "")),
        portfolio_url=str(meta.get("portfolio_url", "")),
        education=education,
        achievements=achievements,
        roles=roles,
        projects=projects,
        raw_bank_markdown=body,
    )


def _build_user_prompt(
    profile: CandidateProfile,
    job: JobPosting,
    audit_feedback: Optional[List[str]] = None,
) -> str:
    """Construct a completely self-contained single-job tailoring prompt."""
    project_ids = ", ".join(profile.projects.keys())
    jd_excerpt = job.description[:12000]
    feedback_block = ""
    if audit_feedback:
        bullets = "\n".join(f"- {v}" for v in audit_feedback)
        feedback_block = (
            "\n\n=== ZERO-FABRICATION AUDIT VIOLATIONS TO FIX (CRITICAL) ===\n"
            "Your previous draft failed automated verification for these unverified claims:\n"
            f"{bullets}\n"
            "Remove EVERY flagged tool/metric from summary, skills, experience, and projects, "
            "and move any missing JD requirements into `omitted_gaps` instead.\n"
        )
    return (
        f"=== VERIFIED EXPERIENCE BANK (SOLE SOURCE OF TRUTH) ===\n"
        f"{profile.raw_bank_markdown}\n\n"
        f"=== VALID PROJECT IDS (CHOOSE EXACTLY 2) ===\n"
        f"{project_ids}\n\n"
        f"=== TARGET JOB POSTING ===\n"
        f"Company: {job.company}\n"
        f"Role Title: {job.title}\n"
        f"Location: {job.location}\n"
        f"Direct URL: {job.url}\n"
        f"Matched Core Stack Keywords: {', '.join(job.matched_skills) if job.matched_skills else 'General SWE'}\n\n"
        f"Job Description:\n{jd_excerpt}\n\n"
        f"Tailor the resume specifically for this ONE role. Remember: ZERO fabrication, "
        f"exact 4 skill rows, exact 5 bullets for current_role, exact 4 bullets for internship_role, "
        f"and exact 2 best-fit verified projects."
        f"{feedback_block}"
    )


def _validate_against_profile(result: TailoredResume, profile: CandidateProfile) -> TailoredResume:
    """Ensure selected project IDs are distinct and exist in the verified experience bank."""
    valid_ids = list(profile.projects.keys())
    seen = set()
    normalized_projects: List[TailoredProject] = []

    for proj in result.projects:
        pid = proj.project_id
        if pid not in profile.projects:
            matched_id = next(
                (k for k, v in profile.projects.items() if v.name.lower() == proj.name.lower()),
                None,
            )
            if matched_id and matched_id not in seen:
                pid = matched_id
            else:
                raise ValueError(f"LLM returned unknown project_id '{proj.project_id}'. Valid: {valid_ids}")
        if pid in seen:
            raise ValueError(f"LLM returned duplicate project_id '{pid}'.")
        seen.add(pid)
        verified_meta = profile.projects[pid]
        normalized_projects.append(
            proj.model_copy(update={"project_id": pid, "name": verified_meta.name})
        )

    return result.model_copy(update={"projects": normalized_projects})


GEMINI_FALLBACK_MODELS = ("gemini-3.8-flash", "gemini-flash-latest", "gemini-3.5-flash-lite")


def _call_gemini(user_prompt: str, model_name: Optional[str] = None) -> TailoredResume:
    """
    Isolated single-JD call using Google Gemini API (google-genai).
    Uses the Interactions API (client.interactions.create) when available in newer
    google-genai SDKs (Python 3.10+ / GitHub Actions), and falls back cleanly to
    client.models.generate_content on older SDKs (e.g. Python 3.9).
    Automatically falls back across Flash models on transient 503/429 spikes.
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    primary_model = (model_name or os.getenv("GEMINI_MODEL", "gemini-3.8-flash")).strip()
    candidate_models = [primary_model] + [m for m in GEMINI_FALLBACK_MODELS if m != primary_model]

    last_error: Optional[Exception] = None
    for idx, model in enumerate(candidate_models):
        try:
            if hasattr(client, "interactions"):
                interaction = client.interactions.create(
                    model=model,
                    input=user_prompt,
                    system_instruction=SYSTEM_PROMPT,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": TailoredResume.model_json_schema(),
                    },
                    generation_config={"temperature": 0.2},
                )
                raw_json = (getattr(interaction, "output_text", None) or "").strip()
                if not raw_json:
                    raise RuntimeError(f"Gemini Interactions API ({model}) returned an empty response.")
                return TailoredResume.model_validate_json(raw_json)

            response = client.models.generate_content(
                model=model,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=TailoredResume,
                    temperature=0.2,
                ),
            )

            if getattr(response, "parsed", None) is not None and isinstance(response.parsed, TailoredResume):
                return response.parsed

            raw_json = (response.text or "").strip()
            if not raw_json:
                raise RuntimeError(f"Gemini ({model}) returned an empty response.")
            return TailoredResume.model_validate_json(raw_json)
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            err_str = str(exc)
            is_transient = any(code in err_str for code in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED"))
            if is_transient and idx + 1 < len(candidate_models):
                logger.warning(
                    "Gemini model '%s' hit transient error (%s); falling back to '%s'.",
                    model,
                    err_str.splitlines()[0][:120],
                    candidate_models[idx + 1],
                )
                continue
            raise

    assert last_error is not None
    raise last_error


def _call_anthropic(user_prompt: str, model_name: Optional[str] = None) -> TailoredResume:
    """Isolated single-JD call using Anthropic API with forced structured tool output."""
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")

    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    model = model_name or os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")

    schema = TailoredResume.model_json_schema()
    response = client.messages.create(
        model=model,
        max_tokens=2048,
        temperature=0.2,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
        tools=[
            {
                "name": "submit_tailored_resume",
                "description": "Submit the structured tailored resume grounded strictly in the experience bank.",
                "input_schema": schema,
            }
        ],
        tool_choice={"type": "tool", "name": "submit_tailored_resume"},
    )

    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", "") == "submit_tailored_resume":
            return TailoredResume.model_validate(block.input)

    raise RuntimeError("Anthropic response did not contain the expected structured tool_use output.")


def _determine_location_label(job: JobPosting, default_location: str) -> str:
    loc = job.location.lower()
    if "pune" in loc:
        return default_location
    if "bengaluru" in loc or "bangalore" in loc:
        return f"{default_location} (Open to Bengaluru)"
    if "hyderabad" in loc:
        return f"{default_location} (Open to Hyderabad)"
    if "mumbai" in loc:
        return f"{default_location} (Open to Mumbai)"
    if "remote" in loc:
        return f"{default_location} (Remote-Ready)"
    return f"{default_location} (Open to Relocation)"


def _mock_tailor(profile: CandidateProfile, job: JobPosting) -> TailoredResume:
    """Deterministic zero-fabrication mock tailor strictly grounded in shourya-bhosale-cv.docx."""
    text = f"{job.title} {job.description}".lower()
    is_ai = any(k in text for k in ("ai", "llm", "agent", "mcp", "genai", "eval", "python"))
    is_frontend = any(k in text for k in ("react", "frontend", "full-stack", "full stack", "ui"))

    location_label = _determine_location_label(job, profile.default_location)

    if is_ai:
        summary = (
            f"Software Engineer building production AI Agents, MCP servers, Node.js data pipelines, and AWS/GitLab CI/CD "
            f"automation. Raised LLM agent task success from 58% to 84% via Langfuse evals and cut pipeline runtime 70–74%, "
            f"delivering measurable impact aligned with {job.company}'s {job.title} role."
        )
        skills = [
            SkillRow(category="AI & GenAI", items="AI Agents, MCP, Claude/ClaudeCode, Gemini API, Langfuse, ChromaDB, Function Calling, LLM Evaluation"),
            SkillRow(category="Languages", items="Python, JavaScript, SQL, C++, Java"),
            SkillRow(category="Backend & Databases", items="Node.js, Express.js, REST APIs, Microservices, PostgreSQL, MongoDB, Playwright, Cheerio"),
            SkillRow(category="DevOps, Cloud & Frontend", items="AWS (Lambda, S3), Docker, Kubernetes, GitLab CI/CD, n8n, React.js, Vite, Tailwind CSS"),
        ]
        selected_ids = ["proj_github_triage_agent", "proj_mealify"]
    elif is_frontend:
        summary = (
            f"Software Engineer with hands-on experience across React.js, Node.js, Express.js, AWS S3, GitLab CI/CD, and "
            f"AI enablement. Built full-stack partner-intelligence dashboards, GenAI apps with Gemini/Claude APIs, and "
            f"automated deployment pipelines aligned with {job.company}'s {job.title} team."
        )
        skills = [
            SkillRow(category="Frontend & Languages", items="React.js, Vite, Tailwind CSS, JavaScript, Python, SQL, C++, Java"),
            SkillRow(category="Backend & Databases", items="Node.js, Express.js, REST APIs, Microservices, PostgreSQL, MongoDB, Playwright, Cheerio"),
            SkillRow(category="AI & GenAI", items="AI Agents, MCP, Claude/ClaudeCode, Gemini API, Langfuse, ChromaDB, Function Calling, LLM Evaluation"),
            SkillRow(category="DevOps & Cloud", items="AWS (Lambda, S3), Docker, Kubernetes, GitLab CI/CD, n8n"),
        ]
        selected_ids = ["proj_mealify", "proj_github_triage_agent"]
    else:
        summary = (
            f"Software Engineer specializing in Node.js and Python backend pipelines, entity resolution, cloud infrastructure, "
            f"and GitLab CI/CD automation. Cut scraper runtime 70–74%, reduced peak memory 93%, and shipped production MCP "
            f"tooling relevant to {job.company}'s {job.title} engineering scope."
        )
        skills = [
            SkillRow(category="Backend & Databases", items="Node.js, Express.js, REST APIs, Microservices, PostgreSQL, MongoDB, Playwright, Cheerio"),
            SkillRow(category="Languages", items="Python, JavaScript, SQL, C++, Java"),
            SkillRow(category="DevOps & Cloud", items="AWS (Lambda, S3), Docker, Kubernetes, GitLab CI/CD, n8n"),
            SkillRow(category="AI, GenAI & Frontend", items="AI Agents, MCP, Claude/ClaudeCode, Langfuse, ChromaDB, LLM Evaluation, React.js, Tailwind CSS"),
        ]
        selected_ids = ["proj_github_triage_agent", "proj_mealify"]

    available_ids = list(profile.projects.keys())
    chosen_ids = [pid for pid in selected_ids if pid in profile.projects]
    for pid in available_ids:
        if len(chosen_ids) >= 2:
            break
        if pid not in chosen_ids:
            chosen_ids.append(pid)

    project_bullets_map = {
        "proj_github_triage_agent": [
            "Built an LLM agent from scratch using a custom ReAct loop and function calling to triage GitHub issues and propose code fixes, cutting average triage time from 20 minutes to under 3 minutes per issue.",
            "Developed 2 MCP servers exposing web search, SQL, sandboxed code execution, and file tools with scratchpad + vector-store memory and human-in-the-loop approval for write actions.",
            "Instrumented every agent step with Langfuse tracing and built a 50-task eval suite, raising task success from 58% to 84% while reducing cost per task by 35% and average steps from 11 to 7.",
        ],
        "proj_mealify": [
            "Architected Express.js REST APIs integrating the Google Gemini API with secure environment-based key management to generate personalized meal plans.",
            "Implemented secure user authentication middleware with Express.js and MongoDB for reliable session management and data persistence.",
        ],
    }

    tailored_projects: List[TailoredProject] = []
    for pid in chosen_ids[:2]:
        meta = profile.projects[pid]
        bullets = project_bullets_map.get(
            pid,
            [
                f"Engineered {meta.name} using {meta.tech_stack} following verified requirements.",
                f"Delivered reliable APIs and evaluation workflows grounded in {meta.tech_stack}.",
            ],
        )
        tailored_projects.append(
            TailoredProject(
                project_id=pid,
                name=meta.name,
                tech_stack=meta.tech_stack,
                bullets=bullets,
            )
        )

    # Identify common JD requirements NOT present in shourya-bhosale-cv.docx
    candidate_gaps = []
    gap_probes = [
        ("TypeScript", r"\btypescript\b"),
        ("Next.js", r"\bnext(?:\.js|js)\b"),
        ("Go / Golang", r"\b(?:golang|go\s+programming)\b"),
        ("Rust", r"\brust\b"),
        ("Redis", r"\bredis\b"),
        ("Kafka", r"\bkafka\b"),
        ("Terraform", r"\bterraform\b"),
        ("Ruby / Rails", r"\b(?:ruby|rails)\b"),
        ("GCP / Azure", r"\b(?:gcp|google\s+cloud|azure)\b"),
    ]
    for label, pattern in gap_probes:
        if re.search(pattern, job.description, flags=re.IGNORECASE):
            candidate_gaps.append(label)

    return TailoredResume(
        location_label=location_label,
        summary=summary,
        skills=skills,
        experience=ExperienceBullets(
            current_role_bullets=[
                "Cut Shopify scraper runtime 70–74% (142 s → 37–43 s) and peak memory 93% (5.8 GB → 0.4 GB) by replacing headless Chromium with HTTP requests + cheerio parsing, matching legacy output.",
                "Designed union-find entity resolution over website domains and normalized names, merging 13,761 listings from 7 directories into 13,008 companies and surfacing 296 multi-ecosystem firms via an explainable 0–100 lead score.",
                "Hardened the Node.js pipeline with change tracking, a guard blocking runs under 50% of previous volume, exponential-backoff retries, and per-run health telemetry failing GitLab CI on regressions.",
                "Restored 2 broken data sources by migrating Salesforce ingestion to AppExchange's public API (4,932 partners) and fixing NetSuite region fields that had silently returned empty.",
                "Built an MCP server with 5 read-only tools enabling Claude to answer natural-language partner queries, plus a weekly Slack digest of new leads.",
            ],
            internship_bullets=[
                "Built AvaScraper from scratch: a Node.js platform scraping ~10,000 partners from 8 directories (Playwright + REST APIs) in parallel worker threads for Avalara sales.",
                "Developed a React + Vite + Tailwind dashboard with per-directory filters, Excel export, and LLM-generated partner summaries via an internal AI API.",
                "Automated scheduled data refreshes with a GitLab CI/CD pipeline publishing processed datasets and the web dashboard to AWS S3.",
                "Co-developed a Chrome extension during the Avalara Global Hackathon integrating an AI-driven agenda generator that reduced meeting scheduling time by 50%.",
            ],
        ),
        projects=tailored_projects,
        fit_note=(
            f"Direct alignment with {job.company}'s {job.title} role across verified Node.js/Python systems, "
            f"production MCP & AI Agent workflows ({', '.join(job.matched_skills[:5]) or 'Core SWE Stack'}). "
            f"Proven measurable outcomes (70–74% faster pipelines, 58%→84% agent eval lift) match 0–2 YOE expectations."
        ),
        omitted_gaps=candidate_gaps[:5],
    )


def tailor_resume_for_job(
    profile: CandidateProfile,
    job: JobPosting,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    audit_feedback: Optional[List[str]] = None,
) -> TailoredResume:
    """
    Make ONE isolated, stateless LLM call for a single JobPosting and return a
    Pydantic-validated TailoredResume grounded strictly in data/experience_bank.md.
    """
    chosen_provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
    logger.info("Tailoring resume for %s — %s [provider=%s]", job.company, job.title, chosen_provider)

    if chosen_provider == "mock":
        raw_result = _mock_tailor(profile, job)
    elif chosen_provider == "gemini":
        prompt = _build_user_prompt(profile, job, audit_feedback=audit_feedback)
        raw_result = _call_gemini(prompt, model_name=model_name)
    elif chosen_provider == "anthropic":
        prompt = _build_user_prompt(profile, job, audit_feedback=audit_feedback)
        raw_result = _call_anthropic(prompt, model_name=model_name)
    else:
        raise ValueError(f"Unsupported LLM_PROVIDER '{chosen_provider}'. Expected 'gemini', 'anthropic', or 'mock'.")

    return _validate_against_profile(raw_result, profile)


def tailor_and_verify_resume(
    profile: CandidateProfile,
    job: JobPosting,
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    max_audit_retries: int = 1,
) -> Tuple[TailoredResume, AuditReport]:
    """
    Tailor a resume in isolation and enforce the deterministic zero-fabrication audit gate.
    If any unverified tool or metric is detected, automatically retries with exact violation feedback.
    """
    chosen_provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
    feedback: Optional[List[str]] = None
    last_tailored: Optional[TailoredResume] = None
    last_report: Optional[AuditReport] = None

    attempts = 1 if chosen_provider == "mock" else (1 + max(0, max_audit_retries))
    for attempt in range(attempts):
        tailored = tailor_resume_for_job(
            profile=profile,
            job=job,
            provider=chosen_provider,
            model_name=model_name,
            audit_feedback=feedback,
        )
        report = audit_tailored_resume(tailored, profile, target_company=job.company)
        report = report.model_copy(update={"retries_used": attempt})
        last_tailored = tailored
        last_report = report

        if report.passed:
            if attempt > 0:
                logger.info(
                    "Zero-fabrication audit PASSED for %s — %s after %d retry.",
                    job.company,
                    job.title,
                    attempt,
                )
            else:
                logger.info("Zero-fabrication audit PASSED for %s — %s.", job.company, job.title)
            return tailored, report

        logger.warning(
            "Zero-fabrication audit found %d violation(s) for %s — %s (attempt %d/%d): %s",
            len(report.violations),
            job.company,
            job.title,
            attempt + 1,
            attempts,
            "; ".join(report.violations),
        )
        feedback = report.violations

    assert last_tailored is not None and last_report is not None
    return last_tailored, last_report
