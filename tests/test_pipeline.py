from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.oxml.ns import qn

from src.discover_ats import extract_ats_slug_from_url
from src.fetch_jobs import (
    _extract_jobposting_jsonld,
    _parse_workday_posted_on,
    filter_and_rank_jobs,
    load_companies_config,
    matches_experience,
    matches_location,
    matches_role,
)
from src.main import _build_offline_sample_jobs, run_pipeline
from src.models import JobPosting
from src.pdf_export import get_pdf_page_count
from src.render_docx import (
    A4_HEIGHT_IN,
    A4_WIDTH_IN,
    BODY_FONT_PT,
    COLOR_BORDER_HEX,
    COLOR_LINK_HEX,
    FONT_NAME,
    MARGIN_BOTTOM_IN,
    MARGIN_LEFT_IN,
    MARGIN_RIGHT_IN,
    MARGIN_TOP_IN,
    MAX_PAGE_FILL_RATIO,
    NAME_FONT_PT,
    RIGHT_TAB_STOP_IN,
    SECTION_HEADER_PT,
    render_and_export_for_job,
    select_optimal_spacing,
)
from src.semantic_ranker import compute_tfidf_similarities
from src.tailor import load_candidate_profile, tailor_and_verify_resume, tailor_resume_for_job
from src.verify import audit_tailored_resume

ROOT = Path(__file__).resolve().parent.parent


def test_companies_yaml_seeded_across_all_ats() -> None:
    companies, core_stack, filters = load_companies_config(ROOT / "config" / "companies.yaml")
    assert len(companies) >= 85
    ats_types = {c["ats"] for c in companies}
    assert ats_types == {"greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable"}
    assert "MCP" in core_stack and "AI Agents" in core_stack
    assert filters.get("max_age_hours") == 48


def test_job_filters_and_deduplication() -> None:
    assert matches_role("Software Engineer")
    assert matches_role("Backend Software Engineer")
    assert matches_role("Full-Stack Engineer")
    assert matches_role("Applied AI Engineer")
    assert not matches_role("Account Executive")
    assert not matches_role("iOS Mobile Engineer")

    assert matches_location("Bengaluru, India")
    assert matches_location("Pune, India")
    assert matches_location("Remote (Global)")
    assert matches_location("Remote - India")
    assert matches_location("Anywhere")
    assert matches_location("Worldwide")
    assert not matches_location("Remote, APAC", "SecOps Engineer (New Zealand/Australia/Japan)")
    assert not matches_location("Remote - United States")
    assert not matches_location("Remote - US")
    assert not matches_location("Remote, Israel")
    assert not matches_location("Remote (UK)")
    assert not matches_location("San Francisco, CA")

    assert matches_experience("Software Engineer", "Looking for 1-3 years of experience in Node.js.")
    assert not matches_experience("Staff Software Engineer", "2+ years of experience.")
    assert not matches_experience("Engineering Manager", "Manage backend teams.")
    assert not matches_experience("Software Engineer", "Requires 6+ years of professional experience.")

    sample_jobs = _build_offline_sample_jobs()
    selected = filter_and_rank_jobs(sample_jobs, seen_ids={}, max_age_hours=48, max_jobs=5)
    ids = [j.job_id for j in selected]
    # Excluded: Staff (demo-staff-excluded-004) and >48h stale (demo-stale-005)
    assert len(selected) == 3
    assert "greenhouse:databricks:demo-staff-excluded-004" not in ids
    assert "lever:hevodata:demo-stale-005" not in ids

    # Deduplication skips already-seen job IDs
    deduped = filter_and_rank_jobs(sample_jobs, seen_ids={ids[0]: {"title": "seen"}}, max_age_hours=48, max_jobs=5)
    assert ids[0] not in [j.job_id for j in deduped]
    assert len(deduped) == 2


def _resolve_bank_path() -> Path:
    real_bank = ROOT / "data" / "experience_bank.md"
    return real_bank if real_bank.exists() else (ROOT / "data" / "experience_bank.example.md")


