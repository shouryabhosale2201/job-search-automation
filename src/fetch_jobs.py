from __future__ import annotations

import concurrent.futures
import hashlib
import html
import json
import logging
import os
import re
import time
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


def _parse_workday_posted_on(text: Optional[str], now_utc: Optional[datetime] = None) -> Optional[datetime]:
    """Parse Workday relative postedOn labels ('Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago')."""
    if not text:
        return None
    now = now_utc or datetime.now(timezone.utc)
    lower = text.strip().lower()
    if "today" in lower:
        return now - timedelta(hours=2)
    if "yesterday" in lower:
        return now - timedelta(hours=24)
    match = re.search(r"(\d+)\+?\s+days?\s+ago", lower)
    if match:
        days = int(match.group(1))
        if "+" in lower:
            days = max(days, 31)
        return now - timedelta(days=days)
    return None


def _fetch_workable(company: str, slug: str, session: requests.Session) -> List[JobPosting]:
    """Fetch public jobs from Workable widget JSON API (includes full HTML descriptions)."""
    url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
    resp = session.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    results: List[JobPosting] = []
    for item in payload.get("jobs", []):
        raw_id = str(item.get("shortcode") or item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        job_url = str(item.get("url") or item.get("shortlink") or "").strip()
        pub_raw = str(item.get("published_on") or "").strip()
        published_at = parse_iso_datetime(pub_raw)
        if not (raw_id and title and job_url and published_at):
            continue

        loc_parts = [str(item.get("city") or "").strip(), str(item.get("state") or "").strip(), str(item.get("country") or "").strip()]
        loc_parts = [p for p in loc_parts if p]
        if item.get("telecommuting") and not any("remote" in p.lower() for p in loc_parts):
            loc_parts.append("Remote")
        location_str = ", ".join(loc_parts) if loc_parts else ("Remote" if item.get("telecommuting") else "Unspecified")

        desc = strip_html(f"{item.get('description') or ''}\n{item.get('requirements') or ''}")
        results.append(
            JobPosting(
                job_id=f"workable:{slug}:{raw_id}",
                ats="workable",
                company=company,
                slug=slug,
                title=title,
                location=location_str,
                url=job_url,
                published_at=published_at,
                description=desc,
            )
        )
    return results


def _fetch_smartrecruiters(
    company: str,
    slug: str,
    session: requests.Session,
    max_age_hours: int = 168,
) -> List[JobPosting]:
    """Fetch India/Remote postings from SmartRecruiters public JSON API with selective JD detail fetch."""
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=50&q=India"
    resp = session.get(url, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max(max_age_hours, 48))
    results: List[JobPosting] = []
    detail_fetches = 0

    for item in payload.get("content", []):
        raw_id = str(item.get("id") or "").strip()
        title = str(item.get("name") or "").strip()
        published_at = parse_iso_datetime(item.get("releasedDate"))
        if not (raw_id and title and published_at):
            continue

        loc_obj = item.get("location") or {}
        loc_str = str(loc_obj.get("fullLocation") or "").strip()
        if not loc_str:
            parts = [str(loc_obj.get("city") or "").strip(), str(loc_obj.get("country") or "").strip()]
            loc_str = ", ".join(p for p in parts if p) or "India"
        if loc_obj.get("remote") and "remote" not in loc_str.lower():
            loc_str = f"{loc_str} (Remote)"

        job_url = f"https://jobs.smartrecruiters.com/{slug}/{raw_id}"
        description = ""

        # Fetch full JD JSON only for recent, role-matching postings to keep CI fast
        ref_url = str(item.get("ref") or "").strip()
        if ref_url and published_at >= cutoff and matches_role(title) and detail_fetches < 12:
            detail_fetches += 1
            try:
                d_resp = session.get(ref_url, timeout=REQUEST_TIMEOUT)
                if d_resp.status_code == 200:
                    d_json = d_resp.json()
                    job_url = str(d_json.get("applyUrl") or d_json.get("postingUrl") or job_url)
                    sections = ((d_json.get("jobAd") or {}).get("sections") or {})
                    sec_texts = []
                    for key in ("jobDescription", "qualifications", "additionalInformation"):
                        sec = sections.get(key) or {}
                        if sec.get("text"):
                            sec_texts.append(strip_html(str(sec["text"])))
                    description = "\n\n".join(t for t in sec_texts if t)
            except requests.RequestException:
                pass

        results.append(
            JobPosting(
                job_id=f"smartrecruiters:{slug}:{raw_id}",
                ats="smartrecruiters",
                company=company,
                slug=slug,
                title=title,
                location=loc_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def _fetch_workday(
    company: str,
    slug: str,
    session: requests.Session,
    max_age_hours: int = 168,
) -> List[JobPosting]:
    """
    Fetch India/Remote postings from Workday public CXS JSON API.
    Slug format: '<tenant>|<wd_cluster>|<site>' (e.g. 'cisco|wd5|Cisco_Careers').
    """
    parts = [p.strip() for p in slug.split("|")]
    if len(parts) != 3:
        logger.warning("Invalid Workday slug '%s' for %s; expected 'tenant|wdN|site'.", slug, company)
        return []
    tenant, wd_cluster, site = parts
    base_host = f"https://{tenant}.{wd_cluster}.myworkdayjobs.com"
    list_url = f"{base_host}/wday/cxs/{tenant}/{site}/jobs"

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max(max_age_hours, 48))

    postings: List[Dict[str, Any]] = []
    for offset in (0, 20):
        resp = session.post(
            list_url,
            json={"limit": 20, "offset": offset, "searchText": "India"},
            headers={"Content-Type": "application/json"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        batch = resp.json().get("jobPostings", [])
        if not batch:
            break
        postings.extend(batch)
        if len(batch) < 20:
            break

    results: List[JobPosting] = []
    detail_fetches = 0

    for item in postings:
        title = str(item.get("title") or "").strip()
        ext_path = str(item.get("externalPath") or "").strip()
        published_at = _parse_workday_posted_on(item.get("postedOn"), now_utc=now)
        if not (title and ext_path and published_at):
            continue

        loc_str = str(item.get("locationsText") or "India").strip()
        # Workday sometimes returns "2 Locations" in list view; treat as India since queried with searchText='India'
        if re.match(r"^\d+\s+locations?$", loc_str, re.IGNORECASE):
            loc_str = "India (Multiple Locations)"

        bullet_fields = item.get("bulletFields") or []
        req_id = str(bullet_fields[0]).strip() if bullet_fields else hashlib.sha1(ext_path.encode("utf-8")).hexdigest()[:12]
        job_url = f"{base_host}/{site}{ext_path}"
        description = ""

        # Fetch full detail JSON only for recent, role-matching postings
        if published_at >= cutoff and matches_role(title) and detail_fetches < 12:
            detail_fetches += 1
            detail_url = f"{base_host}/wday/cxs/{tenant}/{site}{ext_path}"
            try:
                d_resp = session.get(detail_url, timeout=REQUEST_TIMEOUT)
                if d_resp.status_code == 200:
                    info = d_resp.json().get("jobPostingInfo") or {}
                    if info.get("location"):
                        loc_str = str(info["location"]).strip()
                    if info.get("externalUrl"):
                        job_url = str(info["externalUrl"]).strip()
                    if info.get("jobDescription"):
                        description = strip_html(str(info["jobDescription"]))
                    if info.get("startDate"):
                        parsed_start = parse_iso_datetime(str(info["startDate"]))
                        if parsed_start:
                            published_at = parsed_start
            except requests.RequestException:
                pass

        results.append(
            JobPosting(
                job_id=f"workday:{tenant}:{req_id}",
                ats="workday",
                company=company,
                slug=tenant,
                title=title,
                location=loc_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )
    return results


def fetch_company_jobs(entry: Dict[str, str], max_age_hours: int = 168) -> List[JobPosting]:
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
        if ats == "workable":
            return _fetch_workable(company, slug, session)
        if ats == "smartrecruiters":
            return _fetch_smartrecruiters(company, slug, session, max_age_hours=max_age_hours)
        if ats == "workday":
            return _fetch_workday(company, slug, session, max_age_hours=max_age_hours)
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


# Explicit YOE range inside a job title (e.g. "7 to 8 yrs", "5+ years")
TITLE_YOE_PATTERN = re.compile(r"(?:^|[^0-9])(\d{1,2})\s*(?:\+|to|-|–)\s*(?:\d{1,2}\s*)?(?:years?|yrs?)\b", re.IGNORECASE)


def matches_experience(title: str, description: str) -> bool:
    """Return True for 0-3 YOE roles; exclude Staff/Principal/Lead/Manager/Director/Senior/5+ YOE."""
    if SENIORITY_EXCLUDE_PATTERN.search(title):
        return False

    for match in TITLE_YOE_PATTERN.finditer(title):
        try:
            if 5 <= int(match.group(1)) <= 25:
                return False
        except ValueError:
            continue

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


def _fetch_adzuna_india(session: requests.Session, max_age_hours: int = 48) -> List[JobPosting]:
    """
    Fetch fresh India SWE/Backend/AI postings from Adzuna official India API
    (optional free tier: 250 calls/day via ADZUNA_APP_ID & ADZUNA_APP_KEY).
    """
    app_id = os.getenv("ADZUNA_APP_ID", "").strip()
    app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
    if not (app_id and app_key):
        logger.info("ADZUNA_APP_ID / ADZUNA_APP_KEY not set; skipping Adzuna India API.")
        return []

    max_days_old = max(1, (max_age_hours + 23) // 24)
    queries = ["software engineer", "backend engineer", "ai engineer"]
    seen_ids = set()
    results: List[JobPosting] = []

    for q in queries:
        try:
            resp = session.get(
                "https://api.adzuna.com/v1/api/jobs/in/search/1",
                params={
                    "app_id": app_id,
                    "app_key": app_key,
                    "what": q,
                    "results_per_page": 30,
                    "max_days_old": max_days_old,
                    "sort_by": "date",
                },
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            items = resp.json().get("results", [])
        except Exception as exc:  # noqa: BLE001
            logger.warning("Adzuna India query '%s' failed: %s", q, exc)
            continue

        for item in items:
            raw_id = str(item.get("id") or "").strip()
            if not raw_id or raw_id in seen_ids:
                continue
            seen_ids.add(raw_id)
            title = str(item.get("title") or "").strip()
            company = str((item.get("company") or {}).get("display_name") or "Unknown").strip()
            loc = str((item.get("location") or {}).get("display_name") or "India").strip()
            job_url = str(item.get("redirect_url") or "").strip()
            published_at = parse_iso_datetime(item.get("created"))
            if not (title and job_url and published_at):
                continue
            slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "adzuna"
            description = strip_html(str(item.get("description") or ""))
            results.append(
                JobPosting(
                    job_id=f"adzuna:{slug}:{raw_id}",
                    ats="adzuna",
                    company=company,
                    slug=slug,
                    title=title,
                    location=loc,
                    url=job_url,
                    published_at=published_at,
                    description=description,
                )
            )
    return results


INDIA_CITY_HUB_SOURCES: List[Tuple[str, str, str]] = [
    ("jobsinblr", "https://jobsinblr.in", "/software-engineer-jobs/?exp=1-3"),
    ("jobsinblr", "https://jobsinblr.in", "/ai-ml-jobs/?exp=1-3"),
    ("jobsinblr", "https://jobsinblr.in", "/backend-developer-jobs/?exp=1-3"),
    ("jobsinblr", "https://jobsinblr.in", "/full-stack-developer-jobs/?exp=1-3"),
    ("hydjobs", "https://hydjobs.in", "/software-engineer-jobs/?exp=1-3"),
    ("hydjobs", "https://hydjobs.in", "/ai-ml-jobs/?exp=1-3"),
    ("jobsinbombay", "https://jobsinbombay.in", "/software-engineer-jobs/?exp=1-3"),
]


def _extract_jobposting_jsonld(html_text: str) -> Optional[Dict[str, Any]]:
    """Extract the Schema.org JobPosting JSON-LD block from a public job detail page."""
    soup = BeautifulSoup(html_text, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        raw = (script.string or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for obj in items:
            if isinstance(obj, dict) and obj.get("@type") == "JobPosting":
                return obj
    return None


def _fetch_india_city_hubs(
    session: requests.Session,
    max_age_hours: int = 48,
    max_detail_fetches: int = 25,
) -> List[JobPosting]:
    """
    Politely fetch fresh 1-3 YOE India jobs from jobsinblr.in and sister city hubs
    (hydjobs.in, jobsinbombay.in) via allowed public HTML + Schema.org JobPosting JSON-LD.
    Strictly respects robots.txt (Allow: /, never touches /api/).
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=max(max_age_hours, 48))

    # 1. Collect candidate job detail URLs from allowed category pages
    candidate_links: List[Tuple[str, str, str, str]] = []  # (hub_key, base_url, raw_id, full_url)
    seen_ids = set()

    for hub_key, base_url, path in INDIA_CITY_HUB_SOURCES:
        try:
            resp = session.get(f"{base_url}{path}", timeout=REQUEST_TIMEOUT)
            if resp.status_code != 200:
                continue
        except requests.RequestException as exc:
            logger.debug("India hub listing failed (%s%s): %s", base_url, path, exc)
            continue

        soup = BeautifulSoup(resp.text, "html.parser")
        for anchor in soup.find_all("a", href=True):
            href = str(anchor["href"]).strip()
            match = re.match(r"^/job/(\d+)/([^/?#]+)", href)
            if not match:
                continue
            raw_id = match.group(1)
            link_text = " ".join(anchor.get_text(" ", strip=True).split())
            if not link_text or link_text.lower() == "view details":
                continue
            if raw_id in seen_ids:
                continue
            # Pre-filter by role + seniority before requesting the detail page
            if not matches_role(link_text) or SENIORITY_EXCLUDE_PATTERN.search(link_text):
                continue
            seen_ids.add(raw_id)
            candidate_links.append((hub_key, base_url, raw_id, f"{base_url}{href}"))

    # 2. Fetch detail pages politely (capped at max_detail_fetches) and parse JobPosting JSON-LD
    results: List[JobPosting] = []
    for hub_key, _base_url, raw_id, detail_url in candidate_links[:max_detail_fetches]:
        try:
            time.sleep(0.15)
            d_resp = session.get(detail_url, timeout=REQUEST_TIMEOUT)
            if d_resp.status_code != 200:
                continue
        except requests.RequestException:
            continue

        ld = _extract_jobposting_jsonld(d_resp.text)
        if not ld:
            continue

        title = str(ld.get("title") or "").strip()
        published_at = parse_iso_datetime(ld.get("datePosted"))
        if not (title and published_at):
            continue
        if published_at < cutoff:
            continue

        org = ld.get("hiringOrganization") or {}
        company = str(org.get("name") or "Unknown").strip() if isinstance(org, dict) else str(org).strip()
        slug = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or hub_key

        loc_default = {"jobsinblr": "Bengaluru, India", "hydjobs": "Hyderabad, India", "jobsinbombay": "Mumbai, India"}.get(
            hub_key, "India"
        )
        loc_obj = ld.get("jobLocation")
        loc_str = loc_default
        if isinstance(loc_obj, dict):
            addr = loc_obj.get("address") or {}
            city = str(addr.get("addressLocality") or "").strip()
            if city:
                loc_str = f"{city}, India" if "india" not in city.lower() else city

        description = strip_html(str(ld.get("description") or ""))
        job_url = str(ld.get("url") or detail_url).strip()

        results.append(
            JobPosting(
                job_id=f"jobsinblr:{hub_key}:{raw_id}",
                ats="jobsinblr",
                company=company,
                slug=slug,
                title=title,
                location=loc_str,
                url=job_url,
                published_at=published_at,
                description=description,
            )
        )

    return results


def fetch_global_public_feeds(max_age_hours: int = 48) -> List[JobPosting]:
    """Fetch jobs across global public multi-company feeds, India city hubs (jobsinblr.in), and optional Adzuna India API."""
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/html"})
    feeds = [
        ("Himalayas", lambda s: _fetch_himalayas(s)),
        ("Jobicy", lambda s: _fetch_jobicy(s)),
        ("Remotive", lambda s: _fetch_remotive(s)),
        ("RemoteOK", lambda s: _fetch_remoteok(s)),
        ("India City Hubs (jobsinblr)", lambda s: _fetch_india_city_hubs(s, max_age_hours=max_age_hours)),
        ("Adzuna India", lambda s: _fetch_adzuna_india(s, max_age_hours=max_age_hours)),
    ]
    collected: List[JobPosting] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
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

    # Optionally discover brand-new public ATS boards across all 6 platforms via SERPER_API_KEY
    existing_keys = {(c["ats"].lower().strip(), c["slug"].lower().strip()) for c in companies}
    discovered_companies = discover_live_ats_companies(
        existing_keys=existing_keys,
        max_age_hours=effective_max_age,
    )
    all_target_companies = list(companies) + discovered_companies

    all_jobs: List[JobPosting] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(fetch_company_jobs, c, effective_max_age): c["name"]
            for c in all_target_companies
        }
        for future in concurrent.futures.as_completed(future_map):
            company_name = future_map[future]
            try:
                company_jobs = future.result()
                logger.info("Fetched %d postings from %s", len(company_jobs), company_name)
                all_jobs.extend(company_jobs)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Worker failed for %s: %s", company_name, exc)

    if include_global_feeds:
        all_jobs.extend(fetch_global_public_feeds(max_age_hours=effective_max_age))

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
