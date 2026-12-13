from __future__ import annotations

import logging
import os
from typing import List

import requests

from src.models import ProcessedJobResult

logger = logging.getLogger(__name__)
TIMEOUT = 15


def _format_plain_digest(results: List[ProcessedJobResult], run_date: str) -> str:
    if not results:
        return f"job-tailor-bot ({run_date}): No new matching 0-3 YOE roles found in the last 48h."

    lines = [f"job-tailor-bot Daily Digest ({run_date}) — {len(results)} tailored resume(s) ready:", ""]
    for idx, item in enumerate(results, 1):
        gaps = ", ".join(item.tailored.omitted_gaps) if item.tailored.omitted_gaps else "None"
        lines.append(
            f"{idx}. {item.job.title} @ {item.job.company} ({item.job.location})\n"
            f"   Apply: {item.job.url}\n"
            f"   Fit: {item.tailored.fit_note}\n"
            f"   Omitted gaps: {gaps}\n"
            f"   CV: {item.docx_filename}"
        )
    return "\n".join(lines)


def send_telegram_notification(results: List[ProcessedJobResult], run_date: str) -> bool:
    """Send digest summary via Telegram Bot API if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        return False

    message = _format_plain_digest(results, run_date)
    # Telegram message limit is 4096 chars
    if len(message) > 3950:
        message = message[:3940] + "\n... (truncated; see digest.md artifact)"

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={
                "chat_id": chat_id,
                "text": message,
                "disable_web_page_preview": True,
            },
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        logger.info("Sent Telegram digest notification.")
        return True
    except requests.RequestException as exc:
        logger.warning("Failed to send Telegram notification: %s", exc)
        return False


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
