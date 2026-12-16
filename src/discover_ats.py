from __future__ import annotations

import logging
import os
import re
from typing import Dict, List, Set, Tuple

import requests

logger = logging.getLogger(__name__)

SERPER_ENDPOINT = "https://google.serper.dev/search"
REQUEST_TIMEOUT = 15

# Extract (ats, slug) directly from public Greenhouse, Lever, Ashby, Workable, SmartRecruiters, and Workday URLs
ATS_URL_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("greenhouse", re.compile(r"https?://(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([a-zA-Z0-9_-]+)", re.IGNORECASE)),
    ("lever", re.compile(r"https?://jobs(?:\.eu)?\.lever\.co/([a-zA-Z0-9_-]+)", re.IGNORECASE)),
    ("ashby", re.compile(r"https?://jobs\.ashbyhq\.com/([a-zA-Z0-9._-]+)", re.IGNORECASE)),
    ("workable", re.compile(r"https?://apply\.workable\.com/([a-zA-Z0-9_-]+)", re.IGNORECASE)),
    ("smartrecruiters", re.compile(r"https?://jobs\.smartrecruiters\.com/([a-zA-Z0-9_-]+)", re.IGNORECASE)),
]

WORKDAY_URL_PATTERN = re.compile(
    r"https?://([a-zA-Z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([a-zA-Z0-9_-]+)",
    re.IGNORECASE,
)

# Non-company path segments to ignore
IGNORED_SLUGS = {"embed", "jobs", "search", "careers", "apply", "api", "v1", "v0", "postings", "j", "login"}

# 8 targeted queries across all 6 major public ATS platforms (16 credits/day -> ~156 days / >5 months free on Serper).
DISCOVERY_QUERIES: List[str] = [
    # --- Dedicated India-Hub Queries ---
    (
        '(site:boards.greenhouse.io OR site:job-boards.greenhouse.io) '
        '("Bengaluru" OR "Bangalore" OR "Pune" OR "Hyderabad" OR "Mumbai" OR "India") '
        '("Software Engineer" OR "Backend Engineer" OR "Full Stack" OR "AI Engineer")'
    ),
    (
        'site:jobs.lever.co '
        '("Bengaluru" OR "Bangalore" OR "Pune" OR "Hyderabad" OR "Mumbai" OR "India") '
        '("Software Engineer" OR "Backend Engineer" OR "Full Stack" OR "AI Engineer")'
    ),
    (
        'site:jobs.ashbyhq.com '
        '("Bengaluru" OR "Bangalore" OR "Pune" OR "Hyderabad" OR "Mumbai" OR "India") '
        '("Software Engineer" OR "Backend Engineer" OR "Full Stack" OR "AI Engineer")'
    ),
    (
        '(site:apply.workable.com OR site:jobs.smartrecruiters.com) '
        '("Bengaluru" OR "Bangalore" OR "Pune" OR "Hyderabad" OR "India" OR "Remote") '
        '("Software Engineer" OR "Backend Engineer" OR "Full Stack" OR "AI Engineer")'
    ),
    (
        'site:myworkdayjobs.com '
        '("Bengaluru" OR "Bangalore" OR "Pune" OR "Hyderabad" OR "India") '
        '("Software Engineer" OR "Backend Engineer" OR "Full Stack" OR "AI Engineer")'
    ),
    # --- Dedicated Global Remote & AI/Agent Queries ---
    (
        '(site:boards.greenhouse.io OR site:job-boards.greenhouse.io) '
        '("Remote" OR "Anywhere" OR "APAC") '
        '("AI Engineer" OR "LLM" OR "MCP" OR "Node.js" OR "Python" OR "Software Engineer")'
    ),
    (
        'site:jobs.lever.co '
        '("Remote" OR "Anywhere" OR "APAC") '
        '("AI Engineer" OR "LLM" OR "MCP" OR "Node.js" OR "Python" OR "Software Engineer")'
    ),
    (
        'site:jobs.ashbyhq.com '
        '("Remote" OR "Anywhere" OR "APAC") '
        '("AI Engineer" OR "LLM" OR "MCP" OR "Node.js" OR "Python" OR "Software Engineer")'
    ),
]


def extract_ats_slug_from_url(url: str) -> Tuple[str, str]:
    """Parse a public ATS job URL into (ats, company_slug) or ('', '') if unrecognized."""
    wd_match = WORKDAY_URL_PATTERN.search(url)
    if wd_match:
        tenant, wd_cluster, site = wd_match.group(1), wd_match.group(2), wd_match.group(3)
        if tenant and wd_cluster and site and site.lower() not in {"job", "login", "wday"}:
            return "workday", f"{tenant.lower()}|{wd_cluster.lower()}|{site}"

    for ats, pattern in ATS_URL_PATTERNS:
        match = pattern.search(url)
        if match:
            slug = match.group(1).strip().rstrip("/")
            if slug and slug.lower() not in IGNORED_SLUGS:
                return ats, slug
    return "", ""


def _build_tbs_param(max_age_hours: int) -> str:
    """Map lookback hours to Google search recency parameter."""
    if max_age_hours <= 24:
        return "qdr:d"
    if max_age_hours <= 168:
        return "qdr:w"
    return "qdr:m"


def discover_live_ats_companies(
    existing_keys: Set[Tuple[str, str]],
    max_age_hours: int = 48,
    max_results_per_query: int = 100,
    max_discovered_boards: int = 80,
) -> List[Dict[str, str]]:
    """
    Search across ALL public Greenhouse, Lever, Ashby, Workable, SmartRecruiters, and Workday
    boards on the web using Serper.dev Google Search API (optional via SERPER_API_KEY).

    Returns newly discovered company entries [{name, ats, slug}] not already in companies.yaml.
    """
    api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not api_key:
        logger.info("SERPER_API_KEY not set; skipping web-wide ATS board discovery.")
        return []

    seen: Set[Tuple[str, str]] = set(existing_keys)
    discovered: List[Dict[str, str]] = []
    tbs = _build_tbs_param(max_age_hours)

    headers = {
        "X-API-KEY": api_key,
        "Content-Type": "application/json",
    }

    for query in DISCOVERY_QUERIES:
        if len(discovered) >= max_discovered_boards:
            break
        try:
            resp = requests.post(
                SERPER_ENDPOINT,
                headers=headers,
                json={"q": query, "num": max_results_per_query, "tbs": tbs},
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            logger.warning("Serper ATS discovery query failed: %s", exc)
            continue

        for item in payload.get("organic", []):
            if len(discovered) >= max_discovered_boards:
                break
            link = str(item.get("link") or "")
            ats, slug = extract_ats_slug_from_url(link)
            if not (ats and slug):
                continue
            key = (ats, slug.lower())
            if key in seen:
                continue
            seen.add(key)
            raw_label = slug.split("|")[0] if ats == "workday" else slug
            pretty_name = raw_label.replace("-", " ").replace("_", " ").title()
            discovered.append(
                {
                    "name": pretty_name,
                    "ats": ats,
                    "slug": slug,
                    "region_hint": "Web-Discovered",
                }
            )

    logger.info("Web-wide ATS discovery found %d additional public company board(s).", len(discovered))
    return discovered
