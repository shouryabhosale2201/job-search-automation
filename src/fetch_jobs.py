from __future__ import annotations

import concurrent.futures
import hashlib
import html
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
import yaml
from bs4 import BeautifulSoup

from src.discover_ats import discover_live_ats_companies
from src.models import JobPosting
from src.semantic_ranker import compute_semantic_similarities

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 15
USER_AGENT = "job-tailor-bot/1.0 (+https://github.com/shourya-bhosale/job-tailor-bot)"

DEFAULT_CORE_STACK: Dict[str, float] = {
    "Node.js": 3.5,
    "Python": 3.5,
    "JavaScript": 2.5,
    "TypeScript": 2.0,
    "React": 2.5,
    "Express.js": 2.0,
    "PostgreSQL": 2.5,
    "MongoDB": 2.0,
    "AWS": 2.5,
    "Docker": 2.0,
    "Kubernetes": 2.0,
    "CI/CD": 2.0,
    "MCP": 4.0,
    "AI Agents": 4.0,
    "Playwright": 1.5,
    "Java": 1.5,
    "C++": 1.0,
}

# Regex aliases so JD variations match canonical core stack labels accurately
STACK_PATTERNS: Dict[str, re.Pattern] = {
    "Node.js": re.compile(r"\bnode(?:\.js|js)?\b", re.IGNORECASE),
    "Python": re.compile(r"\bpython\b", re.IGNORECASE),
    "JavaScript": re.compile(r"\b(?:javascript|es6)\b", re.IGNORECASE),
    "TypeScript": re.compile(r"\btypescript\b", re.IGNORECASE),
    "React": re.compile(r"\breact(?:\.js|js)?\b", re.IGNORECASE),
    "Express.js": re.compile(r"\bexpress(?:\.js|js)?\b", re.IGNORECASE),
    "Next.js": re.compile(r"\bnext(?:\.js|js)\b", re.IGNORECASE),
    "PostgreSQL": re.compile(r"\bpostgres(?:ql)?\b", re.IGNORECASE),
    "MongoDB": re.compile(r"\bmongodb\b", re.IGNORECASE),
    "AWS": re.compile(r"\b(?:aws|amazon web services|lambda|s3)\b", re.IGNORECASE),
    "Docker": re.compile(r"\bdocker\b", re.IGNORECASE),
    "Kubernetes": re.compile(r"\b(?:kubernetes|k8s)\b", re.IGNORECASE),
    "CI/CD": re.compile(r"\b(?:ci\s*/\s*cd|gitlab\s+ci|github actions|continuous integration)\b", re.IGNORECASE),
    "MCP": re.compile(r"\b(?:mcp|model context protocol)\b", re.IGNORECASE),
    "AI Agents": re.compile(
        r"\b(?:ai agents?|agentic|llm agents?|multi-?agent|langfuse|chromadb|claude|function calling|react loop)\b",
        re.IGNORECASE,
    ),
    "Playwright": re.compile(r"\bplaywright\b", re.IGNORECASE),
    "Java": re.compile(r"\bjava\b", re.IGNORECASE),
    "C++": re.compile(r"c\+\+", re.IGNORECASE),
}

# Role title allowlist (Software, Backend, Full-Stack, AI/GenAI, Founding, Platform, Frontend Engineer)
ROLE_INCLUDE_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bsoftware\s+(?:development\s+)?engineer\b", re.IGNORECASE),
    re.compile(r"\bsde\b", re.IGNORECASE),
    re.compile(r"\bback[-\s]?end\s+(?:software\s+)?(?:engineer|developer)\b", re.IGNORECASE),
    re.compile(r"\bfull[-\s]?stack\s+(?:software\s+)?(?:engineer|developer)\b", re.IGNORECASE),
    re.compile(r"\bfront[-\s]?end\s+(?:software\s+)?(?:engineer|developer)\b", re.IGNORECASE),
    re.compile(r"\b(?:ai|gen\s*ai|generative\s+ai|applied\s+ai|llm|agentic\s+ai|ml)\s+(?:software\s+|platform\s+)?(?:engineer|developer)\b", re.IGNORECASE),
    re.compile(r"\bforward\s+deployed\s+(?:software\s+)?engineer\b", re.IGNORECASE),
    re.compile(r"\bfounding\s+(?:software\s+|ai\s+|full[-\s]?stack\s+|backend\s+)?engineer\b", re.IGNORECASE),
    re.compile(r"\bmember\s+of\s+technical\s+staff\b", re.IGNORECASE),
    re.compile(r"\bproduct\s+engineer\b", re.IGNORECASE),
    re.compile(r"\bplatform\s+(?:software\s+)?engineer\b", re.IGNORECASE),
]

