from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import List

import requests

from src.models import ProcessedJobResult

logger = logging.getLogger(__name__)
TIMEOUT = 20
TELEGRAM_CAPTION_LIMIT = 1000


def _format_plain_digest(results: List[ProcessedJobResult], run_date: str) -> str:
    if not results:
        return f"job-tailor-bot ({run_date}): No new matching 0-3 YOE roles found in this window."

    lines = [f"job-tailor-bot Daily Digest ({run_date}) — {len(results)} tailored resume(s) ready:", ""]
    for idx, item in enumerate(results, 1):
        gaps = ", ".join(item.tailored.omitted_gaps) if item.tailored.omitted_gaps else "None"
        resume_name = item.pdf_filename or item.docx_filename
        audit_tag = "Audit: PASS" if item.audit_passed else f"Audit: WARN ({len(item.audit_violations)})"
        if item.pdf_pages is not None:
            audit_tag += f" · PDF: {item.pdf_pages}p"
        lines.append(
            f"{idx}. {item.job.title} @ {item.job.company} ({item.job.location})\n"
            f"   Apply: {item.job.url}\n"
            f"   Fit: {item.tailored.fit_note}\n"
            f"   Omitted gaps: {gaps}\n"
            f"   CV: {resume_name} ({audit_tag})"
        )
    return "\n".join(lines)


def _format_document_caption(idx: int, item: ProcessedJobResult) -> str:
    gaps = ", ".join(item.tailored.omitted_gaps) if item.tailored.omitted_gaps else "None"
    audit_tag = "Audit: PASS" if item.audit_passed else f"Audit: WARN ({len(item.audit_violations)})"
    if item.pdf_pages is not None:
        audit_tag += f" | PDF: {item.pdf_pages}p"
    caption = (
        f"{idx}. {item.job.title} @ {item.job.company} ({item.job.location})\n"
        f"Apply: {item.job.url}\n\n"
        f"Fit: {item.tailored.fit_note}\n"
        f"Omitted gaps: {gaps}\n"
        f"[{audit_tag}]"
    )
    if len(caption) > TELEGRAM_CAPTION_LIMIT:
        caption = caption[: TELEGRAM_CAPTION_LIMIT - 3] + "..."
    return caption


def _send_telegram_document(token: str, chat_id: str, file_path: Path, caption: str) -> bool:
    """Attach and send an actual .pdf or .docx resume file via Telegram sendDocument API."""
    if not file_path.exists():
        logger.warning("Resume file %s not found for Telegram attachment.", file_path)
        return False

    url = f"https://api.telegram.org/bot{token}/sendDocument"
    try:
        with file_path.open("rb") as fh:
            resp = requests.post(
                url,
                data={"chat_id": chat_id, "caption": caption},
                files={"document": (file_path.name, fh)},
                timeout=TIMEOUT,
            )
        resp.raise_for_status()
        logger.info("Sent Telegram resume attachment: %s", file_path.name)
        return True
    except requests.RequestException as exc:
        logger.warning("Failed sending Telegram document %s: %s", file_path.name, exc)
        return False


def send_telegram_notification(results: List[ProcessedJobResult], run_date: str) -> bool:
    """
    Send daily summary and attach each tailored resume file (.pdf preferred, else .docx)
    directly to Telegram via sendMessage + sendDocument.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        return False

    if not results:
        summary_msg = _format_plain_digest(results, run_date)
    else:
        summary_msg = (
            f"job-tailor-bot Daily Digest ({run_date}) — {len(results)} tailored resume(s) ready! "
            f"Sending each file + direct apply link below:"
        )

    msg_url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            msg_url,
            json={
                "chat_id": chat_id,
                "text": summary_msg,
                "disable_web_page_preview": True,
            },
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("Failed to send Telegram header message: %s", exc)
        return False

    sent_docs = 0
    for idx, item in enumerate(results, 1):
        # Prefer verified 1-page .pdf (produced on GitHub Actions); fall back to .docx locally
        attachment_path = Path(item.pdf_path) if (item.pdf_path and Path(item.pdf_path).exists()) else Path(item.docx_path)
        caption = _format_document_caption(idx, item)
        if _send_telegram_document(token, chat_id, attachment_path, caption):
            sent_docs += 1

    logger.info("Sent Telegram digest notification (%d/%d resume files attached).", sent_docs, len(results))
    return True


def send_slack_notification(results: List[ProcessedJobResult], run_date: str) -> bool:
    """Send digest summary via Slack Incoming Webhook if SLACK_WEBHOOK_URL is set."""
    webhook_url = os.getenv("SLACK_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return False

    message = _format_plain_digest(results, run_date)
    try:
        resp = requests.post(webhook_url, json={"text": message}, timeout=TIMEOUT)
        resp.raise_for_status()
        logger.info("Sent Slack digest notification.")
        return True
    except requests.RequestException as exc:
        logger.warning("Failed to send Slack notification: %s", exc)
        return False


def send_notifications(results: List[ProcessedJobResult], run_date: str) -> None:
    """Trigger configured optional notification hooks (Telegram and/or Slack)."""
    sent_tg = send_telegram_notification(results, run_date)
    sent_slack = send_slack_notification(results, run_date)
    if not (sent_tg or sent_slack):
        logger.info("No notification webhooks configured (skipping Telegram/Slack delivery).")
