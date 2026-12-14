from __future__ import annotations

import re
from typing import List, Set, Tuple

from pydantic import BaseModel, Field

from src.models import CandidateProfile, TailoredResume

# Canonical lexicon of commonly hallucinated technical skills/tools.
# Anything in this list that IS explicitly present in experience_bank.md is automatically allowed;
# anything ABSENT from experience_bank.md is strictly forbidden in tailored resume sections.
TECH_LEXICON: List[Tuple[str, str]] = [
    ("TypeScript", r"\btypescript\b"),
    ("Next.js", r"\bnext(?:\.js|js)\b"),
    ("Golang", r"\b(?:golang|go\s+language)\b"),
    ("Rust", r"\brust\b"),
    ("Ruby", r"\bruby\b"),
    ("Ruby on Rails", r"\brails\b"),
    ("Kafka", r"\bkafka\b"),
    ("Redis", r"\bredis\b"),
    ("Terraform", r"\bterraform\b"),
    ("Ansible", r"\bansible\b"),
    ("Apache Spark", r"\b(?:apache\s+spark|pyspark|\bspark\b)\b"),
    ("Databricks", r"\bdatabricks\b"),
    ("Snowflake", r"\bsnowflake\b"),
    ("BigQuery", r"\bbigquery\b"),
    ("Airflow", r"\bairflow\b"),
    ("PyTorch", r"\bpytorch\b"),
    ("TensorFlow", r"\btensorflow\b"),
    ("scikit-learn", r"\b(?:scikit-?learn|sklearn)\b"),
    ("Keras", r"\bkeras\b"),
    ("HuggingFace", r"\bhugging\s*face\b"),
    ("LangChain", r"\blangchain\b"),
    ("LangGraph", r"\blanggraph\b"),
    ("DSPy", r"\bdspy\b"),
    ("AutoGen", r"\bautogen\b"),
    ("CrewAI", r"\bcrewai\b"),
    ("OpenAI", r"\b(?:openai|gpt-?4|gpt-?3\.5|chatgpt)\b"),
    ("FastAPI", r"\bfastapi\b"),
    ("Django", r"\bdjango\b"),
    ("Flask", r"\bflask\b"),
    ("Spring Boot", r"\bspring\s*boot\b"),
    ("GraphQL", r"\bgraphql\b"),
    ("gRPC", r"\bgrpc\b"),
    ("RabbitMQ", r"\brabbitmq\b"),
    ("Elasticsearch", r"\belasticsearch\b"),
    ("DynamoDB", r"\bdynamodb\b"),
    ("Cassandra", r"\bcassandra\b"),
    ("MySQL", r"\bmysql\b"),
    ("Vue.js", r"\bvue(?:\.js|js)?\b"),
    ("Angular", r"\bangular\b"),
    ("Svelte", r"\bsvelte\b"),
    ("Flutter", r"\bflutter\b"),
    ("Swift", r"\bswift\b"),
    ("Kotlin", r"\bkotlin\b"),
    ("GCP", r"\b(?:gcp|google\s+cloud(?:\s+platform)?)\b"),
    ("Azure", r"\bazure\b"),
    ("CloudFormation", r"\bcloudformation\b"),
    ("Jenkins", r"\bjenkins\b"),
    ("CircleCI", r"\bcircleci\b"),
    ("Datadog", r"\bdatadog\b"),
    ("Grafana", r"\bgrafana\b"),
    ("Prometheus", r"\bprometheus\b"),
    ("OpenTelemetry", r"\bopentelemetry\b"),
    ("C#", r"\bc#\b"),
    (".NET", r"(?<!\w)\.net\b"),
    ("PHP", r"\bphp\b"),
    ("Laravel", r"\blaravel\b"),
    ("Scala", r"\bscala\b"),
    ("Elixir", r"\belixir\b"),
    ("Solidity", r"\bsolidity\b"),
    ("CUDA", r"\bcuda\b"),
    ("pgvector", r"\bpgvector\b"),
    ("Pinecone", r"\bpinecone\b"),
    ("Weaviate", r"\bweaviate\b"),
    ("Qdrant", r"\bqdrant\b"),
    ("Milvus", r"\bmilvus\b"),
    ("GitHub Actions", r"\bgithub\s+actions\b"),
    ("AWS ECS", r"\baws\s+ecs\b|\becs\b"),
    ("AWS RDS", r"\baws\s+rds\b|\brds\b"),
    ("AWS EC2", r"\baws\s+ec2\b|\bec2\b"),
    ("AWS EKS", r"\baws\s+eks\b|\beks\b"),
]

PERCENT_PATTERN = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
# Large numbers (>= 15) or decimal metrics (e.g. 5.8, 0.4, 13,761, 4,932, 10,000, 142)
METRIC_NUMBER_PATTERN = re.compile(r"\b(\d{1,3}(?:,\d{3})+|\d+\.\d+|\d{2,})\b")
# Range like "70–74%" or "37–43 s"
RANGE_PERCENT_PATTERN = re.compile(r"\b(\d+(?:\.\d+)?)\s*[-–—]\s*(\d+(?:\.\d+)?)\s*%")


