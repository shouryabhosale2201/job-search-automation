from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from src.models import CandidateProfile, JobPosting, TailoredResume
from src.pdf_export import convert_docx_to_pdf

logger = logging.getLogger(__name__)

# Exact A4 page and typography specification
A4_WIDTH_IN = 8.27
A4_HEIGHT_IN = 11.69
MARGIN_TOP_IN = 0.28
MARGIN_BOTTOM_IN = 0.26
MARGIN_LEFT_IN = 0.40
MARGIN_RIGHT_IN = 0.40
RIGHT_TAB_STOP_IN = 7.47  # 8.27 - 0.40 - 0.40

PRINTABLE_WIDTH_PT = RIGHT_TAB_STOP_IN * 72.0  # 537.84 pt
PRINTABLE_HEIGHT_PT = (A4_HEIGHT_IN - MARGIN_TOP_IN - MARGIN_BOTTOM_IN) * 72.0  # 802.8 pt
MAX_PAGE_FILL_RATIO = 0.97

FONT_NAME = "Georgia"
NAME_FONT_PT = 14.5
SECTION_HEADER_PT = 10.0
BODY_FONT_PT = 9.68

COLOR_TEXT = RGBColor(0x11, 0x18, 0x27)
COLOR_MUTED = RGBColor(0x37, 0x41, 0x51)
COLOR_BORDER_HEX = "1F2937"
COLOR_LINK_HEX = "072666"

# Calibrated Georgia single-line leading & glyph width (at 9.68pt / 9.5pt OOXML)
GEORGIA_LEADING_FACTOR = 1.14
AVG_CHAR_WIDTH_REGULAR_PT = 4.45
BULLET_INDENT_IN = 0.16


@dataclass
class SpacingConfig:
    """Scalable vertical rhythm parameters adjusted automatically to enforce 1-page fit."""

    scale: float = 1.0
    line_spacing: float = 1.08
    name_after_pt: float = 1.2
    contact_after_pt: float = 0.8
    contact_bottom_after_pt: float = 2.8
    section_before_pt: float = 5.5
    section_after_pt: float = 2.5
    summary_after_pt: float = 1.8
    edu_entry_before_pt: float = 1.8
    edu_line_after_pt: float = 0.6
    skill_after_pt: float = 0.9
    entry_header_before_pt: float = 2.8
    entry_header_after_pt: float = 0.8
    subtitle_after_pt: float = 0.8
    bullet_after_pt: float = 0.9

    @classmethod
    def for_scale(cls, scale: float) -> "SpacingConfig":
        s = max(0.50, min(1.0, scale))
        return cls(
            scale=round(s, 2),
            line_spacing=round(0.98 + 0.10 * s, 3),
            name_after_pt=round(1.2 * s, 2),
            contact_after_pt=round(0.8 * s, 2),
            contact_bottom_after_pt=round(2.8 * s, 2),
            section_before_pt=round(max(3.0, 5.5 * s), 2),
            section_after_pt=round(max(1.3, 2.5 * s), 2),
            summary_after_pt=round(1.8 * s, 2),
            edu_entry_before_pt=round(max(0.8, 1.8 * s), 2),
            edu_line_after_pt=round(max(0.3, 0.6 * s), 2),
            skill_after_pt=round(max(0.3, 0.9 * s), 2),
            entry_header_before_pt=round(max(1.4, 2.8 * s), 2),
            entry_header_after_pt=round(max(0.3, 0.8 * s), 2),
            subtitle_after_pt=round(max(0.3, 0.8 * s), 2),
            bullet_after_pt=round(max(0.3, 0.9 * s), 2),
        )


