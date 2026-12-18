import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone


class ReportStore:
    def __init__(self, url=None, key=None, client=None):
        self.url = url or os.getenv("SUPABASE_URL")
        self.key = key or os.getenv("SUPABASE_SECRET_KEY")
        if self.url:
            # Accept the REST endpoint as well as the project URL; the client adds /rest/v1 itself.
            self.url = re.sub(r"/rest/v1/?$", "", self.url.strip()).rstrip("/")
        self.client = client
        if self.client is None and self.url and self.key:
            from supabase import create_client
            self.client = create_client(self.url, self.key)

    @property
    def enabled(self):
        return self.client is not None

    def save(self, report: dict):
        if report.get("status") == "incomplete":
            raise ValueError("Incomplete reports cannot be shared")
        if not self.enabled:
            return None
        report_id = secrets.token_urlsafe(32)
        self.client.table("reports").insert({"id": report_id, "report": report}).execute()
        return report_id

    def get(self, report_id: str):
        if not self.enabled:
            return None
        response = self.client.table("reports").select("report").eq("id", report_id).maybe_single().execute()
        return response.data["report"] if response and response.data else None

    # Scheduled "meeting morning" emails (table: scheduled_emails, see schema.sql).
    def schedule_email(self, report_id: str, recipient: str, send_on: str):
        if not self.enabled:
            raise RuntimeError("Supabase is not configured")
        self.client.table("scheduled_emails").insert({"report_id": report_id, "recipient": recipient, "send_on": send_on}).execute()

    def due_emails(self, today: date):
        """Unsent emails for today, plus yesterday's in case a run was missed or failed."""
        if not self.enabled:
            return []
        response = (self.client.table("scheduled_emails").select("id, report_id, recipient, send_on")
                    .is_("sent_at", "null").lte("send_on", today.isoformat())
                    .gte("send_on", (today - timedelta(days=1)).isoformat()).execute())
        return response.data or []

    def mark_email(self, email_id, error: str | None = None):
        update = {"last_error": error[:500]} if error else {"sent_at": datetime.now(timezone.utc).isoformat(), "last_error": None}
        self.client.table("scheduled_emails").update(update).eq("id", email_id).execute()
