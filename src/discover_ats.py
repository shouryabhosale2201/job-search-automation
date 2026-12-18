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

# 10 clean free-tier-safe Serper queries (num=10, no tbs -> 1 credit each = 10 credits/day -> ~250 days free).
# Freshness (48h) is enforced accurately when fetching the live JSON from every discovered ATS board.
DISCOVERY_QUERIES: List[str] = [
    "site:boards.greenhouse.io Bengaluru Software Engineer",
    "site:boards.greenhouse.io Pune Software Engineer",
    "site:job-boards.greenhouse.io India AI Engineer",
    "site:jobs.lever.co India Software Engineer",
    "site:jobs.lever.co Bengaluru Backend Engineer",
    "site:jobs.ashbyhq.com India AI Engineer",
    "site:jobs.ashbyhq.com Remote Software Engineer",
    "site:apply.workable.com India Software Engineer",
    "site:jobs.smartrecruiters.com India Software Engineer",
    "site:myworkdayjobs.com Pune Software Engineer",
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


def discover_live_ats_companies(
    existing_keys: Set[Tuple[str, str]],
    max_age_hours: int = 48,
    max_results_per_query: int = 10,
    max_discovered_boards: int = 60,
) -> List[Dict[str, str]]:
    """
    Search across ALL public Greenhouse, Lever, Ashby, Workable, SmartRecruiters, and Workday
    boards on the web using Serper.dev Google Search API (free-tier compatible: num=10, 1 credit/query).

    Returns newly discovered company entries [{name, ats, slug}] not already in companies.yaml.
    """
    _ = max_age_hours  # Exact recency is enforced against each board's live ATS JSON timestamps
    api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not api_key:
        logger.info("SERPER_API_KEY not set; skipping web-wide ATS board discovery.")
        return []

    seen: Set[Tuple[str, str]] = set(existing_keys)
    discovered: List[Dict[str, str]] = []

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
                json={"q": query, "num": min(10, max_results_per_query)},
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            logger.warning("Serper ATS discovery query failed (%s): %s", query, exc)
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