def slugify(text: str, max_len: int = 36) -> str:
    """Create a clean lowercase hyphenated filename slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    return (cleaned[:max_len].rstrip("-")) or "role"


def build_resume_filename(company: str, role: str, candidate_name: str = "Shourya Bhosale") -> str:
    """Format filename: <candidate-slug>-cv-<company>-<role>.docx."""
    name_slug = slugify(candidate_name, 32)
    return f"{name_slug}-cv-{slugify(company, 28)}-{slugify(role, 40)}.docx"


def _set_run_font(
    run,
    size_pt: float = BODY_FONT_PT,
    bold: bool = False,
    italic: bool = False,
    color: RGBColor = COLOR_TEXT,
) -> None:
    """Apply Georgia across all OOXML font families so rendering is consistent everywhere."""
    run.font.name = FONT_NAME
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.italic = italic
    run.font.color.rgb = color

    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    rFonts.set(qn("w:ascii"), FONT_NAME)
    rFonts.set(qn("w:hAnsi"), FONT_NAME)
    rFonts.set(qn("w:cs"), FONT_NAME)
    rFonts.set(qn("w:eastAsia"), FONT_NAME)


def _add_hyperlink(
    paragraph,
    url: str,
    text: str,
    size_pt: float = BODY_FONT_PT,
    underline: bool = False,
) -> None:
    """Add an ATS-safe clickable OOXML hyperlink styled in Georgia #072666."""
    part = paragraph.part
    r_id = part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)

    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)

    new_run = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")

    rFonts = OxmlElement("w:rFonts")
    rFonts.set(qn("w:ascii"), FONT_NAME)
    rFonts.set(qn("w:hAnsi"), FONT_NAME)
    rFonts.set(qn("w:cs"), FONT_NAME)
    rFonts.set(qn("w:eastAsia"), FONT_NAME)
    rPr.append(rFonts)

    color = OxmlElement("w:color")
    color.set(qn("w:val"), COLOR_LINK_HEX)
    rPr.append(color)

    sz_val = str(int(round(size_pt * 2)))
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), sz_val)
    rPr.append(sz)
    szCs = OxmlElement("w:szCs")
    szCs.set(qn("w:val"), sz_val)
    rPr.append(szCs)

    if underline:
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single")
        rPr.append(u)

    new_run.append(rPr)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    new_run.append(t)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def _add_bottom_border(paragraph, color_hex: str = COLOR_BORDER_HEX, size_eighths: str = "6") -> None:
    """Attach a crisp horizontal bottom border to a section header paragraph."""
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size_eighths)
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color_hex)
    pBdr.append(bottom)
    pPr.append(pBdr)


def _configure_paragraph(
    p,
    space_before_pt: float = 0.0,
    space_after_pt: float = 0.0,
    line_spacing: float = 1.08,
    alignment: Optional[int] = None,
    keep_with_next: bool = False,
) -> None:
    pf = p.paragraph_format
    pf.space_before = Pt(space_before_pt)
    pf.space_after = Pt(space_after_pt)
    pf.line_spacing = line_spacing
    pf.keep_with_next = keep_with_next
    if alignment is not None:
        p.alignment = alignment


def _estimate_wrapped_lines(text: str, usable_width_pt: float, char_width_pt: float) -> int:
    """Estimate line wrapping conservatively using word boundaries."""
    cleaned = text.strip()
    if not cleaned:
        return 1
    max_chars = max(20, int(usable_width_pt / char_width_pt))
    words = cleaned.split()
    lines = 1
    current_len = 0
    for word in words:
        wlen = len(word)
        if current_len == 0:
            current_len = wlen
        elif current_len + 1 + wlen <= max_chars:
            current_len += 1 + wlen
        else:
            lines += 1
            current_len = wlen
    return lines