# Roles to exclude even if they contain "engineer"
ROLE_EXCLUDE_PATTERNS: List[re.Pattern] = [
    re.compile(r"\b(?:sales|solutions|pre-?sales|customer|support|field|network|hardware|embedded|firmware|mechanical|electrical|civil|security\s+sales|qa\s+manual|test\s+automation|sdet|data\s+analyst|recruiter|marketing|account)\b", re.IGNORECASE),
    re.compile(r"\b(?:ios|android|mobile|swift|kotlin|flutter|unity|game|graphics|gpu\s+kernel|asic|rtl|vlsi)\b", re.IGNORECASE),
]

# Seniority exclusions for 0-3 YOE targeting
SENIORITY_EXCLUDE_PATTERN = re.compile(
    r"\b(?:staff|principal|lead|manager|director|vp|vice\s+president|head\s+of|architect|"
    r"distinguished|fellow|senior|sr\.?|iii|iv|v|l5|l6|l7|l8|ic4|ic5|ic6|"
    r"(?:sde|swe|software\s+engineer|engineer)[\s-]*(?:3|iii|4|iv|5|v)|engineering\s+manager|tech\s+lead|team\s+lead)\b",
    re.IGNORECASE,
)

# Minimum YOE requirement detection in JD text (excludes 5+ YOE roles)
YOE_REQUIREMENT_PATTERN = re.compile(
    r"(?:minimum\s+(?:of\s+)?|at\s+least\s+|requires?\s+)?(\d{1,2})\s*(?:\+|to|-|–)?\s*(?:\d{1,2}\s*)?"
    r"years?\s+(?:of\s+)?(?:[a-zA-Z0-9+/.-]+\s+){0,4}experience",
    re.IGNORECASE,
)

INDIA_LOCATION_PATTERN = re.compile(
    r"\b(?:india|pune|bengaluru|bangalore|hyderabad|mumbai|gurugram|gurgaon|noida|delhi|ncr|chennai|kolkata|ahmedabad)\b",
    re.IGNORECASE,
)

# Strictly allow Global/Worldwide/Anywhere/APAC/unqualified Remote (avoid country-locked remote like "Remote, Israel")
UNQUALIFIED_OR_GLOBAL_REMOTE_PATTERN = re.compile(
    r"^(?:fully\s+)?(?:remote|anywhere|worldwide|global|apac|asia|distributed)"
    r"(?:\s*[-–/,()]*\s*(?:global|worldwide|anywhere|distributed|international|apac|asia|remote|work\s+from\s+anywhere))*$"
    r"|\b(?:global\s+remote|remote\s*[-–/:(]\s*(?:global|worldwide|anywhere|apac|asia)|worldwide|anywhere|distributed\s+team)\b",
    re.IGNORECASE,
)

# Remote jobs restricted to non-India geographies (e.g. "Remote - US", "Remote (UK)", "EMEA Remote")
NON_INDIA_REMOTE_RESTRICTIONS = re.compile(
    r"\b(?:us|u\.s\.|u\.s\.a\.|usa|united\s+states|north\s+america|americas|canada|uk|u\.k\.|united\s+kingdom|"
    r"europe|eu|emea|latam|latin\s+america|brazil|mexico|germany|france|spain|poland|ireland|israel|"
    r"netherlands|australia|new\s+zealand|japan|singapore|philippines|indonesia|san\s+francisco|new\s+york|seattle|austin|boston|london|berlin|toronto)\b",
    re.IGNORECASE,
)