def test_auto_tighten_spacing_on_verbose_resume() -> None:
    profile = load_candidate_profile(_resolve_bank_path())
    job = _build_offline_sample_jobs()[0]
    tailored = tailor_resume_for_job(profile, job, provider="mock")

    # Artificially inflate current role bullets to push height slightly past 97%
    verbose_current = [(b + " " + b[:110]) for b in tailored.experience.current_role_bullets]
    verbose_tailored = tailored.model_copy(
        update={
            "experience": tailored.experience.model_copy(
                update={"current_role_bullets": verbose_current}
            )
        }
    )
    spacing, fill_ratio = select_optimal_spacing(profile, verbose_tailored)
    assert spacing.scale < 1.0
    assert fill_ratio <= MAX_PAGE_FILL_RATIO


def test_end_to_end_mock_pipeline_and_docx_formatting(tmp_path: Path) -> None:
    # Copy config/data/state into an isolated temp root so repo state stays clean
    for sub in ("config", "data", "state"):
        target = tmp_path / sub
        target.mkdir(parents=True, exist_ok=True)
        for src_file in (ROOT / sub).iterdir():
            if src_file.is_file():
                target.joinpath(src_file.name).write_bytes(src_file.read_bytes())

    profile = load_candidate_profile(_resolve_bank_path())
    results = run_pipeline(
        root_dir=tmp_path,
        max_jobs=2,
        provider="mock",
        run_date="2026-12-13",
        use_fixtures=True,
        update_state=True,
    )
    assert len(results) == 2

    digest_file = tmp_path / "output" / "2026-12-13" / "digest.md"
    assert digest_file.exists()
    digest_text = digest_file.read_text(encoding="utf-8")
    assert "| Role | Company | Location | Direct Apply Link | Tailored Fit Note | Omitted Gaps | Resume Filename |" in digest_text

    expected_prefix = f"{profile.name.lower().replace(' ', '-')}-cv-"
    for item in results:
        docx_path = Path(item.docx_path)
        assert docx_path.exists()
        assert docx_path.name.startswith(expected_prefix)
        assert item.estimated_fill_ratio <= MAX_PAGE_FILL_RATIO

        doc = Document(str(docx_path))
        sec = doc.sections[0]

        # 1. Exact A4 dimensions and margins
        assert abs(sec.page_width.inches - A4_WIDTH_IN) < 0.02
        assert abs(sec.page_height.inches - A4_HEIGHT_IN) < 0.02
        assert abs(sec.top_margin.inches - MARGIN_TOP_IN) < 0.01
        assert abs(sec.bottom_margin.inches - MARGIN_BOTTOM_IN) < 0.01
        assert abs(sec.left_margin.inches - MARGIN_LEFT_IN) < 0.01
        assert abs(sec.right_margin.inches - MARGIN_RIGHT_IN) < 0.01

        # 2. Name paragraph: 13.5pt bold Georgia
        p_name = doc.paragraphs[0]
        assert p_name.runs[0].font.name == FONT_NAME
        assert abs(p_name.runs[0].font.size.pt - NAME_FONT_PT) < 0.05
        assert p_name.runs[0].bold is True

        # 3. ATS-safe 2 separate contact paragraphs, zero soft line breaks, clickable #072666 hyperlinks
        p_c1 = doc.paragraphs[1]
        p_c2 = doc.paragraphs[2]
        assert p_c1._p.findall(f".//{qn('w:br')}") == []
        assert p_c2._p.findall(f".//{qn('w:br')}") == []
        c1_links = p_c1._p.findall(f".//{qn('w:hyperlink')}")
        c2_links = p_c2._p.findall(f".//{qn('w:hyperlink')}")
        assert len(c1_links) >= 1  # mailto email link
        assert len(c2_links) >= 2  # linkedin + github (+ portfolio)
        for hl in c1_links + c2_links:
            color_el = hl.find(f".//{qn('w:color')}")
            assert color_el is not None
            assert color_el.get(qn("w:val")).upper() == COLOR_LINK_HEX

        # 4. Section headers: 9.0pt bold uppercase with #1F2937 bottom border
        header_paras = [
            p for p in doc.paragraphs
            if p.text.strip() in {"SUMMARY", "EDUCATION", "EXPERIENCE", "SKILLS", "PROJECTS", "ACHIEVEMENTS"}
        ]
        assert len(header_paras) == 6
        for hp in header_paras:
            assert abs(hp.runs[0].font.size.pt - SECTION_HEADER_PT) < 0.05
            assert hp.runs[0].bold is True
            bdr = hp._p.find(f".//{qn('w:pBdr')}/{qn('w:bottom')}")
            assert bdr is not None
            assert bdr.get(qn("w:color")).upper() == COLOR_BORDER_HEX

        # 5. Right-aligned tab stops at 7.47" for dates and GPA
        tab_stops_found = [
            ts.position.inches
            for p in doc.paragraphs
            for ts in p.paragraph_format.tab_stops
        ]
        assert len(tab_stops_found) >= 5  # 2 edu dates + 1 GPA + 2 role dates
        for pos in tab_stops_found:
            assert abs(pos - RIGHT_TAB_STOP_IN) < 0.02

        # 6. Body & bullets use Georgia 8.68pt (OOXML quantizes w:sz to half-points -> 17 half-pts = 8.5pt)
        bullet_paras = [p for p in doc.paragraphs if p.text.startswith("• ")]
        expected_bullets = 5 + 4 + sum(len(p.bullets) for p in item.tailored.projects) + 2
        assert len(bullet_paras) == expected_bullets
        for bp in bullet_paras:
            assert bp.runs[1].font.name == FONT_NAME
            assert abs(bp.runs[1].font.size.pt - BODY_FONT_PT) <= 0.25

        # 7. Verified profile facts from experience bank appear verbatim in rendered DOCX
        full_text = "\n".join(p.text for p in doc.paragraphs)
        for expected in (
            profile.name,
            profile.email,
            profile.phone,
            profile.education[0].institution,
            profile.roles["current_role"].company,
            next(iter(profile.projects.values())).name,
        ):
            assert expected in full_text