def estimate_document_height_pt(
    profile: CandidateProfile,
    tailored: TailoredResume,
    spacing: SpacingConfig,
) -> float:
    """
    Deterministically estimate total rendered vertical height in points for A4 Georgia layout.
    Returns estimated height in pt (A4 printable height = 802.8 pt).
    """
    total_pt = 0.0
    ls = spacing.line_spacing
    body_line_pt = BODY_FONT_PT * GEORGIA_LEADING_FACTOR * ls
    header_line_pt = SECTION_HEADER_PT * GEORGIA_LEADING_FACTOR * ls
    name_line_pt = NAME_FONT_PT * GEORGIA_LEADING_FACTOR * ls
    bullet_width_pt = PRINTABLE_WIDTH_PT - (BULLET_INDENT_IN * 72.0)

    # 1. Name + 2 separate ATS-safe contact paragraphs
    total_pt += name_line_pt + spacing.name_after_pt
    total_pt += body_line_pt + spacing.contact_after_pt
    total_pt += body_line_pt + spacing.contact_bottom_after_pt

    def add_section_header() -> float:
        return spacing.section_before_pt + header_line_pt + spacing.section_after_pt + 2.0

    # 2. Summary
    total_pt += add_section_header()
    summary_lines = _estimate_wrapped_lines(tailored.summary, PRINTABLE_WIDTH_PT, AVG_CHAR_WIDTH_REGULAR_PT)
    total_pt += summary_lines * body_line_pt + spacing.summary_after_pt

    # 3. Education (all verified entries)
    total_pt += add_section_header()
    for idx, _edu in enumerate(profile.education):
        before = 0.0 if idx == 0 else spacing.edu_entry_before_pt
        total_pt += before + body_line_pt + spacing.edu_line_after_pt
        total_pt += body_line_pt + spacing.edu_line_after_pt

    # 4. Experience (current role + optional subtitle + 5 bullets; internship + 4 bullets)
    total_pt += add_section_header()
    role_pairs = [
        (profile.roles["current_role"], tailored.experience.current_role_bullets),
        (profile.roles["internship_role"], tailored.experience.internship_bullets),
    ]
    for idx, (role_meta, bullets) in enumerate(role_pairs):
        before = 0.0 if idx == 0 else spacing.entry_header_before_pt
        total_pt += before + body_line_pt + spacing.entry_header_after_pt
        if role_meta.subtitle:
            sub_lines = _estimate_wrapped_lines(role_meta.subtitle, PRINTABLE_WIDTH_PT, AVG_CHAR_WIDTH_REGULAR_PT)
            total_pt += sub_lines * body_line_pt + spacing.subtitle_after_pt
        for bullet in bullets:
            blines = _estimate_wrapped_lines(bullet, bullet_width_pt, AVG_CHAR_WIDTH_REGULAR_PT)
            total_pt += blines * body_line_pt + spacing.bullet_after_pt

    # 5. Skills (4 tight rows)
    total_pt += add_section_header()
    for row in tailored.skills:
        row_text = f"{row.category}: {row.items}"
        row_lines = _estimate_wrapped_lines(row_text, PRINTABLE_WIDTH_PT, AVG_CHAR_WIDTH_REGULAR_PT)
        total_pt += row_lines * body_line_pt + spacing.skill_after_pt

    # 6. Projects (2 selected projects)
    total_pt += add_section_header()
    for idx, proj in enumerate(tailored.projects):
        before = 0.0 if idx == 0 else spacing.entry_header_before_pt
        total_pt += before + body_line_pt + spacing.entry_header_after_pt
        for bullet in proj.bullets:
            blines = _estimate_wrapped_lines(bullet, bullet_width_pt, AVG_CHAR_WIDTH_REGULAR_PT)
            total_pt += blines * body_line_pt + spacing.bullet_after_pt

    # 7. Achievements (if present in experience bank)
    if profile.achievements:
        total_pt += add_section_header()
        for ach in profile.achievements:
            ach_text = f"{ach.label} {ach.text}".strip()
            alines = _estimate_wrapped_lines(ach_text, bullet_width_pt, AVG_CHAR_WIDTH_REGULAR_PT)
            total_pt += alines * body_line_pt + spacing.bullet_after_pt

    return round(total_pt, 2)


def select_optimal_spacing(
    profile: CandidateProfile,
    tailored: TailoredResume,
    max_fill_ratio: float = MAX_PAGE_FILL_RATIO,
) -> Tuple[SpacingConfig, float]:
    """
    Auto-tighten spacing progressively if estimated page height exceeds 97% of printable A4 height.
    Returns (SpacingConfig, estimated_fill_ratio).
    """
    candidate_scales = [1.0, 0.92, 0.85, 0.78, 0.72, 0.65, 0.58, 0.50]
    chosen_spacing = SpacingConfig.for_scale(1.0)
    chosen_ratio = 0.0

    for scale in candidate_scales:
        spacing = SpacingConfig.for_scale(scale)
        est_pt = estimate_document_height_pt(profile, tailored, spacing)
        ratio = round(est_pt / PRINTABLE_HEIGHT_PT, 4)
        chosen_spacing = spacing
        chosen_ratio = ratio
        if ratio <= max_fill_ratio:
            if scale < 1.0:
                logger.info(
                    "Auto-tightened spacing to scale=%.2f (estimated fill=%.1f%% of A4 page).",
                    scale,
                    ratio * 100,
                )
            return chosen_spacing, chosen_ratio

    logger.warning(
        "Resume still estimated at %.1f%% of A4 height after tightening to scale=%.2f.",
        chosen_ratio * 100,
        chosen_spacing.scale,
    )
    return chosen_spacing, chosen_ratio