def strip_html(raw_text: str) -> str:
    """Unescape HTML entities and convert HTML markup into clean plain text."""
    if not raw_text:
        return ""
    unescaped = html.unescape(raw_text)
    soup = BeautifulSoup(unescaped, "html.parser")
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def parse_iso_datetime(value: Optional[str]) -> Optional[datetime]:
    """Parse ISO8601 strings (including trailing 'Z') into timezone-aware UTC datetimes."""
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def load_companies_config(config_path: Path) -> Tuple[List[Dict[str, str]], Dict[str, float], Dict[str, Any]]:
    """Load target companies, stack weights, and filter defaults from YAML."""
    with config_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    companies = data.get("companies", [])
    core_stack = data.get("core_stack", DEFAULT_CORE_STACK)
    filters = data.get("filters", {})
    return companies, core_stack, filters


def load_seen_jobs(state_path: Path) -> Dict[str, Any]:
    """Load persisted seen job IDs from state/seen_jobs.json."""
    if not state_path.exists():
        return {"seen_ids": {}, "last_run_utc": None}
    try:
        with state_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or "seen_ids" not in data:
            return {"seen_ids": {}, "last_run_utc": None}
        return data
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("Failed to read %s (%s); starting with empty state.", state_path, exc)
        return {"seen_ids": {}, "last_run_utc": None}