def test_zero_fabrication_audit_gate_and_retry() -> None:
    profile = load_candidate_profile(_resolve_bank_path())
    job = _build_offline_sample_jobs()[0]
    clean = tailor_resume_for_job(profile, job, provider="mock")

    # 1. Clean grounded resume passes with zero violations
    clean_report = audit_tailored_resume(clean, profile, target_company=job.company)
    assert clean_report.passed is True
    assert clean_report.violations == []

    # 2. Fabricated tool + fabricated percentage + fabricated scale metric are caught deterministically
    hallucinated_bullets = list(clean.experience.current_role_bullets)
    hallucinated_bullets[0] = (
        "Built Kafka event streaming in Rust serving 250,000 concurrent users and cutting latency by 47%."
    )
    bad = clean.model_copy(
        update={
            "experience": clean.experience.model_copy(
                update={"current_role_bullets": hallucinated_bullets}
            )
        }
    )
    bad_report = audit_tailored_resume(bad, profile, target_company=job.company)
    assert bad_report.passed is False
    assert "Rust" in bad_report.unverified_tools
    assert "Kafka" in bad_report.unverified_tools
    assert "47%" in bad_report.unverified_metrics
    assert "250000" in bad_report.unverified_metrics

    # 3. tailor_and_verify_resume retries once with violation feedback and succeeds on retry
    calls = []

    def fake_tailor(profile, job, provider=None, model_name=None, audit_feedback=None):
        calls.append(audit_feedback)
        return bad if len(calls) == 1 else clean

    with patch("src.tailor.tailor_resume_for_job", side_effect=fake_tailor):
        final_res, final_report = tailor_and_verify_resume(
            profile, job, provider="gemini", max_audit_retries=1
        )
    assert len(calls) == 2
    assert calls[0] is None
    assert calls[1] and any("Rust" in v for v in calls[1])
    assert final_report.passed is True
    assert final_report.retries_used == 1
    assert final_res == clean


def test_pdf_export_auto_tighten_loop_and_page_parser(tmp_path: Path) -> None:
    # 1. Pure-Python PDF page count fallback handles minimal PDF structures cleanly
    fake_pdf = tmp_path / "sample.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Pages /Count 2 >> endobj\n2 0 obj << /Type /Page >> endobj\n3 0 obj << /Type /Page >> endobj\n")
    with patch("src.pdf_export.shutil.which", return_value=None):
        assert get_pdf_page_count(fake_pdf) == 2

    # 2. render_and_export_for_job automatically tightens spacing if LibreOffice reports >1 page
    profile = load_candidate_profile(_resolve_bank_path())
    job = _build_offline_sample_jobs()[0]
    tailored = tailor_resume_for_job(profile, job, provider="mock")

    call_count = {"n": 0}

    def fake_convert(docx_path: Path):
        call_count["n"] += 1
        out_pdf = docx_path.with_suffix(".pdf")
        out_pdf.write_bytes(b"%PDF-1.4\n<< /Type /Page >>\n")
        return out_pdf, (2 if call_count["n"] == 1 else 1)

    with patch("src.render_docx.convert_docx_to_pdf", side_effect=fake_convert):
        docx_path, _fill, applied_scale, pdf_path, pdf_pages = render_and_export_for_job(
            profile=profile,
            job=job,
            tailored=tailored,
            output_dir=tmp_path,
            export_pdf=True,
        )

    assert call_count["n"] == 2
    assert docx_path.exists()
    assert pdf_path is not None and pdf_path.exists()
    assert pdf_pages == 1
    assert applied_scale < 1.0