def _add_section_header(doc: Document, title: str, spacing: SpacingConfig) -> None:
    p = doc.add_paragraph()
    _configure_paragraph(
        p,
        space_before_pt=spacing.section_before_pt,
        space_after_pt=spacing.section_after_pt,
        line_spacing=spacing.line_spacing,
        keep_with_next=True,
    )
    run = p.add_run(title.upper())
    _set_run_font(run, size_pt=SECTION_HEADER_PT, bold=True, color=COLOR_TEXT)
    _add_bottom_border(p, color_hex=COLOR_BORDER_HEX)


def _add_bullet_paragraph(
    doc: Document,
    text: str,
    spacing: SpacingConfig,
    bold_prefix: str = "",
    body_font_pt: float = BODY_FONT_PT,
) -> None:
    """Add a clean ATS-safe hanging-indent bullet paragraph in Georgia."""
    p = doc.add_paragraph()
    _configure_paragraph(
        p,
        space_before_pt=0.0,
        space_after_pt=spacing.bullet_after_pt,
        line_spacing=spacing.line_spacing,
    )
    p.paragraph_format.left_indent = Inches(BULLET_INDENT_IN)
    p.paragraph_format.first_line_indent = Inches(-0.11)

    r_dot = p.add_run("• ")
    _set_run_font(r_dot, size_pt=body_font_pt, bold=True, color=COLOR_TEXT)

    if bold_prefix:
        r_pre = p.add_run(f"{bold_prefix.strip()} ")
        _set_run_font(r_pre, size_pt=body_font_pt, bold=True, color=COLOR_TEXT)

    r_txt = p.add_run(text.strip())
    _set_run_font(r_txt, size_pt=body_font_pt, color=COLOR_TEXT)


