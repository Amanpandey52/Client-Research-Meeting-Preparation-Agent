"""Send today's meeting-morning brief emails. Run daily by .github/workflows/morning-brief-emails.yml.

Needs env: SUPABASE_URL, SUPABASE_SECRET_KEY, BREVO_API_KEY, EMAIL_SENDER, and optionally
EMAIL_SENDER_NAME, APP_BASE_URL, EMAIL_TIMEZONE (default Asia/Kolkata).
"""
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.emailer import EmailError, email_enabled, meeting_today, send_brief  # noqa: E402
from src.pdf import build_pdf  # noqa: E402
from src.storage import ReportStore  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("morning-emails")


def run(store=None, send=send_brief, today=None):
    store = store or ReportStore()
    if not store.enabled:
        log.error("Supabase is not configured (SUPABASE_URL / SUPABASE_SECRET_KEY).")
        return 1
    if send is send_brief and not email_enabled():
        log.error("Email is not configured (BREVO_API_KEY / EMAIL_SENDER).")
        return 1
    today = today or meeting_today()
    base_url = os.getenv("APP_BASE_URL", "").rstrip("/")
    due = store.due_emails(today)
    log.info("%d email(s) due for %s", len(due), today)
    failures = 0
    for row in due:
        try:
            report = store.get(row["report_id"])
            if not report:
                raise EmailError("Report no longer exists")
            share_url = f"{base_url}?report={row['report_id']}" if base_url else None
            send(report, row["recipient"], pdf_bytes=build_pdf(report), share_url=share_url, morning=True)
            store.mark_email(row["id"])
            log.info("Sent email %s", row["id"])
        except Exception as exc:  # keep going for the other emails
            failures += 1
            message = str(exc) if isinstance(exc, EmailError) else type(exc).__name__
            store.mark_email(row["id"], error=message)
            log.warning("Email %s failed: %s", row["id"], message)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