class AuditReport(BaseModel):
    """Deterministic zero-fabrication verification result for a tailored resume."""

    passed: bool
    violations: List[str] = Field(default_factory=list)
    retries_used: int = 0
    unverified_tools: List[str] = Field(default_factory=list)
    unverified_metrics: List[str] = Field(default_factory=list)


def _normalize_num(raw: str) -> str:
    cleaned = raw.replace(",", "").strip()
    if "." in cleaned:
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned


def _extract_verified_bank_corpus(profile: CandidateProfile) -> str:
    """Combine all verified text from experience_bank.md (body + metadata)."""
    parts = [profile.raw_bank_markdown, profile.name, profile.default_location]
    for edu in profile.education:
        parts.extend([edu.degree_bold, edu.degree_rest, edu.institution, edu.dates, edu.gpa])
    for ach in profile.achievements:
        parts.extend([ach.label, ach.text])
    return "\n".join(p for p in parts if p)


def _extract_percentages(text: str) -> Set[str]:
    nums: Set[str] = set()
    for m in PERCENT_PATTERN.finditer(text):
        nums.add(_normalize_num(m.group(1)))
    for m in RANGE_PERCENT_PATTERN.finditer(text):
        nums.add(_normalize_num(m.group(1)))
        nums.add(_normalize_num(m.group(2)))
    return nums


def _extract_significant_numbers(text: str) -> Set[str]:
    """Extract decimals and integers >= 15 (excluding calendar years 1990-2035)."""
    nums: Set[str] = set()
    for m in METRIC_NUMBER_PATTERN.finditer(text):
        norm = _normalize_num(m.group(1))
        try:
            val = float(norm)
        except ValueError:
            continue
        if "." not in norm and 1990 <= val <= 2035:
            continue
        if "." in norm or val >= 15:
            nums.add(norm)
    return nums


def _collect_resume_text(tailored: TailoredResume) -> str:
    """Collect ONLY resume body text (excluding fit_note & omitted_gaps)."""
    chunks: List[str] = [tailored.summary]
    for row in tailored.skills:
        chunks.append(f"{row.category}: {row.items}")
    chunks.extend(tailored.experience.current_role_bullets)
    chunks.extend(tailored.experience.internship_bullets)
    for proj in tailored.projects:
        chunks.append(f"{proj.name} {proj.tech_stack}")
        chunks.extend(proj.bullets)
    return "\n".join(chunks)


def audit_tailored_resume(
    tailored: TailoredResume,
    profile: CandidateProfile,
    target_company: str = "",
) -> AuditReport:
    """
    Deterministically audit a TailoredResume against CandidateProfile to ensure
    zero fabricated tools, percentages, or numeric metrics.
    """
    bank_text = _extract_verified_bank_corpus(profile)
    resume_text = _collect_resume_text(tailored)

    unverified_tools: List[str] = []
    unverified_metrics: List[str] = []
    violations: List[str] = []

    target_company_lower = target_company.strip().lower()

    # 1. Tech/Tool Whitelist Check
    for label, pattern_str in TECH_LEXICON:
        pattern = re.compile(pattern_str, re.IGNORECASE)
        if pattern.search(bank_text):
            continue  # Verified in experience_bank.md -> allowed
        # Allow mentioning the target company name in summary (e.g. "Databricks's AI Engineer mission")
        if target_company_lower and label.lower() == target_company_lower:
            non_summary_text = "\n".join(
                [f"{r.category}: {r.items}" for r in tailored.skills]
                + tailored.experience.current_role_bullets
                + tailored.experience.internship_bullets
                + [f"{p.name} {p.tech_stack} " + " ".join(p.bullets) for p in tailored.projects]
            )
            if not pattern.search(non_summary_text):
                continue
        if pattern.search(resume_text):
            unverified_tools.append(label)
            violations.append(f"Unverified tool/skill not in experience_bank.md: '{label}'")

    # 2. Percentage Check (every X% in resume must exist in experience_bank.md)
    bank_percents = _extract_percentages(bank_text)
    resume_percents = _extract_percentages(resume_text)
    for pct in sorted(resume_percents - bank_percents):
        unverified_metrics.append(f"{pct}%")
        violations.append(f"Unverified percentage '{pct}%' not found in experience_bank.md")

    # 3. Significant Numeric Metric Check (decimals & integers >= 15)
    bank_nums = _extract_significant_numbers(bank_text) | bank_percents
    resume_nums = _extract_significant_numbers(resume_text)
    for num in sorted(resume_nums - bank_nums):
        if f"{num}%" in unverified_metrics:
            continue
        unverified_metrics.append(num)
        violations.append(f"Unverified metric/number '{num}' not found in experience_bank.md")

    return AuditReport(
        passed=len(violations) == 0,
        violations=violations,
        unverified_tools=unverified_tools,
        unverified_metrics=unverified_metrics,
    )