def render_resume_docx(
    profile: CandidateProfile,
    tailored: TailoredResume,
    output_path: Path,
    scale_override: Optional[float] = None,
    body_font_override: Optional[float] = None,
) -> Tuple[Path, float, float]:
    """
    Render a deterministic, ATS-safe, single-page A4 .docx resume aligned with shourya-bhosale-cv.docx.

    Returns:
        (saved_path, estimated_fill_ratio, applied_spacing_scale)
    """
    if scale_override is not None:
        spacing = SpacingConfig.for_scale(scale_override)
        fill_ratio = round(estimate_document_height_pt(profile, tailored, spacing) / PRINTABLE_HEIGHT_PT, 4)
    else:
        spacing, fill_ratio = select_optimal_spacing(profile, tailored)

    body_pt = body_font_override if body_font_override is not None else BODY_FONT_PT

    doc = Document()

    # Exact A4 page geometry and margins
    section = doc.sections[0]
    section.page_width = Inches(A4_WIDTH_IN)
    section.page_height = Inches(A4_HEIGHT_IN)
    section.top_margin = Inches(MARGIN_TOP_IN)
    section.bottom_margin = Inches(MARGIN_BOTTOM_IN)
    section.left_margin = Inches(MARGIN_LEFT_IN)
    section.right_margin = Inches(MARGIN_RIGHT_IN)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = FONT_NAME
    normal_style.font.size = Pt(body_pt)
    normal_style.font.color.rgb = COLOR_TEXT

    # ------------------------------------------------------------------
    # 1. HEADER: Name (14.5pt bold centered) + 2 separate ATS-safe contact paragraphs
    # ------------------------------------------------------------------
    p_name = doc.add_paragraph()
    _configure_paragraph(
        p_name,
        space_before_pt=0.0,
        space_after_pt=spacing.name_after_pt,
        line_spacing=spacing.line_spacing,
        alignment=WD_ALIGN_PARAGRAPH.CENTER,
    )
    r_name = p_name.add_run(profile.name)
    _set_run_font(r_name, size_pt=NAME_FONT_PT, bold=True, color=COLOR_TEXT)

    # Contact Paragraph 1 (separate paragraph, never a soft line break)
    p_contact_1 = doc.add_paragraph()
    _configure_paragraph(
        p_contact_1,
        space_before_pt=0.0,
        space_after_pt=spacing.contact_after_pt,
        line_spacing=spacing.line_spacing,
        alignment=WD_ALIGN_PARAGRAPH.CENTER,
    )
    r_loc = p_contact_1.add_run(tailored.location_label)
    _set_run_font(r_loc, size_pt=body_pt, color=COLOR_TEXT)
    if profile.phone:
        r_pipe = p_contact_1.add_run(f"  |  {profile.phone}")
        _set_run_font(r_pipe, size_pt=body_pt, color=COLOR_TEXT)
    if profile.email:
        r_pipe2 = p_contact_1.add_run("  |  ")
        _set_run_font(r_pipe2, size_pt=body_pt, color=COLOR_MUTED)
        _add_hyperlink(p_contact_1, f"mailto:{profile.email}", profile.email, size_pt=body_pt)

    # Contact Paragraph 2 (separate paragraph with clickable #072666 links)
    p_contact_2 = doc.add_paragraph()
    _configure_paragraph(
        p_contact_2,
        space_before_pt=0.0,
        space_after_pt=spacing.contact_bottom_after_pt,
        line_spacing=spacing.line_spacing,
        alignment=WD_ALIGN_PARAGRAPH.CENTER,
    )
    links: List[Tuple[str, str]] = []
    if profile.linkedin_label and profile.linkedin_url:
        links.append((profile.linkedin_label, profile.linkedin_url))
    if profile.github_label and profile.github_url:
        links.append((profile.github_label, profile.github_url))
    if profile.portfolio_label and profile.portfolio_url:
        links.append((profile.portfolio_label, profile.portfolio_url))

    for idx, (label, url) in enumerate(links):
        if idx > 0:
            r_sep = p_contact_2.add_run("  |  ")
            _set_run_font(r_sep, size_pt=body_pt, color=COLOR_MUTED)
        _add_hyperlink(p_contact_2, url, label, size_pt=body_pt)

    # ------------------------------------------------------------------
    # 2. SUMMARY
    # ------------------------------------------------------------------
    _add_section_header(doc, "Summary", spacing)
    p_sum = doc.add_paragraph()
    _configure_paragraph(
        p_sum,
        space_before_pt=0.0,
        space_after_pt=spacing.summary_after_pt,
        line_spacing=spacing.line_spacing,
        alignment=WD_ALIGN_PARAGRAPH.JUSTIFY,
    )
    r_sum = p_sum.add_run(tailored.summary.strip())
    _set_run_font(r_sum, size_pt=body_pt, color=COLOR_TEXT)

    # ------------------------------------------------------------------
    # 3. EDUCATION (matches shourya-bhosale-cv.docx: IIT Bombay e-PGD + VIT Pune B.Tech)
    # ------------------------------------------------------------------
    _add_section_header(doc, "Education", spacing)
    for idx, edu in enumerate(profile.education):
        p_deg = doc.add_paragraph()
        _configure_paragraph(
            p_deg,
            space_before_pt=0.0 if idx == 0 else spacing.edu_entry_before_pt,
            space_after_pt=spacing.edu_line_after_pt,
            line_spacing=spacing.line_spacing,
            keep_with_next=True,
        )
        p_deg.paragraph_format.tab_stops.add_tab_stop(Inches(RIGHT_TAB_STOP_IN), WD_TAB_ALIGNMENT.RIGHT)

        r_db = p_deg.add_run(edu.degree_bold)
        _set_run_font(r_db, size_pt=body_pt, bold=True, color=COLOR_TEXT)
        if edu.degree_rest:
            r_dr = p_deg.add_run(edu.degree_rest)
            _set_run_font(r_dr, size_pt=body_pt, color=COLOR_TEXT)
        if edu.dates:
            r_dt = p_deg.add_run(f"\t{edu.dates}")
            _set_run_font(r_dt, size_pt=body_pt, color=COLOR_TEXT)

        p_inst = doc.add_paragraph()
        _configure_paragraph(
            p_inst,
            space_before_pt=0.0,
            space_after_pt=spacing.edu_line_after_pt,
            line_spacing=spacing.line_spacing,
        )
        r_inst = p_inst.add_run(edu.institution)
        _set_run_font(r_inst, size_pt=body_pt, color=COLOR_MUTED)
        if edu.gpa:
            p_inst.paragraph_format.tab_stops.add_tab_stop(Inches(RIGHT_TAB_STOP_IN), WD_TAB_ALIGNMENT.RIGHT)
            r_gpa = p_inst.add_run(f"\t{edu.gpa}")
            _set_run_font(r_gpa, size_pt=body_pt, color=COLOR_TEXT)

    # ------------------------------------------------------------------
    # 4. EXPERIENCE (Current Role: 5 bullets; Internship: 4 bullets)
    # ------------------------------------------------------------------
    _add_section_header(doc, "Experience", spacing)
    role_pairs = [
        (profile.roles["current_role"], tailored.experience.current_role_bullets),
        (profile.roles["internship_role"], tailored.experience.internship_bullets),
    ]
    for idx, (role_meta, bullets) in enumerate(role_pairs):
        p_role = doc.add_paragraph()
        _configure_paragraph(
            p_role,
            space_before_pt=0.0 if idx == 0 else spacing.entry_header_before_pt,
            space_after_pt=spacing.entry_header_after_pt,
            line_spacing=spacing.line_spacing,
            keep_with_next=True,
        )
        p_role.paragraph_format.tab_stops.add_tab_stop(Inches(RIGHT_TAB_STOP_IN), WD_TAB_ALIGNMENT.RIGHT)

        r_title = p_role.add_run(role_meta.title)
        _set_run_font(r_title, size_pt=body_pt, bold=True, color=COLOR_TEXT)
        r_comp = p_role.add_run(f", {role_meta.company}")
        _set_run_font(r_comp, size_pt=body_pt, color=COLOR_TEXT)
        r_dates = p_role.add_run(f"\t{role_meta.dates}")
        _set_run_font(r_dates, size_pt=body_pt, color=COLOR_TEXT)

        if role_meta.subtitle:
            p_sub = doc.add_paragraph()
            _configure_paragraph(
                p_sub,
                space_before_pt=0.0,
                space_after_pt=spacing.subtitle_after_pt,
                line_spacing=spacing.line_spacing,
                keep_with_next=True,
            )
            r_sub = p_sub.add_run(role_meta.subtitle)
            _set_run_font(r_sub, size_pt=body_pt, italic=True, color=COLOR_MUTED)

        for bullet in bullets:
            _add_bullet_paragraph(doc, bullet, spacing, body_font_pt=body_pt)

    # ------------------------------------------------------------------
    # 5. SKILLS (4 tight category rows ordered by JD relevance)
    # ------------------------------------------------------------------
    _add_section_header(doc, "Skills", spacing)
    for row in tailored.skills:
        p_sk = doc.add_paragraph()
        _configure_paragraph(
            p_sk,
            space_before_pt=0.0,
            space_after_pt=spacing.skill_after_pt,
            line_spacing=spacing.line_spacing,
        )
        r_cat = p_sk.add_run(f"{row.category}: ")
        _set_run_font(r_cat, size_pt=body_pt, bold=True, color=COLOR_TEXT)
        r_items = p_sk.add_run(row.items.strip())
        _set_run_font(r_items, size_pt=body_pt, color=COLOR_TEXT)

    # ------------------------------------------------------------------
    # 6. PROJECTS (2 selected verified projects)
    # ------------------------------------------------------------------
    _add_section_header(doc, "Projects", spacing)
    for idx, proj in enumerate(tailored.projects):
        proj_meta = profile.projects.get(proj.project_id)
        link_label = proj_meta.link_label if proj_meta else ""
        link_url = proj_meta.link_url if proj_meta else ""
        dates = proj_meta.dates if proj_meta else ""

        p_proj = doc.add_paragraph()
        _configure_paragraph(
            p_proj,
            space_before_pt=0.0 if idx == 0 else spacing.entry_header_before_pt,
            space_after_pt=spacing.entry_header_after_pt,
            line_spacing=spacing.line_spacing,
            keep_with_next=True,
        )
        if dates:
            p_proj.paragraph_format.tab_stops.add_tab_stop(Inches(RIGHT_TAB_STOP_IN), WD_TAB_ALIGNMENT.RIGHT)

        header_text = f"{proj.name} | {proj.tech_stack}" if proj.tech_stack else proj.name
        r_p = p_proj.add_run(header_text)
        _set_run_font(r_p, size_pt=body_pt, bold=True, color=COLOR_TEXT)

        if link_label and link_url:
            r_sep = p_proj.add_run("  |  ")
            _set_run_font(r_sep, size_pt=body_pt, color=COLOR_MUTED)
            _add_hyperlink(p_proj, link_url, link_label, size_pt=body_pt)

        if dates:
            r_dt = p_proj.add_run(f"\t{dates}")
            _set_run_font(r_dt, size_pt=body_pt, color=COLOR_TEXT)

        for bullet in proj.bullets:
            _add_bullet_paragraph(doc, bullet, spacing, body_font_pt=body_pt)

    # ------------------------------------------------------------------
    # 7. ACHIEVEMENTS (Verified publications & leadership from experience_bank.md)
    # ------------------------------------------------------------------
    if profile.achievements:
        _add_section_header(doc, "Achievements", spacing)
        for ach in profile.achievements:
            _add_bullet_paragraph(doc, ach.text, spacing, bold_prefix=ach.label, body_font_pt=body_pt)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    logger.info(
        "Rendered %s (fill=%.1f%%, spacing_scale=%.2f, body_pt=%.2f)",
        output_path.name,
        fill_ratio * 100,
        spacing.scale,
        body_pt,
    )
    return output_path, fill_ratio, spacing.scale