def test_hybrid_semantic_ranking() -> None:
    profile = load_candidate_profile(_resolve_bank_path())
    relevant_jd = (
        "Build autonomous LLM agents using ReAct loops, Model Context Protocol (MCP) tool servers, "
        "Langfuse evaluation suites, vector-store memory, Node.js data pipelines, and GitLab CI/CD on AWS S3."
    )
    unrelated_jd = (
        "Maintain legacy COBOL payroll batch schedules, mainframe JCL scripts, and SAP ERP accounting ledgers."
    )
    sims = compute_tfidf_similarities(profile.raw_bank_markdown, [relevant_jd, unrelated_jd])
    assert len(sims) == 2
    assert sims[0] > sims[1]
    assert sims[0] > 0.10

    sample_jobs = _build_offline_sample_jobs()
    ranked = filter_and_rank_jobs(
        jobs=sample_jobs,
        seen_ids={},
        max_age_hours=48,
        max_jobs=3,
        profile_text=profile.raw_bank_markdown,
        allow_semantic_api=False,
    )
    assert len(ranked) == 3
    assert all(j.semantic_method == "tfidf" for j in ranked)
    assert all(j.semantic_score > 0.0 for j in ranked)


def test_web_wide_ats_url_extraction() -> None:
    assert extract_ats_slug_from_url("https://boards.greenhouse.io/razorpay/jobs/12345") == ("greenhouse", "razorpay")
    assert extract_ats_slug_from_url("https://job-boards.greenhouse.io/databricks/jobs/999") == ("greenhouse", "databricks")
    assert extract_ats_slug_from_url("https://jobs.lever.co/meesho/abc-123") == ("lever", "meesho")
    assert extract_ats_slug_from_url("https://jobs.ashbyhq.com/sarvam/def-456") == ("ashby", "sarvam")
    assert extract_ats_slug_from_url("https://apply.workable.com/crewai/j/ABC123/") == ("workable", "crewai")
    assert extract_ats_slug_from_url("https://jobs.smartrecruiters.com/Wise/744000123456") == ("smartrecruiters", "Wise")
    assert extract_ats_slug_from_url("https://cisco.wd5.myworkdayjobs.com/en-US/Cisco_Careers/job/Bangalore/SWE_123") == (
        "workday",
        "cisco|wd5|Cisco_Careers",
    )
    assert extract_ats_slug_from_url("https://boards.greenhouse.io/embed/job_app?token=1") == ("", "")

    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    assert (now - _parse_workday_posted_on("Posted Today", now_utc=now)).total_seconds() <= 3 * 3600
    assert (now - _parse_workday_posted_on("Posted Yesterday", now_utc=now)).days == 1
    assert (now - _parse_workday_posted_on("Posted 3 Days Ago", now_utc=now)).days == 3
    assert (now - _parse_workday_posted_on("Posted 30+ Days Ago", now_utc=now)).days >= 31


def test_extract_jobposting_jsonld() -> None:
    sample_html = (
        '<html><head>'
        '<script type="application/ld+json">{"@type": "BreadcrumbList"}</script>'
        '<script type="application/ld+json">'
        '{"@type": "JobPosting", "title": "Software Engineer", '
        '"hiringOrganization": {"name": "Nokia"}, '
        '"datePosted": "2026-12-17T00:00:00.000Z", '
        '"description": "<p>Build Python and Node.js APIs.</p>"}'
        '</script></head><body></body></html>'
    )
    parsed = _extract_jobposting_jsonld(sample_html)
    assert parsed is not None
    assert parsed["title"] == "Software Engineer"
    assert parsed["hiringOrganization"]["name"] == "Nokia"
