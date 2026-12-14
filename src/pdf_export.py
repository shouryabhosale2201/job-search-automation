from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

MACOS_SOFFICE_PATH = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")


def find_soffice_binary() -> Optional[str]:
    """Locate LibreOffice headless binary if installed on this machine."""
    for candidate in ("soffice", "libreoffice"):
        found = shutil.which(candidate)
        if found:
            return found
    if MACOS_SOFFICE_PATH.exists():
        return str(MACOS_SOFFICE_PATH)
    return None


def get_pdf_page_count(pdf_path: Path) -> Optional[int]:
    """Return exact PDF page count via pdfinfo (poppler-utils) or pure-Python PDF parser fallback."""
    if not pdf_path.exists():
        return None

    pdfinfo_bin = shutil.which("pdfinfo")
    if pdfinfo_bin:
        try:
            proc = subprocess.run(
                [pdfinfo_bin, str(pdf_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            match = re.search(r"^Pages:\s*(\d+)", proc.stdout, flags=re.MULTILINE)
            if match:
                return int(match.group(1))
        except (subprocess.SubprocessError, ValueError) as exc:
            logger.warning("pdfinfo failed for %s (%s); falling back to regex page count.", pdf_path.name, exc)

    # Pure-Python fallback: count /Type /Page objects (excluding /Type /Pages)
    try:
        raw = pdf_path.read_bytes()
        matches = re.findall(rb"/Type\s*/Page(?!s)\b", raw)
        if matches:
            return len(matches)
    except OSError as exc:
        logger.warning("Failed reading PDF bytes for %s: %s", pdf_path, exc)
    return None


def convert_docx_to_pdf(docx_path: Path, timeout_seconds: int = 60) -> Tuple[Optional[Path], Optional[int]]:
    """
    Convert a .docx resume to .pdf using LibreOffice headless and verify its page count.

    Returns:
        (pdf_path, page_count) if LibreOffice is installed and succeeds,
        otherwise (None, None) so local runs without LibreOffice skip gracefully.
    """
    soffice = find_soffice_binary()
    if not soffice:
        logger.info("LibreOffice (soffice) not installed; skipping PDF conversion for %s.", docx_path.name)
        return None, None

    out_dir = docx_path.parent
    expected_pdf = out_dir / f"{docx_path.stem}.pdf"

    with tempfile.TemporaryDirectory(prefix="lo_profile_") as tmp_profile:
        profile_uri = Path(tmp_profile).as_uri()
        cmd = [
            soffice,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(docx_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            if proc.returncode != 0 or not expected_pdf.exists():
                logger.warning(
                    "LibreOffice PDF export failed for %s (rc=%s): %s",
                    docx_path.name,
                    proc.returncode,
                    (proc.stderr or proc.stdout).strip()[:300],
                )
                return None, None
        except subprocess.SubprocessError as exc:
            logger.warning("LibreOffice conversion error for %s: %s", docx_path.name, exc)
            return None, None

    pages = get_pdf_page_count(expected_pdf)
    logger.info("Exported %s (verified pages=%s)", expected_pdf.name, pages)
    return expected_pdf, pages