def render_for_job(
    profile: CandidateProfile,
    job: JobPosting,
    tailored: TailoredResume,
    output_dir: Path,
) -> Tuple[Path, float, float]:
    """Convenience wrapper naming the file <candidate>-cv-<company>-<role>.docx (collision-safe)."""
    base_name = build_resume_filename(job.company, job.title, candidate_name=profile.name)
    target = output_dir / base_name
    if target.exists():
        stem = target.stem
        loc_slug = slugify(job.location, 16)
        candidate = output_dir / f"{stem}-{loc_slug}.docx"
        counter = 2
        while candidate.exists():
            candidate = output_dir / f"{stem}-{loc_slug}-{counter}.docx"
            counter += 1
        target = candidate
    return render_resume_docx(profile, tailored, target)


def render_and_export_for_job(
    profile: CandidateProfile,
    job: JobPosting,
    tailored: TailoredResume,
    output_dir: Path,
    export_pdf: bool = True,
) -> Tuple[Path, float, float, Optional[Path], Optional[int]]:
    """
    Render .docx and (when LibreOffice is available) export a pixel-verified 1-page .pdf.
    If the rendered PDF spills onto >1 page, progressively tightens spacing (and gently nudges
    body font -0.5pt as last resort) and re-exports until verified == 1 page.
    """
    docx_path, fill_ratio, spacing_scale = render_for_job(profile, job, tailored, output_dir)
    if not export_pdf:
        return docx_path, fill_ratio, spacing_scale, None, None

    pdf_path, pages = convert_docx_to_pdf(docx_path)
    if pdf_path is None or pages is None or pages <= 1:
        return docx_path, fill_ratio, spacing_scale, pdf_path, pages

    # Real PDF overflowed >1 page: tighten deterministically until verified 1 page
    tighten_steps: List[Tuple[float, Optional[float]]] = [
        (min(spacing_scale, 0.80), None),
        (0.65, None),
        (0.50, None),
        (0.65, BODY_FONT_PT - 0.5),
        (0.50, BODY_FONT_PT - 0.5),
        (0.50, BODY_FONT_PT - 1.0),
    ]
    for next_scale, next_body_pt in tighten_steps:
        logger.warning(
            "PDF for %s rendered %d pages; re-rendering tighter (scale=%.2f, body_pt=%s).",
            docx_path.name,
            pages,
            next_scale,
            next_body_pt or BODY_FONT_PT,
        )
        docx_path, fill_ratio, spacing_scale = render_resume_docx(
            profile=profile,
            tailored=tailored,
            output_path=docx_path,
            scale_override=next_scale,
            body_font_override=next_body_pt,
        )
        pdf_path, pages = convert_docx_to_pdf(docx_path)
        if pages is not None and pages <= 1:
            logger.info("Verified 1-page PDF for %s after tightening (scale=%.2f).", docx_path.name, spacing_scale)
            break

    return docx_path, fill_ratio, spacing_scale, pdf_path, pages
