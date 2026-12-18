from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator


class JobPosting(BaseModel):
    """Normalized job posting fetched from Greenhouse, Lever, or Ashby."""

    job_id: str = Field(..., description="Globally unique ID: '<source>:<slug>:<raw_id>'")
    ats: Literal[
        "greenhouse",
        "lever",
        "ashby",
        "workable",
        "smartrecruiters",
        "workday",
        "adzuna",
        "jobsinblr",
        "himalayas",
        "jobicy",
        "remotive",
        "remoteok",
    ]
    company: str
    slug: str
    title: str
    location: str
    url: str
    published_at: datetime
    description: str
    score: float = 0.0
    semantic_score: float = 0.0
    semantic_method: str = ""
    matched_skills: List[str] = Field(default_factory=list)


class SkillRow(BaseModel):
    """Single tight category row in the Skills section."""

    category: str = Field(..., description="Short category label, e.g. 'AI & GenAI'")
    items: str = Field(..., description="Comma-separated verified technologies ordered by JD relevance")


class ExperienceBullets(BaseModel):
    """Tailored bullet points strictly grounded in data/experience_bank.md."""

    current_role_bullets: List[str] = Field(
        ...,
        min_length=5,
        max_length=5,
        description="Exactly 5 concise, high-impact tailored bullets for the current full-time role.",
    )
    internship_bullets: List[str] = Field(
        ...,
        min_length=4,
        max_length=4,
        description="Exactly 4 concise, high-impact tailored bullets for the internship role.",
    )

    @field_validator("current_role_bullets", "internship_bullets")
    @classmethod
    def clean_bullets(cls, bullets: List[str]) -> List[str]:
        cleaned = []
        for b in bullets:
            text = b.strip().lstrip("•-* ").strip()
            if not text:
                raise ValueError("Bullet point cannot be empty.")
            cleaned.append(text)
        return cleaned


class TailoredProject(BaseModel):
    """One selected verified project with JD-tailored bullets."""

    project_id: str = Field(..., description="Exact project ID from data/experience_bank.md")
    name: str = Field(..., description="Verified project name from data/experience_bank.md")
    tech_stack: str = Field(..., description="Verified technologies used in this project, ordered for JD relevance")
    bullets: List[str] = Field(
        ...,
        min_length=2,
        max_length=3,
        description="2-3 concise verified bullets tailored to the target JD.",
    )

    @field_validator("bullets")
    @classmethod
    def clean_project_bullets(cls, bullets: List[str]) -> List[str]:
        cleaned = []
        for b in bullets:
            text = b.strip().lstrip("•-* ").strip()
            if not text:
                raise ValueError("Project bullet cannot be empty.")
            cleaned.append(text)
        return cleaned


class TailoredResume(BaseModel):
    """Structured JSON output produced per JD by src/tailor.py."""

    location_label: str = Field(
        ...,
        description="Header location label, e.g. 'Pune, India (Open to Bengaluru)' or 'Pune, India (Remote-Ready)'",
    )
    summary: str = Field(
        ...,
        description="2-3 crisp lines mirroring the target JD using ONLY verified facts from the experience bank.",
    )
    skills: List[SkillRow] = Field(
        ...,
        min_length=4,
        max_length=4,
        description="Exactly 4 tight category rows ordered by JD relevance.",
    )
    experience: ExperienceBullets
    projects: List[TailoredProject] = Field(
        ...,
        min_length=2,
        max_length=2,
        description="Exactly 2 best-matching verified projects chosen from the experience bank.",
    )
    fit_note: str = Field(
        ...,
        description="2-line tailored fit summary explaining why the candidate matches this role.",
    )
    omitted_gaps: List[str] = Field(
        default_factory=list,
        description="JD requirements intentionally omitted because they are absent from data/experience_bank.md.",
    )


class RoleMetadata(BaseModel):
    """Static verified role header parsed from data/experience_bank.md."""

    role_id: str
    company: str
    title: str
    subtitle: str = ""
    location: str = ""
    dates: str


class ProjectMetadata(BaseModel):
    """Static verified project header parsed from data/experience_bank.md."""

    project_id: str
    name: str
    tech_stack: str
    link_label: str = ""
    link_url: str = ""
    dates: str = ""


class EducationMetadata(BaseModel):
    """Static verified education entry parsed from data/experience_bank.md."""

    degree_bold: str
    degree_rest: str = ""
    institution: str
    dates: str
    gpa: str = ""


class AchievementItem(BaseModel):
    """Static verified achievement entry parsed from data/experience_bank.md."""

    label: str
    text: str


class CandidateProfile(BaseModel):
    """Verified static facts parsed from data/experience_bank.md (never LLM-invented)."""

    name: str
    default_location: str
    phone: str
    email: str
    linkedin_label: str
    linkedin_url: str
    github_label: str
    github_url: str
    portfolio_label: str = ""
    portfolio_url: str = ""
    education: List[EducationMetadata]
    achievements: List[AchievementItem] = Field(default_factory=list)
    roles: Dict[str, RoleMetadata]
    projects: Dict[str, ProjectMetadata]
    raw_bank_markdown: str


class ProcessedJobResult(BaseModel):
    """Summary of one fully tailored + verified + rendered job for digest generation."""

    job: JobPosting
    tailored: TailoredResume
    docx_filename: str
    docx_path: str
    pdf_filename: Optional[str] = None
    pdf_path: Optional[str] = None
    pdf_pages: Optional[int] = None
    estimated_fill_ratio: float
    spacing_scale: float
    audit_passed: bool = True
    audit_retries: int = 0
    audit_violations: List[str] = Field(default_factory=list)