def save_seen_jobs(state_path: Path, seen_jobs: Iterable[JobPosting]) -> Dict[str, Any]:
    """Record processed jobs into state/seen_jobs.json so they are never processed twice."""
    state = load_seen_jobs(state_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    seen_ids = state.setdefault("seen_ids", {})
    for job in seen_jobs:
        seen_ids[job.job_id] = {
            "company": job.company,
            "title": job.title,
            "location": job.location,
            "url": job.url,
            "first_seen_utc": now_iso,
        }
    state["last_run_utc"] = now_iso
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
    tmp_path.replace(state_path)
    return state


def _fetch_greenhouse(company: str, slug: str, session: requests.Session) -> List[JobPosting]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = session.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    results: List[JobPosting] = []
    for item in payload.get("jobs", []):
        raw_id = str(item.get("id", "")).strip()
        title = str(item.get("title", "")).strip()
        job_url = str(item.get("absolute_url", "")).strip()
        location = (item.get("location") or {}).get("name") or ""
        published_at = parse_iso_datetime(item.get("first_published")) or parse_iso_datetime(item.get("updated_at"))
        if not (raw_id and title and job_url and published_at):
            continue
        description = strip_html(item.get("content") or "")
        results.append(
            JobPosting(
                job_id=f"greenhouse:{slug}:{raw_id}",
                ats="greenhouse",
                company=company,
                slug=slug,
                title=title,
                location=location.strip(),
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def _fetch_lever(company: str, slug: str, session: requests.Session) -> List[JobPosting]:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = session.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, list):
        return []
    results: List[JobPosting] = []
    for item in payload:
        raw_id = str(item.get("id", "")).strip()
        title = str(item.get("text", "")).strip()
        job_url = str(item.get("hostedUrl") or item.get("applyUrl") or "").strip()
        created_ms = item.get("createdAt")
        if not (raw_id and title and job_url and created_ms):
            continue
        published_at = datetime.fromtimestamp(float(created_ms) / 1000.0, tz=timezone.utc)
        categories = item.get("categories") or {}
        locations: List[str] = []
        if categories.get("location"):
            locations.append(str(categories["location"]))
        for loc in categories.get("allLocations") or []:
            if loc and str(loc) not in locations:
                locations.append(str(loc))
        workplace = item.get("workplaceType")
        if workplace and str(workplace).lower() == "remote" and not any("remote" in l.lower() for l in locations):
            locations.append("Remote")
        location_str = " / ".join(locations) if locations else "Unspecified"

        desc_parts = [item.get("descriptionPlain") or strip_html(item.get("description") or "")]
        for lst in item.get("lists") or []:
            heading = lst.get("text") or ""
            body = strip_html(lst.get("content") or "")
            if heading or body:
                desc_parts.append(f"{heading}\n{body}".strip())
        if item.get("additionalPlain"):
            desc_parts.append(str(item["additionalPlain"]))
        description = "\n\n".join(p for p in desc_parts if p).strip()

        results.append(
            JobPosting(
                job_id=f"lever:{slug}:{raw_id}",
                ats="lever",
                company=company,
                slug=slug,
                title=title,
                location=location_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def _fetch_ashby(company: str, slug: str, session: requests.Session) -> List[JobPosting]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp = session.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    results: List[JobPosting] = []
    for item in payload.get("jobs", []):
        raw_id = str(item.get("id", "")).strip()
        title = str(item.get("title", "")).strip()
        job_url = str(item.get("jobUrl") or item.get("applyUrl") or "").strip()
        published_at = parse_iso_datetime(item.get("publishedAt"))
        if not (raw_id and title and job_url and published_at):
            continue

        locations: List[str] = []
        if item.get("location"):
            locations.append(str(item["location"]))
        for sec in item.get("secondaryLocations") or []:
            sec_loc = sec.get("location") if isinstance(sec, dict) else str(sec)
            if sec_loc and sec_loc not in locations:
                locations.append(sec_loc)
        if item.get("isRemote") and not any("remote" in l.lower() for l in locations):
            locations.append("Remote")
        location_str = " / ".join(locations) if locations else "Unspecified"

        description = item.get("descriptionPlain") or strip_html(item.get("descriptionHtml") or "")
        results.append(
            JobPosting(
                job_id=f"ashby:{slug}:{raw_id}",
                ats="ashby",
                company=company,
                slug=slug,
                title=title,
                location=location_str,
                url=job_url,
                published_at=published_at,
                description=description.strip(),
            )
        )
    return results


def fetch_company_jobs(entry: Dict[str, str]) -> List[JobPosting]:
    """Fetch all jobs for a single company config entry with graceful error handling."""
    company = entry["name"]
    ats = entry["ats"].lower().strip()
    slug = entry["slug"].strip()
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})

    try:
        if ats == "greenhouse":
            return _fetch_greenhouse(company, slug, session)
        if ats == "lever":
            return _fetch_lever(company, slug, session)
        if ats == "ashby":
            return _fetch_ashby(company, slug, session)
        logger.warning("Unsupported ATS '%s' for %s; skipping.", ats, company)
        return []
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        logger.warning("HTTP %s fetching %s (%s/%s); skipping.", status, company, ats, slug)
        return []
    except requests.RequestException as exc:
        logger.warning("Network error fetching %s (%s/%s): %s", company, ats, slug, exc)
        return []
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unexpected error parsing %s (%s/%s): %s", company, ats, slug, exc)
        return []


def matches_role(title: str) -> bool:
    """Return True if the job title matches target SWE/Backend/Full-Stack/AI roles."""
    if any(p.search(title) for p in ROLE_EXCLUDE_PATTERNS):
        return False
    return any(p.search(title) for p in ROLE_INCLUDE_PATTERNS)


def matches_location(location: str, title: str = "") -> bool:
    """Return True if the job is in India (Pune/Bengaluru/Hyderabad/Remote) or Global Remote."""
    combined = f"{location} {title}".strip()
    if INDIA_LOCATION_PATTERN.search(combined):
        return True
    cleaned_loc = re.sub(r"\s+", " ", location.strip())
    if UNQUALIFIED_OR_GLOBAL_REMOTE_PATTERN.search(cleaned_loc):
        if NON_INDIA_REMOTE_RESTRICTIONS.search(combined):
            return False
        return True
    return False


def matches_experience(title: str, description: str) -> bool:
    """Return True for 0-3 YOE roles; exclude Staff/Principal/Lead/Manager/Director/Senior/5+ YOE."""
    if SENIORITY_EXCLUDE_PATTERN.search(title):
        return False

    # Inspect explicit minimum YOE mentions in the description; reject if >= 5 years required
    for match in YOE_REQUIREMENT_PATTERN.finditer(description):
        try:
            min_years = int(match.group(1))
        except ValueError:
            continue
        if 5 <= min_years <= 25:
            return False
    return True


def score_job(
    job: JobPosting,
    core_stack: Optional[Dict[str, float]] = None,
    now_utc: Optional[datetime] = None,
) -> Tuple[float, List[str]]:
    """Score a matching job against the core stack, role focus, location, and recency."""
    stack_weights = core_stack or DEFAULT_CORE_STACK
    now = now_utc or datetime.now(timezone.utc)
    text = f"{job.title}\n{job.description}"

    score = 0.0
    matched: List[str] = []
    for tech, weight in stack_weights.items():
        pattern = STACK_PATTERNS.get(tech) or re.compile(rf"\b{re.escape(tech)}\b", re.IGNORECASE)
        if pattern.search(text):
            score += float(weight)
            matched.append(tech)

    # Bonus for high-priority role focus
    title_lower = job.title.lower()
    if any(k in title_lower for k in ("ai", "genai", "gen ai", "llm", "agent")):
        score += 2.0
    elif any(k in title_lower for k in ("full-stack", "full stack", "fullstack", "backend", "back-end")):
        score += 1.5
    else:
        score += 1.0

    # Bonus for Pune/Bengaluru/Hyderabad/India over generic remote
    loc_lower = job.location.lower()
    if "pune" in loc_lower:
        score += 2.0
    elif any(city in loc_lower for city in ("bengaluru", "bangalore", "hyderabad", "india")):
        score += 1.5
    elif "remote" in loc_lower:
        score += 1.0

    # Freshness tie-breaker (up to +1.0 for jobs posted right now)
    age_hours = max(0.0, (now - job.published_at).total_seconds() / 3600.0)
    score += max(0.0, 1.0 - (age_hours / 48.0))

    return round(score, 2), matched


def filter_and_rank_jobs(
    jobs: List[JobPosting],
    seen_ids: Dict[str, Any],
    core_stack: Optional[Dict[str, float]] = None,
    max_age_hours: int = 48,
    max_jobs: int = 5,
    now_utc: Optional[datetime] = None,
    profile_text: Optional[str] = None,
    allow_semantic_api: bool = True,
) -> List[JobPosting]:
    """Filter by freshness, role, location, experience, deduplicate, hybrid-rank (keyword + semantic), and return top N."""
    now = now_utc or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max_age_hours)

    candidates: List[JobPosting] = []
    local_seen = set(seen_ids.keys())

    for job in jobs:
        if job.job_id in local_seen:
            continue
        if job.published_at < cutoff:
            continue
        if not matches_role(job.title):
            continue
        if not matches_location(job.location, job.title):
            continue
        if not matches_experience(job.title, job.description):
            continue

        job_score, matched = score_job(job, core_stack=core_stack, now_utc=now)
        ranked_job = job.model_copy(update={"score": job_score, "matched_skills": matched})
        candidates.append(ranked_job)
        local_seen.add(job.job_id)

    # Pre-sort by keyword score and keep top 40 before semantic embedding pass (keeps API calls fast & cheap)
    candidates.sort(key=lambda j: (j.score, j.published_at), reverse=True)
    shortlist = candidates[:40]

    if profile_text and shortlist:
        sims, method = compute_semantic_similarities(
            profile_text=profile_text,
            jobs=shortlist,
            allow_api=allow_semantic_api,
        )
        blended: List[JobPosting] = []
        for job, sim in zip(shortlist, sims):
            hybrid_score = round(job.score + (sim * 15.0), 2)
            blended.append(
                job.model_copy(
                    update={
                        "score": hybrid_score,
                        "semantic_score": round(sim, 3),
                        "semantic_method": method,
                    }
                )
            )
        blended.sort(key=lambda j: (j.score, j.published_at), reverse=True)
        return blended[:max_jobs]

    return shortlist[:max_jobs]


def _fetch_himalayas(session: requests.Session, max_items: int = 160) -> List[JobPosting]:
    """Fetch recent global remote jobs across thousands of startups via Himalayas public API."""
    results: List[JobPosting] = []
    for offset in range(0, max_items, 20):
        try:
            resp = session.get(
                f"https://himalayas.app/jobs/api?limit=20&offset={offset}",
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            jobs = resp.json().get("jobs", [])
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error fetching Himalayas offset=%d: %s", offset, exc)
            break
        if not jobs:
            break
        for item in jobs:
            raw_id = str(item.get("guid") or item.get("applicationLink") or "").strip()
            title = str(item.get("title") or "").strip()
            company = str(item.get("companyName") or "").strip()
            slug = str(item.get("companySlug") or re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "himalayas")
            job_url = str(item.get("applicationLink") or item.get("guid") or "").strip()
            pub_ts = item.get("pubDate")
            if not (raw_id and title and company and job_url and pub_ts):
                continue
            published_at = datetime.fromtimestamp(float(pub_ts), tz=timezone.utc)
            locs = item.get("locationRestrictions") or []
            location_str = " / ".join(str(x) for x in locs if x) if locs else "Remote (Global)"
            description = strip_html(item.get("description") or item.get("excerpt") or "")
            stable_id = hashlib.sha1(raw_id.encode("utf-8")).hexdigest()[:12]
            results.append(
                JobPosting(
                    job_id=f"himalayas:{slug}:{stable_id}",
                    ats="himalayas",
                    company=company,
                    slug=slug,
                    title=title,
                    location=location_str,
                    url=job_url,
                    published_at=published_at,
                    description=description,
                )
            )
    return results


def _fetch_jobicy(session: requests.Session) -> List[JobPosting]:
    """Fetch recent global remote dev jobs via Jobicy public JSON API."""
    results: List[JobPosting] = []
    try:
        resp = session.get(
            "https://jobicy.com/api/v2/remote-jobs?count=50&industry=dev",
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        jobs = resp.json().get("jobs", [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Error fetching Jobicy global feed: %s", exc)
        return []

    for item in jobs:
        raw_id = str(item.get("id") or "").strip()
        title = html.unescape(str(item.get("jobTitle") or "")).strip()
        company = html.unescape(str(item.get("companyName") or "")).strip()
        slug = str(item.get("companySlug") or re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "jobicy")
        job_url = str(item.get("url") or "").strip()
        published_at = parse_iso_datetime(item.get("pubDate"))
        if not (raw_id and title and company and job_url and published_at):
            continue
        location_str = html.unescape(str(item.get("jobGeo") or "Anywhere")).strip()
        description = strip_html(item.get("jobDescription") or item.get("jobExcerpt") or "")
        results.append(
            JobPosting(
                job_id=f"jobicy:{slug}:{raw_id}",
                ats="jobicy",
                company=company,
                slug=slug,
                title=title,
                location=location_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def _fetch_remotive(session: requests.Session) -> List[JobPosting]:
    """Fetch recent global remote software dev jobs via Remotive public JSON API."""
    results: List[JobPosting] = []
    try:
        resp = session.get(
            "https://remotive.com/api/remote-jobs?category=software-dev",
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        jobs = resp.json().get("jobs", [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Error fetching Remotive global feed: %s", exc)
        return []

    for item in jobs:
        raw_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        company = str(item.get("company_name") or "").strip()
        slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "remotive"
        job_url = str(item.get("url") or "").strip()
        published_at = parse_iso_datetime(item.get("publication_date"))
        if not (raw_id and title and company and job_url and published_at):
            continue
        location_str = str(item.get("candidate_required_location") or "Worldwide").strip()
        description = strip_html(item.get("description") or "")
        results.append(
            JobPosting(
                job_id=f"remotive:{slug}:{raw_id}",
                ats="remotive",
                company=company,
                slug=slug,
                title=title,
                location=location_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def _fetch_remoteok(session: requests.Session) -> List[JobPosting]:
    """Fetch recent global remote tech jobs via RemoteOK public JSON API."""
    results: List[JobPosting] = []
    try:
        resp = session.get("https://remoteok.com/api", timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
        jobs = payload[1:] if isinstance(payload, list) and len(payload) > 1 else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("Error fetching RemoteOK global feed: %s", exc)
        return []

    for item in jobs:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or "").strip()
        title = str(item.get("position") or "").strip()
        company = str(item.get("company") or "").strip()
        slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "remoteok"
        job_url = str(item.get("apply_url") or item.get("url") or "").strip()
        epoch = item.get("epoch")
        if not (raw_id and title and company and job_url and epoch):
            continue
        published_at = datetime.fromtimestamp(float(epoch), tz=timezone.utc)
        location_str = str(item.get("location") or "Remote (Global)").strip()
        description = strip_html(item.get("description") or "")
        results.append(
            JobPosting(
                job_id=f"remoteok:{slug}:{raw_id}",
                ats="remoteok",
                company=company,
                slug=slug,
                title=title,
                location=location_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def fetch_global_public_feeds() -> List[JobPosting]:
    """Fetch jobs across all 4 zero-key global public multi-company tech feeds."""
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    feeds = [
        ("Himalayas", _fetch_himalayas),
        ("Jobicy", _fetch_jobicy),
        ("Remotive", _fetch_remotive),
        ("RemoteOK", _fetch_remoteok),
    ]
    collected: List[JobPosting] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        future_map = {executor.submit(fn, session): name for name, fn in feeds}
        for future in concurrent.futures.as_completed(future_map):
            name = future_map[future]
            try:
                items = future.result()
                logger.info("Fetched %d postings from global feed %s", len(items), name)
                collected.extend(items)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Global feed %s failed: %s", name, exc)
    return collected


def fetch_and_select_jobs(
    config_path: Path,
    state_path: Path,
    max_jobs: Optional[int] = None,
    max_age_hours: Optional[int] = None,
    max_workers: int = 12,
    profile_text: Optional[str] = None,
    allow_semantic_api: bool = True,
    include_global_feeds: bool = True,
) -> List[JobPosting]:
    """End-to-end ATS + web-discovered boards + global feeds fetch, filter, hybrid score, deduplicate, and select top jobs."""
    companies, core_stack, filters = load_companies_config(config_path)
    effective_max_jobs = int(
        max_jobs
        if max_jobs is not None
        else os.getenv("MAX_JOBS", filters.get("max_jobs", 5))
    )
    effective_max_age = int(
        max_age_hours
        if max_age_hours is not None
        else os.getenv("MAX_AGE_HOURS", filters.get("max_age_hours", 48))
    )

    # Optionally discover brand-new public Greenhouse/Lever/Ashby boards across the entire web via SERPER_API_KEY
    existing_keys = {(c["ats"].lower().strip(), c["slug"].lower().strip()) for c in companies}
    discovered_companies = discover_live_ats_companies(
        existing_keys=existing_keys,
        max_age_hours=effective_max_age,
    )
    all_target_companies = list(companies) + discovered_companies

    all_jobs: List[JobPosting] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {executor.submit(fetch_company_jobs, c): c["name"] for c in all_target_companies}
        for future in concurrent.futures.as_completed(future_map):
            company_name = future_map[future]
            try:
                company_jobs = future.result()
                logger.info("Fetched %d postings from %s", len(company_jobs), company_name)
                all_jobs.extend(company_jobs)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Worker failed for %s: %s", company_name, exc)

    if include_global_feeds:
        all_jobs.extend(fetch_global_public_feeds())

    state = load_seen_jobs(state_path)
    selected = filter_and_rank_jobs(
        jobs=all_jobs,
        seen_ids=state.get("seen_ids", {}),
        core_stack=core_stack,
        max_age_hours=effective_max_age,
        max_jobs=effective_max_jobs,
        profile_text=profile_text,
        allow_semantic_api=allow_semantic_api,
    )
    logger.info(
        "Selected %d top jobs (from %d total fetched across %d ATS boards + global feeds, window=%dh, limit=%d).",
        len(selected),
        len(all_jobs),
        len(all_target_companies),
        effective_max_age,
        effective_max_jobs,
    )
    return selected


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    root = Path(__file__).resolve().parent.parent
    jobs = fetch_and_select_jobs(
        config_path=root / "config" / "companies.yaml",
        state_path=root / "state" / "seen_jobs.json",
    )
    for idx, j in enumerate(jobs, 1):
        print(f"{idx}. [{j.score:.2f}] {j.company} — {j.title} ({j.location}) | {j.url}")
        print(f"   Matched stack: {', '.join(j.matched_skills)}")
